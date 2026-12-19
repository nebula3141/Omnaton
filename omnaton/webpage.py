"""Read a web page the way you see it: open it in a headless browser (Chromium: no window, no logins, a fresh profile
every time), let its scripts run and lazy-loaded content appear, then take the page's text and screenshots.
A link to a file (PDF, Word, image…) is downloaded instead, and read like a file you sent."""
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from PIL import Image

VIEW = {"width": 1280, "height": 900}
MAX_SCROLLS = 20  # lazy-loaded content: scroll down a screen at a time, at most this many screens
MAX_SHOT_HEIGHT = 12000  # the full-page screenshot is cut off below this (px)
TILE_HEIGHT = 1600  # pages with no readable text are read from screenshot tiles this tall…
MAX_TILES = 6  # …at most this many
CONSENT = re.compile(r"^\s*(accept|allow|agree|i agree|i accept|got it)( all)?( cookies)?\s*$", re.I)
CHALLENGE = re.compile(r"just a moment|attention required|checking your browser|verify you are human", re.I)
# Web apps (Notion, docs sites…) often keep the window still and scroll a panel inside it. Find that panel, mark it so
# it can be scrolled, and return its sizes. Nothing (null) when the window itself scrolls.
FIND_PANEL = """() => {
    if (document.scrollingElement.scrollHeight > innerHeight + 2) return null;
    let best = null;
    for (const el of document.querySelectorAll('body *')) {
        if (el.clientHeight < innerHeight / 2 || el.scrollHeight < el.clientHeight + 50) continue;
        if (!/auto|scroll/.test(getComputedStyle(el).overflowY)) continue;
        if (!best || el.scrollHeight > best.scrollHeight) best = el;
    }
    if (!best) return null;
    best.setAttribute('data-omnaton-panel', '');
    return {scroll: best.scrollHeight, visible: best.clientHeight};
}"""
FLAKY = re.compile(r"ERR_(SOCKET_NOT_CONNECTED|CONNECTION_(RESET|CLOSED|ABORTED|TIMED_OUT)|TIMED_OUT|NETWORK_CHANGED|"
                   r"EMPTY_RESPONSE|HTTP2_PROTOCOL_ERROR|QUIC_PROTOCOL_ERROR)")
LOGIN_WALL = re.compile(r"\b(log ?in|sign ?in|sign ?up|create an account)\b", re.I)


class NoBrowser(RuntimeError):
    """The browser isn't installed (uv run playwright install chromium --only-shell)."""


@dataclass
class Page:
    url: str  # where the browser ended up, after redirects
    title: str = ""
    author: str = ""
    text: str = ""  # the page's main text (markdown), or all its visible text when it has no main article
    top: Path | None = None  # screenshot of the first screen
    full: Path | None = None  # screenshot of the whole page (cut off at MAX_SHOT_HEIGHT); None if it fits one screen
    file: Path | None = None  # the link was a file (PDF, document, image…), downloaded here


def read(url: str, workdir: Path) -> Page:
    from playwright.sync_api import Error, TimeoutError, sync_playwright

    workdir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Error as e:
            raise NoBrowser(str(e).splitlines()[0]) from None
        try:
            major = browser.version.split(".")[0]
            ctx = browser.new_context(
                viewport=VIEW, locale="en-US",
                # headless Chromium calls itself "HeadlessChrome", which some sites block: look like the normal browser
                user_agent=f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                           f"Chrome/{major}.0.0.0 Safari/537.36",
            )
            page = ctx.new_page()
            for attempt in range(2):
                try:
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                    break
                except TimeoutError:
                    resp = None  # slow page: read whatever has loaded
                    break
                except Error as e:
                    if "Download is starting" in str(e):  # a file, not a page
                        r = ctx.request.get(url, timeout=120_000)
                        return Page(url, file=_save(r.body(), r.url, r.headers, workdir))
                    if attempt or not FLAKY.search(str(e)):
                        raise RuntimeError(f"Couldn't open that page ({_why(e)}).") from None
                    page.wait_for_timeout(3000)  # the connection dropped: try once more
            if resp and not _is_page(resp.headers.get("content-type", "")):
                return Page(page.url, file=_save(resp.body(), page.url, resp.headers, workdir))

            _settle(page)
            _accept_cookies(page)
            panel = page.evaluate(FIND_PANEL)
            _scroll(page)
            html = page.content()
            visible = _clean(page.inner_text("body"))
            title, author, main = _main_text(html, page.url)
            out = Page(page.url, title or page.title(), author)
            # an article: its main text. A landing page, app or feed (where that misses most of it): everything on it.
            out.text = main if len(main) >= 2500 or len(main) >= len(visible) / 2 else visible
            out.top, out.full = _screenshots(page, workdir, panel)
            if resp and resp.status >= 400 and len(out.text) < 500:
                raise RuntimeError(f"The site answered with error {resp.status} ({out.title or 'no title'}).")
            if len(out.text) < 500 and LOGIN_WALL.search(out.text):
                raise RuntimeError("That page only shows a login screen (the browser isn't logged in to anything).")
            if len(out.text) < 200 and (not out.top or _blank(out.top)):
                raise RuntimeError("That page didn't finish loading (it still showed a blank screen or a spinner). "
                                   "Send it again in a bit.")
            return out
        finally:
            browser.close()


def tiles(shot: Path, workdir: Path) -> list[Path]:
    """Cut a full-page screenshot into screen-sized pieces the vision model can read."""
    img = Image.open(shot)
    out = []
    for i, y in enumerate(range(0, img.height, TILE_HEIGHT)):
        if i == MAX_TILES:
            break
        p = workdir / f"tile{i + 1}.jpg"
        img.crop((0, y, img.width, min(y + TILE_HEIGHT, img.height))).save(p, quality=90)
        out.append(p)
    return out


