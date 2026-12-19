"""Command line:
  omnaton bot                               run the Telegram bot (only one copy can run)
  omnaton log                               watch the running bot's live log
  omnaton add <link | file> [your thoughts…] [--voice rec.ogg]   save it, filed by your thoughts + the content
  omnaton add "your thoughts…" | --voice rec.ogg              save your own thoughts as one note
  omnaton cookies [--browser firefox]       copy Instagram login cookies from your browser into cookies.txt (one-time)
  omnaton import <saved_posts.json> [--category X] [--limit N]
                                            process your Instagram saved-posts export (backlog)
  omnaton refile [--dry-run] [--all]        file notes that aren't in a sub-category yet into Categories.md
                                            (--all: re-file everything, including which other categories it's also in)
  omnaton view [--no-open]                  see everything you saved in your browser (also updates Wall.base and Boards/)
  omnaton map [--no-open]                   the map of what connects to what, and the brainstorm page, in your browser
  omnaton models                            list the models in .env and test each one with a tiny request
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

from . import config, llm, taxonomy, vault
from .extract import Knowledge, file_it
from .pipeline import Input, process


def _shortcode(url: str) -> str | None:
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/([\w-]+)", url)
    return m.group(1) if m else None


def _collect_urls(obj, out: list[str]) -> None:
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_urls(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_urls(v, out)
    elif isinstance(obj, str) and re.search(r"instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/", obj):
        out.append(obj)


def cmd_refile(dry_run: bool, everything: bool) -> None:
    """Ask the model where saved notes belong in the current tree, and move them there. Runs locally.
    By default only notes that aren't in a sub-category of the tree yet (so it never undoes your own moves)."""
    paths = set(taxonomy.paths()) - {taxonomy.INBOX}
    unfiled = lambda c: c not in paths or (taxonomy.SEP not in c and taxonomy.children(c))  # gone, or just an area
    index = {k: e for k, e in vault.load_index().items() if everything or unfiled(e["category"])}
    print(f"Re-filing {len(index)} notes into Categories.md" + (" (dry run, nothing moves)" if dry_run else ""))
    for mid, e in index.items():
        md = (config.VAULT / e["folder"] / f"{e['base']}.md").read_text("utf-8")
        tags = re.search(r"^tags: (\[.*\])$", md, re.M)
        k = Knowledge(
            title=e["title"],
            summary=next((l[2:] for l in md.splitlines() if l.startswith("> ") and not l.startswith(("> [!", "> !["))), ""),
            key_points=re.findall(r"^- (.+)$", md.split("## Key points", 1)[1].split("\n## ", 1)[0], re.M) if "## Key points" in md else [],
            details="", concepts=[], action_items=[], links=[], tags=json.loads(tags.group(1)) if tags else [],
        )
        # the user's own words: the lines of each "> [!note] My note" callout (minus embedded recordings)
        callouts = re.findall(r"^> \[!note\] My note.*\n((?:> .*\n?)*)", md, re.M)
        words = " ".join(l[2:] for block in callouts for l in block.splitlines() if not l.startswith("> ![["))
        with llm.local_only():
            f = file_it(k, words, vault.projects(), None)
        flag = "" if f.fits else "  (closest fit)"
        also = f"  + also {', '.join(map(taxonomy.label, f.also))}" if f.also else ""
        print(f"  {e['title'][:50]:<50} {e['category']:<22} -> {taxonomy.label(f.category)}{flag}{also}")
        if not dry_run:
            if f.category != e["category"]:
                vault.move(mid, f.category)
            vault.set_also(mid, f.also)


