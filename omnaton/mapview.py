"""Map and Brainstorm: the whole vault as a picture in your browser (vault/.omnaton/map.html).

  Map         every save as a small picture inside its area and sub-category, tied to the tools and ideas
              (concepts and tags) it shares with other saves. Click a save to read it; click a shared idea to
              see what each save says about it, side by side.
  Brainstorm  two saves from different corners next to each other, what you keep saving, the colours you've
              saved, every open to-do and your own words.

Read from overview.items(), so it shows what the notes say right now. Rebuilt with the overview after every
save; `omnaton map` builds it and opens it. Small thumbnails are cached in .omnaton/thumbs.
"""
import hashlib
import json
import logging
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageOps

from . import config, overview, taxonomy, vault

log = logging.getLogger("omnaton")

PAGE = "map.html"
THUMBS = "thumbs"
THUMB = (120, 160)  # 3:4, drawn 42 px wide on the map: sharp on 2x screens, tiny on disk
MAX_THREADS = 60  # shared ideas drawn on the map, most shared first
_HEX = re.compile(r"(?<![\w#&/=?%])#([0-9A-Fa-f]{6})(?![0-9A-Za-z])")
_NAMED_HEX = re.compile(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})\s*\(\s*#([0-9A-Fa-f]{6})")
# tags that only repeat what kind of thing it is or where it came from; the map shows those already
_NOISE = {"short", "video", "audio", "image", "document", "article", "thought", "instagram", "youtube", "tiktok",
          "facebook", "twitter", "reddit", "web", "tool", "tools"}


def build(its: list[dict] | None = None, colours: dict[str, str] | None = None) -> Path | None:
    """Write map.html. Never fails a save: problems are logged. Returns the page."""
    try:
        return _build(overview.items() if its is None else its, colours or vault.area_colours())
    except Exception:
        log.exception("Couldn't update the map (map.html)")
        return None


def _key(s: str) -> str:
    return re.sub(r"[\W_]+", "", s).lower()


def _url(rel: str) -> str:
    """A vault path as a link from .omnaton/map.html."""
    return "../" + "/".join(quote(part) for part in rel.split("/")) if rel else ""


def _build(its: list[dict], colours: dict[str, str]) -> Path:
    meta = config.VAULT / vault.META
    thumbs = meta / THUMBS
    thumbs.mkdir(parents=True, exist_ok=True)
    cache_file = thumbs / "palettes.json"
    try:
        old_cache = json.loads(cache_file.read_text("utf-8"))
    except (OSError, ValueError):
        old_cache = {}
    cache, used = {}, set()

    saves, names = [], {}  # colour names from key points like "Olive Green (#075431)": name key -> (name, hex)
    for it in sorted(its, key=lambda it: it["saved"], reverse=True):
        note = config.VAULT / it["note"]
        md = note.read_text("utf-8")
        tags = re.search(r"^tags: (\[.*\])$", md.split("\n---", 1)[0], re.M)
        base = note.stem

        text = "\n".join([it["summary"], *it["points"], it["details"]])
        for name, h in _NAMED_HEX.findall(text):
            names.setdefault(_key(name), (name, "#" + h.upper()))
        hexes = list(it["colors"])
        screen = note.with_name(f"{base} - on-screen text.md")  # palette reels show their codes on screen
        if screen.exists():
            hexes += ["#" + h.upper() for h in _HEX.findall(screen.read_text("utf-8"))]
        hexes, picked = list(dict.fromkeys(hexes))[:16], False
        about_colour = re.search(r"colou?r", it["category"], re.I) or any("colo" in c["kind"].lower() for c in it["concepts"])
        if not hexes and about_colour and it["frames"]:
            hexes, picked = _frame_palette([config.VAULT / f["src"] for f in it["frames"]], old_cache, cache), True

        saves.append({
            "id": it["id"],
            "title": it["title"],
            "area": it["area"],
            "sub": it["sub"],
            "kind": it["kind"],
            "saved": it["saved"],
            "author": it["author"],
            "url": it["url"],
            "open": "obsidian://open?path=" + quote(str(note), safe=""),
            "thumb": _thumb(config.VAULT / it["cover"], it["cover"], it, thumbs, used) if it["cover"] else "",
            "cover": _url(it["cover"]),
            "video": _url(it["video"]),
            "images": [_url(i) for i in it["images"]],
            "pdf": _url(it["pdf"]),
            "summary": it["summary"],
            "mine": it["mine"],
            "points": it["points"],
            "todo": [t["text"] for t in it["todo"] if not t["done"]],
            "details": it["details"],
            "concepts": [c["name"] for c in it["concepts"]],
            "colors": [{"hex": h} for h in hexes],
            "picked": picked,
            "_concepts": it["concepts"],
            "_tags": json.loads(tags.group(1)) if tags else [],
        })

    called = {h: name for name, h in names.values()}
    for s in saves:
        for c in s["colors"]:
            c["name"] = called.get(c["hex"], "")

    threads = _threads(saves, names)
    for s in saves:
        del s["_concepts"], s["_tags"]

    order = [a.path for a in taxonomy.areas()]
    used_areas = {s["area"] for s in saves}
    areas = [{"name": a, "color": colours.get(a, overview.GREY),
              "subs": overview._subs(a)}
             for a in order + sorted(used_areas - set(order)) if a in used_areas]
    data = {
        "made": datetime.now().strftime("%d %b %Y, %H:%M").lstrip("0"),
        "wall": overview.PAGE if (meta / overview.PAGE).exists() else "",
        "areas": areas,
        "saves": saves,
        "threads": threads,
    }
    html = Path(__file__).with_name("mapview.html").read_text("utf-8")
    html = html.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"), 1)
    out = meta / PAGE
    tmp = out.with_suffix(".tmp")
    tmp.write_text(html, "utf-8")
    os.replace(tmp, out)  # a browser refreshing mid-write never sees half a page

    for f in thumbs.glob("*.jpg"):
        if f.name not in used:
            f.unlink(missing_ok=True)
    cache_file.write_text(json.dumps(cache, indent=1), "utf-8")
    return out


def _threads(saves: list[dict], names: dict[str, tuple[str, str]]) -> list[dict]:
    """Ideas shared by two or more saves: their concepts, plus their tags (topic words like 'color-palette').
    Area and sub-category names are left out: the map already groups by those."""
    skip = _NOISE | {_key(part) for c in taxonomy.load() for part in c.path.split(taxonomy.SEP)}
    members: dict[str, dict[int, str]] = defaultdict(dict)  # key -> {save: what it says about it}
    label: dict[str, Counter] = defaultdict(Counter)
    kinds: dict[str, Counter] = defaultdict(Counter)
    concept = set()
    for i, s in enumerate(saves):
        for c in s["_concepts"]:
            k = _key(c["name"])
            if k and k not in skip:
                members[k][i] = c["says"]
                label[k][c["name"]] += 2  # a concept's own spelling beats a tag's
                concept.add(k)
                if c["kind"]:
                    kinds[k][c["kind"]] += 1
        for t in s["_tags"]:
            k = _key(t)
            if k and k not in skip and i not in members[k]:
                members[k][i] = ""
                label[k][t.replace("-", " ")] += 1
    shared = sorted((k for k, m in members.items() if len(m) >= 2), key=lambda k: (-len(members[k]), k not in concept, k))
    # a tag that only ties together saves an idea above already ties ('palette' inside 'Color Palette') adds nothing
    sets = {k: set(members[k]) for k in shared}
    shared = [k for n, k in enumerate(shared) if k in concept or not any(sets[k] <= sets[o] for o in shared[:n])]
    return [{
        "name": label[k].most_common(1)[0][0],
        "kind": kinds[k].most_common(1)[0][0] if kinds[k] else "",
        "hex": names.get(k, ("", ""))[1],
        "saves": list(members[k]),
        "says": list(members[k].values()),
    } for k in shared[:MAX_THREADS]]


def _thumb(src: Path, rel: str, it: dict, thumbs: Path, used: set[str]) -> str:
    """A small 3:4 copy of the save's cover. Video frames are cut from the middle, pages and PDFs from the top."""
    try:
        st = src.stat()
    except OSError:
        return ""
    name = hashlib.sha1(f"{src}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()[:20] + ".jpg"
    out = thumbs / name
    if not out.exists():
        top = 0.5 if any(f["src"] == rel for f in it["frames"]) else 0.0
        try:
            with Image.open(src) as im:
                im.draft("RGB", (THUMB[0] * 3, THUMB[1] * 3))  # JPEGs decode at a fraction of full size: much faster
                ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), THUMB, Image.LANCZOS,
                             centering=(0.5, top)).save(out, quality=82)
        except OSError as ex:
            log.warning("No thumbnail for %s: %s", rel, ex)
            return ""
    used.add(name)
    return f"{THUMBS}/{name}"