def _blank(shot: Path) -> bool:
    """Nothing on screen but a background (and maybe a loading spinner)."""
    from PIL import ImageStat

    return ImageStat.Stat(Image.open(shot).convert("L")).stddev[0] < 6


def _settle(page) -> None:
    from playwright.sync_api import TimeoutError

    for state, ms in (("load", 15_000), ("networkidle", 20_000)):  # pages with live connections never go idle
        try:
            page.wait_for_load_state(state, timeout=ms)
        except TimeoutError:
            pass
    for _ in range(15):  # "Just a moment…" bot checks usually pass by themselves in a few seconds
        if not CHALLENGE.search(page.title()):
            break
        page.wait_for_timeout(1000)
    # apps show a spinner first and fill in the text later: wait until it has appeared and stopped changing
    # (a page that stays nearly empty gets 8 s more, in case it's just slow)
    last, steady = -1, 0
    for _ in range(60):
        n = page.evaluate("document.body ? document.body.innerText.length : 0")
        steady = steady + 1 if abs(n - last) <= max(20, n // 100) else 0
        if steady >= (3 if n >= 200 else 16):
            break
        last = n
        page.wait_for_timeout(500)


def _accept_cookies(page) -> None:
    """Click a cookie banner's accept button if there is one: some sites hide the content until you do, and it
    would cover the screenshot. Harmless: the browser profile is thrown away afterwards."""
    from playwright.sync_api import Error

    try:
        button = page.get_by_role("button", name=CONSENT).first
        if button.is_visible(timeout=500):
            button.click(timeout=2000)
            page.wait_for_timeout(500)
    except Error:
        pass


def _scroll(page) -> None:
    """Scroll down a screen at a time so lazy-loaded text and images appear, then go back to the top."""
    for _ in range(MAX_SCROLLS):
        at_end = page.evaluate("""() => { const el = document.querySelector('[data-omnaton-panel]') || document.scrollingElement;
            el.scrollBy(0, innerHeight); return el.scrollTop + el.clientHeight >= el.scrollHeight - 2 }""")
        page.wait_for_timeout(400)
        if at_end:
            break
    page.evaluate("(document.querySelector('[data-omnaton-panel]') || document.scrollingElement).scrollTo(0, 0)")
    page.wait_for_timeout(500)


def _main_text(html: str, url: str) -> tuple[str, str, str]:
    """-> (title, author or site name, main text as markdown) of the rendered page."""
    import trafilatura

    text = trafilatura.extract(html, url=url, output_format="markdown", include_links=True, include_tables=True,
                               favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html, default_url=url)
    title = (meta.title if meta else "") or ""
    author = (meta.author if meta else "") or (meta.sitename if meta else "") or ""
    return title, author, text.strip()


def _screenshots(page, workdir: Path, panel: dict | None) -> tuple[Path | None, Path | None]:
    """(first screen, whole page). Either is None if it couldn't be taken: the text matters more than the pictures."""
    from playwright.sync_api import Error

    top, full = workdir / "page.jpg", workdir / "page-full.jpg"
    try:
        page.screenshot(path=top, type="jpeg", quality=85, timeout=60_000)
    except Error:
        return None, None
    try:
        if panel:  # the page scrolls inside a panel: make the window tall enough to show all of the panel at once
            height = min(panel["scroll"] + VIEW["height"] - panel["visible"], MAX_SHOT_HEIGHT)
            page.set_viewport_size({"width": VIEW["width"], "height": height})
            page.wait_for_timeout(1000)
            page.screenshot(path=full, type="jpeg", quality=75, timeout=90_000)
            return top, full
        height = min(page.evaluate("document.documentElement.scrollHeight"), MAX_SHOT_HEIGHT)
        if height <= VIEW["height"]:
            return top, None
        page.screenshot(path=full, type="jpeg", quality=75, full_page=True, timeout=90_000,
                        clip={"x": 0, "y": 0, "width": VIEW["width"], "height": height})
        return top, full
    except Error:
        return top, None


def _clean(text: str) -> str:
    """Visible text: trim lines and collapse runs of blank lines."""
    out: list[str] = []
    for line in (l.strip() for l in text.splitlines()):
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _is_page(content_type: str) -> bool:
    ctype = content_type.split(";")[0].strip().lower()
    return not ctype or ctype.startswith("text/") or "html" in ctype or "xml" in ctype


def _save(body: bytes, url: str, headers: dict, workdir: Path) -> Path:
    """Save a downloaded file under its own name (from the server, else the link), with the right extension."""
    name = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', headers.get("content-disposition", ""), re.I)
    name = unquote(name.group(1)) if name else unquote(Path(urlparse(url).path).name) or "download"
    name = re.sub(r'[\\/:*?"<>|]', "", name).strip() or "download"
    ext = mimetypes.guess_extension(headers.get("content-type", "").split(";")[0].strip()) or ""
    if not Path(name).suffix and ext != ".bin":
        name += ext
    path = workdir / name
    path.write_bytes(body)
    return path


def _why(e: Exception) -> str:
    m = re.search(r"net::(ERR_\w+)", str(e))
    reasons = {"ERR_NAME_NOT_RESOLVED": "no such website", "ERR_INTERNET_DISCONNECTED": "no internet",
               "ERR_CONNECTION_REFUSED": "the site refused the connection", "ERR_CONNECTION_TIMED_OUT": "timed out",
               "ERR_CERT_DATE_INVALID": "its certificate has expired", "ERR_TOO_MANY_REDIRECTS": "redirect loop"}
    return reasons.get(m.group(1), m.group(1)) if m else str(e).splitlines()[0]
