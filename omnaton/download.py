"""yt-dlp layer: probe a link, then fetch either the video (short clips) or just audio + uploader subtitles (long videos).

Works for Instagram, YouTube (videos + Shorts), TikTok, X, Reddit, Vimeo and the ~1800 other sites yt-dlp supports.
"""
import copy
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

import yt_dlp

from . import config

URL_RE = re.compile(r"https?://[^\s<>\"]+")
MEDIA_EXT = {".mp4", ".m4a", ".webm", ".mkv", ".mov", ".mp3", ".ogg", ".opus", ".wav", ".flac", ".aac"}
# yt-dlp's words for "this post has no video" (Instagram, X, Reddit…)
NO_MEDIA = re.compile(r"unsupported url|no video|no media", re.I)
TRACKING = re.compile(r"utm_\w+|fbclid|gclid|dclid|msclkid|yclid|ttclid|twclid|igsh|igshid|mc_cid|mc_eid|_ga", re.I)
# Sites that are all about video. When one of these fails to download it's an error (rate limit, login…), not a page
# to read in the browser, which would only show a login wall. Any other site that fails is opened in the browser.
VIDEO_PLATFORMS = re.compile(r"(^|\.)(instagram\.com|youtube\.com|youtu\.be|tiktok\.com|facebook\.com|fb\.watch|"
                             r"x\.com|twitter\.com|vimeo\.com|twitch\.tv)$")


def find_url(text: str) -> str | None:
    m = URL_RE.search(text)
    return m.group(0).rstrip(").,]") if m else None


def clean_url(url: str) -> str:
    """Drop tracking tags (fbclid, utm_…, igsh…) that apps add when sharing, so a page saved twice is recognised."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.fullmatch(k)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _base_opts() -> dict:
    opts = {
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "noplaylist": True,
        "playlist_items": "1",  # Instagram carousels / playlist links: first item only
        "ffmpeg_location": config.FFMPEG,
        # bound how long a stalled connection can hold up the queue
        "socket_timeout": 30,
        "retries": 5,
        "extractor_retries": 3,
    }
    # YouTube needs a JavaScript runtime to unlock all formats; use whichever is installed.
    runtimes = {name: {} for name in ("deno", "node", "bun") if shutil.which(name)}
    if runtimes:
        opts["js_runtimes"] = runtimes
    return opts


def _auth_attempts() -> list[dict]:
    # Public posts usually work anonymously, but Instagram randomly answers with an empty response.
    # Retry once, then fall back to the logged-in session (if configured) so the account is used only when needed.
    attempts = [{}, {}]
    if config.IG_COOKIES_FILE:
        attempts.append({"cookiefile": config.IG_COOKIES_FILE})
    elif config.IG_COOKIES_BROWSER:
        # "firefox" or "firefox:<profile name or path>" (yt-dlp tuple: browser, profile)
        browser, _, profile = config.IG_COOKIES_BROWSER.partition(":")
        attempts.append({"cookiesfrombrowser": (browser, profile or None)})
    return attempts


@dataclass
class Probe:
    url: str
    info: dict
    auth: dict  # the cookie options that worked (empty = anonymous)

    @property
    def key(self) -> str:
        return f"{self.info.get('extractor_key', 'web').lower()}:{self.info['id']}"

    @property
    def is_article(self) -> bool:
        """yt-dlp's 'generic' extractor matched a normal web page, not a media post."""
        return self.info.get("extractor_key") == "Generic" and not self.info.get("direct")

    @property
    def is_long(self) -> bool:
        d = self.info.get("duration") or 0
        return d > config.SHORT_MAX_SECONDS and "/shorts/" not in self.url


def _video_platform(url: str) -> bool:
    return bool(VIDEO_PLATFORMS.search(urlparse(url).hostname or ""))


def _media_site(url: str) -> bool:
    """yt-dlp has an extractor for this site (Reddit, SoundCloud, a news site with videos…), or it's a link to a
    video / audio file. Any other link is an ordinary web page, and goes straight to the browser."""
    if Path(urlparse(url).path).suffix.lower() in MEDIA_EXT:
        return True
    return any(ie.suitable(url) for ie in yt_dlp.extractor.gen_extractor_classes() if ie.ie_key() != "Generic")


def probe(url: str) -> Probe | None:
    """Look the link up without downloading. None = no video or audio there: read it as a web page."""
    platform = _video_platform(url)
    if not (platform or _media_site(url)):
        return None
    attempts = _auth_attempts() if platform else [{}]
    for i, extra in enumerate(attempts):
        try:
            # process=False: only extract. Processing (format selection, YouTube's signature solving) happens once,
            # at download time; doing it twice yields stream URLs that YouTube rejects with 403.
            with yt_dlp.YoutubeDL(_base_opts() | extra) as ydl:
                info = ydl.extract_info(url, download=False, process=False)
            break
        except yt_dlp.utils.DownloadError as e:
            cause = e.exc_info[1] if e.exc_info else None
            if isinstance(cause, yt_dlp.utils.UnsupportedError) or NO_MEDIA.search(str(e)):
                return None  # a text post / tweet / ordinary page
            if not platform:
                return None  # e.g. a news site or a page that blocks plain downloads: the browser reads it
            if i == len(attempts) - 1:
                raise
            time.sleep(5)
    if info.get("entries"):
        info = next(iter(info["entries"]))
    return Probe(url, info, extra)


def _fetch(p: Probe, opts: dict) -> None:
    with yt_dlp.YoutubeDL(_base_opts() | p.auth | opts) as ydl:
        ydl.process_ie_result(copy.deepcopy(p.info), download=True)  # processing mutates the dict; keep the probe clean


def fetch_video(p: Probe, workdir: Path) -> Path:
    workdir.mkdir(parents=True, exist_ok=True)
    _fetch(p, {
        "outtmpl": str(workdir / "media.%(ext)s"),
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
    })
    return _output(workdir)


def subtitle_lang(info: dict) -> str | None:
    """Pick uploader-provided subtitles (not auto-generated): the video's language, else English, else any."""
    subs = [k for k in (info.get("subtitles") or {}) if k != "live_chat"]
    if not subs:
        return None
    for pref in ((info.get("language") or "").lower(), "en"):
        for k in subs:
            if pref and (k.lower() == pref or k.lower().startswith(pref + "-")):
                return k
    return subs[0]


def fetch_audio(p: Probe, workdir: Path) -> tuple[Path, Path | None]:
    """Audio only, plus the uploader's subtitles when there are any. Returns (audio, subtitles .vtt or None)."""
    workdir.mkdir(parents=True, exist_ok=True)
    lang = subtitle_lang(p.info)
    opts = {"outtmpl": str(workdir / "media.%(ext)s"), "format": "ba[ext=m4a]/ba/b"}
    subs_opts = {"writesubtitles": True, "subtitleslangs": [lang], "subtitlesformat": "vtt/best"} if lang else {}
    try:
        _fetch(p, opts | subs_opts)
    except yt_dlp.utils.DownloadError as e:
        if not (subs_opts and "subtitles" in str(e)):
            raise
        _fetch(p, opts)  # subtitles wouldn't download; whisper will transcribe the audio instead
    subs = next(iter(sorted(workdir.glob("media.*.vtt"))), None)
    return _output(workdir), subs


def _output(workdir: Path) -> Path:
    files = [f for f in sorted(workdir.glob("media.*")) if f.suffix.lower() in MEDIA_EXT]
    if not files:
        raise RuntimeError("yt-dlp finished but no media file was written (image-only post?)")
    return files[0]