def cmd_import(path: Path, category: str | None, limit: int | None, delay: float) -> None:
    category = taxonomy.match(category) if category else None
    files = sorted(path.rglob("*.json")) if path.is_dir() else [path]
    urls: list[str] = []
    for f in files:
        _collect_urls(json.loads(f.read_text("utf-8")), urls)
    seen = {_shortcode(e.get("url", "")) for e in vault.load_index().values()} - {None}
    todo = []
    for u in urls:
        code = _shortcode(u)
        if code not in seen:
            seen.add(code)
            todo.append(u)
    if limit:
        todo = todo[:limit]
    print(f"{len(urls)} links found, {len(todo)} new to process")

    failed_log = config.VAULT / vault.META / "import_failed.txt"
    for i, u in enumerate(todo, 1):
        print(f"\n[{i}/{len(todo)}] {u}")
        try:
            r = process(Input(text=u, category=category), progress=lambda m: print("  ", m))
            print(f"   ✅ {r.category} / {r.note.stem}")
        except Exception as ex:
            print(f"   ❌ {ex}")
            failed_log.parent.mkdir(parents=True, exist_ok=True)
            with failed_log.open("a", encoding="utf-8") as fh:
                fh.write(f"{u}\t{str(ex).splitlines()[0] if str(ex) else type(ex).__name__}\n")
        if i < len(todo):
            time.sleep(delay)  # be gentle with Instagram to avoid rate limits


def cmd_cookies(browser: str, profile: str | None) -> None:
    """Copy only the instagram.com cookies out of the browser into cookies.txt (no browser window is opened)."""
    from datetime import datetime

    from yt_dlp.cookies import YoutubeDLCookieJar, extract_cookies_from_browser

    src = extract_cookies_from_browser(browser, profile)
    out = config.ROOT / "cookies.txt"
    jar = YoutubeDLCookieJar(str(out))
    for c in src:
        if c.domain.lstrip(".").endswith("instagram.com"):
            jar.set_cookie(c)
    session = next((c for c in jar if c.name == "sessionid"), None)
    if not session:
        raise SystemExit(f"No logged-in Instagram session found in {browser}. Log in at instagram.com in {browser} first.")
    jar.save(ignore_discard=True, ignore_expires=True)

    env = config.ROOT / ".env"
    text = env.read_text("utf-8")
    if re.search(r"^IG_COOKIES_FILE=\s*$", text, re.M):
        env.write_text(re.sub(r"^IG_COOKIES_FILE=\s*$", "IG_COOKIES_FILE=cookies.txt", text, flags=re.M), "utf-8")
    expires = datetime.fromtimestamp(session.expires).date() if session.expires else "end of browser session"
    print(f"Saved {len(jar)} Instagram cookies to {out} (session valid until {expires}).")
    print("The downloader now uses this file only as a fallback; it never reads the browser.")


def cmd_add(item: str | None, words: str, recordings: list[str]):
    """item: a link, a file, or (if neither) the start of your own words. recordings: voice notes of you talking."""
    tmp = config.VAULT / vault.META / "incoming" / f"cli-{time.time_ns()}"
    try:
        # the pipeline moves files into the vault, so hand it copies
        voice = [_copy(Path(r), tmp) for r in recordings]
        if item and not item.startswith("http") and Path(item).is_file():
            return process(Input(text=words, files=[_copy(Path(item), tmp)], voice=voice))
        return process(Input(text=f"{item or ''} {words}".strip(), voice=voice))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _copy(path: Path, tmp: Path) -> tuple[Path, str]:
    uid = hashlib.sha1(path.read_bytes()).hexdigest()[:16]
    (tmp / uid).mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy(path, tmp / uid / path.name)), uid