def _frame_palette(frames: list[Path], old: dict, cache: dict, n: int = 6) -> list[str]:
    """The main colours of a colour reel's keyframes, for reels that don't say their hex codes. Cached."""
    frames = [f for f in frames if f.exists()][:8]
    if not frames:
        return []
    key = hashlib.sha1("|".join(f"{f}:{f.stat().st_mtime_ns}" for f in frames).encode()).hexdigest()[:20]
    if key not in old:
        sheet = Image.new("RGB", (48 * len(frames), 64))
        for i, f in enumerate(frames):
            with Image.open(f) as im:
                im.draft("RGB", (160, 160))
                sheet.paste(im.convert("RGB").resize((48, 64)), (48 * i, 0))
        q = sheet.quantize(colors=16, method=Image.Quantize.MEDIANCUT)
        pal, picked = q.getpalette(), []
        for _, i in sorted(q.getcolors(), reverse=True):  # most of the picture first
            rgb = tuple(pal[3 * i:3 * i + 3])
            if all(sum(abs(a - b) for a, b in zip(rgb, o)) > 80 for o in picked):  # skip near-duplicates
                picked.append(rgb)
            if len(picked) == n:
                break
        old[key] = ["#%02X%02X%02X" % c for c in picked]
    cache[key] = old[key]
    return old[key]