def cmd_models() -> None:
    """Show each model list and check every model answers (a one-word reply)."""
    lists = [("Public links", config.PUBLIC_MODELS), ("Your own stuff", config.PRIVATE_MODELS)]
    if config.PUBLIC_VISION_MODELS != config.PUBLIC_MODELS:
        lists.append(("Public links, images", config.PUBLIC_VISION_MODELS))
    if config.PRIVATE_VISION_MODELS != config.PRIVATE_MODELS:
        lists.append(("Your own stuff, images", config.PRIVATE_VISION_MODELS))
    seen: dict[str, str] = {}
    for title, models in lists:
        print(f"\n{title} (tried in this order):")
        for m in models:
            if m.label not in seen:
                try:
                    reply = llm.ask(m, "Reply with one word.", "Say OK.", patient=False).strip()
                    seen[m.label] = f"✓ {reply[:30]!r}"
                except Exception as e:  # noqa: BLE001
                    seen[m.label] = "✗ " + " ".join(str(e).split())[:150]
            where = "on this PC/network" if m.local else "online"
            print(f"  {m.label:<55} {where:<20} {seen[m.label]}")
    if not all(m.local for m in config.PRIVATE_MODELS):
        print("\n⚠️  PRIVATE_MODELS has an online model: your own files, photos and thoughts can leave this PC.")
    t = config.transcriber()
    print(f"\nSpeech-to-text for links: {t.label if t else 'local whisper (' + config.WHISPER_MODEL + ')'}; "
          "your voice notes: local whisper")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; progress messages use emoji
        stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="omnaton")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bot")
    a = sub.add_parser("add", help='a link or file plus your thoughts about it, or just "your thoughts"')
    a.add_argument("item", nargs="?", help="a link, a file, or the start of your thoughts")
    a.add_argument("text", nargs="*", help="your thoughts about it; #category picks the category")
    a.add_argument("--voice", action="append", default=[], metavar="RECORDING",
                   help="a recording of you talking (your thoughts); can be given more than once")
    im = sub.add_parser("import")
    im.add_argument("path", type=Path)
    im.add_argument("--category")
    im.add_argument("--limit", type=int)
    im.add_argument("--delay", type=float, default=15)
    rf = sub.add_parser("refile", help="file notes that aren't in a sub-category yet into Categories.md")
    rf.add_argument("--dry-run", action="store_true", help="only show where things would go")
    rf.add_argument("--all", action="store_true", help="also re-file notes already in a sub-category")
    vw = sub.add_parser("view", help="see everything you saved in your browser")
    vw.add_argument("--no-open", action="store_true", help="only update the page, Wall.base and the boards")
    mp = sub.add_parser("map", help="the map of what connects to what, and the brainstorm page, in your browser")
    mp.add_argument("--no-open", action="store_true", help="only update the pages")
    sub.add_parser("log", help="show the running bot's live log (returns when the bot stops)")
    sub.add_parser("models", help="list the models in .env and test each one with a tiny request")
    ck = sub.add_parser("cookies", help="copy Instagram cookies from your browser into cookies.txt")
    ck.add_argument("--browser", default="firefox")
    ck.add_argument("--profile", help="browser profile name or path (default: most recently used)")
    args = p.parse_args()

    if args.cmd == "bot":
        from .bot import main as bot_main
        bot_main()
    elif args.cmd == "add":
        if not (args.item or args.voice):
            p.error("add needs a link, a file, some text or --voice")
        r = cmd_add(args.item, " ".join(args.text), args.voice)
        print(("Added your note to: " if r.added else "Already saved: " if r.duplicate else "Saved: ") + str(r.note))
        if r.knowledge:
            print(r.knowledge.model_dump_json(indent=2))
    elif args.cmd == "import":
        cmd_import(args.path, args.category, args.limit, args.delay)
    elif args.cmd == "log":
        from .runlog import follow
        follow()
    elif args.cmd == "refile":
        cmd_refile(args.dry_run, args.all)
    elif args.cmd == "models":
        cmd_models()
    elif args.cmd == "cookies":
        cmd_cookies(args.browser, args.profile)
    elif args.cmd in ("view", "map"):
        from . import mapview, overview
        page = overview.sync()
        if page and args.cmd == "map":
            page = page.with_name(mapview.PAGE)
        if not page or not page.exists():
            raise SystemExit("Couldn't build the page; the error is above.")
        print(f"{page}\nIt updates every time something is saved; reload it to see new things.")
        if not args.no_open:
            import webbrowser
            webbrowser.open(page.as_uri())


if __name__ == "__main__":
    main()
