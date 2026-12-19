"""See the whole vault at a glance. Brought up to date after every save, move and added note.

vault/
  Wall.base                     Obsidian: a picture wall of everything: newest first, by topic, side by side (Compare)
                                and just the things you wrote about. Change a view in Obsidian and the file is yours:
                                Omnaton stops rewriting it.
  Boards/Design board.canvas    Obsidian: a board per area to brainstorm on, each item a card in its topic's box.
                                New items get added. Cards you move, connect or delete stay the way you left them.
  .omnaton/view.html           your browser (`omnaton view`): picture wall, topics, compare up to 4 side by side.
  .omnaton/map.html            your browser (`omnaton map`): map of what connects to what, and brainstorm (mapview.py).

Each item note also gets `cover`, `summary` and `my_note` properties, read from the note itself, for the wall to show.
"""
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from . import config, taxonomy, vault
from .sources import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT

log = logging.getLogger("omnaton")

BASE = "Wall.base"
BOARDS = "Boards"
PAGE = "view.html"
GREY = "#868e96"  # an area that isn't in Categories.md
_MARK = "# Omnaton keeps this file up to date"
_PROPS = ("cover", "summary", "my_note")
_FRAME = re.compile(r" (\d+)m(\d\d)s\.jpg$")
_TOPIC = 'note.category.replace("/", " › ")'  # "Design/Colour" -> "Design › Colour"
_HEX = re.compile(r"(?<![\w#&])#([0-9A-Fa-f]{6})(?![0-9A-Za-z])")


def sync() -> Path | None:
    """Update the notes' wall properties, Wall.base, the boards and the browser page. Never fails a save.
    Returns the browser page."""
    try:
        its = items()
        for it in its:
            _set_properties(it)
        colours = vault.area_colours()
        _write_base(colours)
        _sync_boards(its, colours)
        page = _write_page(its, colours)
        from . import mapview
        mapview.build(its, colours)  # logs its own problems
        return page
    except Exception:
        log.exception("Couldn't update the vault overview (Wall.base, Boards, view.html)")
        return None


# ---- reading items -----------------------------------------------------------------------------------------------

def items() -> list[dict]:
    """Every saved item, read from its note and its folder."""
    out = []
    for item_id, e in vault.load_index().items():
        folder = config.VAULT / e["folder"]
        note = folder / f"{e['base']}.md"
        if note.is_file():
            out.append(_read(item_id, e, folder, note))
    return out


def _read(item_id: str, e: dict, folder: Path, note: Path) -> dict:
    fm, body = _front(note.read_text("utf-8"))
    base = e["base"]
    files = sorted(p.name for p in folder.iterdir() if p.is_file())
    frames = [f for f in files if f.startswith(base + " ") and _FRAME.search(f)]
    saved = [f for f in files if re.fullmatch(re.escape(base) + r"( \d+)?( \(original\))?\.\w+", f) and f != note.name]
    ext = lambda f: Path(f).suffix.lower()
    images = [f for f in saved if ext(f) in IMAGE_EXT]
    pdf = next((f for f in saved if ext(f) == ".pdf"), "")
    page = next((f for f in files if f == f"{base} - full page.jpg"), "")
    cover = next(iter(images + frames), "") or (_pdf_cover(folder, base, pdf) if pdf else "") or page

    s = _sections(body)
    points = _bullets(s.get("Key points", ""))
    details = (s.get("Notes") or s.get("Thoughts") or "").strip()
    summary = _summary(body)
    todo = re.findall(r"^- \[(.)\] (.+)$", s.get("Try this") or s.get("To do") or "", re.M)
    kinds = {n: (k, says) for n, k, says in
             re.findall(r"^- \[\[([^\]|]+)(?:\|[^\]]*)?\]\] \(([^)]*)\) — (.*)$", s.get("Concepts", ""), re.M)}
    concepts = [_unlink(c) for c in fm.get("concepts") or []] or list(kinds)
    rel = folder.relative_to(config.VAULT).as_posix()
    at = lambda f: f"{rel}/{f}" if f else ""
    area, _, sub = e["category"].partition(taxonomy.SEP)
    # where the picture wall shows it: area and sub-category (deeper levels group with their sub-category there)
    place = lambda c: {"area": c.split(taxonomy.SEP)[0], "sub": (c.split(taxonomy.SEP) + [""])[1]}
    return {
        "id": item_id,
        "title": _first(r"^# (.+)$", body) or e.get("title") or base,
        "category": e["category"],
        "area": area,
        "sub": sub.replace(taxonomy.SEP, " › "),
        "also": e.get("also", []),
        "places": [place(c) for c in [e["category"], *e.get("also", [])]],  # main category first
        "kind": fm.get("type") or e.get("kind") or "",
        "saved": str(fm.get("saved") or e.get("saved") or ""),
        "url": e.get("url") or "",
        "author": fm.get("author") or "",
        "note": at(note.name),
        "cover": at(cover),
        "frames": [{"src": at(f), "t": int(m.group(1)) * 60 + int(m.group(2))} for f in frames if (m := _FRAME.search(f))],
        "video": at(next((f for f in saved if ext(f) in VIDEO_EXT), "")),
        "audio": [at(f) for f in saved if ext(f) in AUDIO_EXT],
        "images": [at(f) for f in images],
        "pdf": at(pdf),
        "page": at(page),
        "voice": [at(f) for f in files if f.startswith(f"{base} - my voice note")],
        "summary": summary,
        "mine": _my_notes(body, s),
        "points": points,
        "todo": [{"text": t, "done": d != " "} for d, t in todo],
        "details": details,
        "concepts": [{"name": n, "kind": kinds.get(n, ("", ""))[0], "says": kinds.get(n, ("", ""))[1]} for n in concepts],
        "projects": [_unlink(p) for p in fm.get("projects") or []],
        "links": _bullets(s.get("Links & mentions", "")),
        "colors": list(dict.fromkeys("#" + h.upper() for h in _HEX.findall(
            "\n".join([summary, *points, details, s.get("Text in image", "")]))))[:12],
    }


def _front(md: str) -> tuple[dict, str]:
    """(frontmatter, rest of the note). Values are JSON where Omnaton wrote JSON, else the plain text."""
    m = re.match(r"---\n(.*?)\n---\n?", md, re.S)
    if not m:
        return {}, md
    fm = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(": ")
        if sep:
            try:
                fm[key] = json.loads(value)
            except ValueError:
                fm[key] = value
    return fm, md[m.end():]


def _sections(body: str) -> dict[str, str]:
    parts = re.split(r"^## (.+)$", body, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def _summary(body: str) -> str:
    """The one-line gist: the first quote above the sections that isn't a callout (your note) or an embed."""
    head = re.sub(r"^> \[!.*\n(?:>.*\n?)*", "", body.split("\n## ", 1)[0], flags=re.M)
    return next((l[2:].strip() for l in head.splitlines() if l.startswith("> ") and not l.startswith("> ![[")), "")


def _my_notes(body: str, sections: dict[str, str]) -> list[dict]:
    """Your own words, newest first: each "> [!note] My note" callout (older notes: a "## My note" section)."""
    out = []
    for when, block in re.findall(r"^> \[!note\] My note(.*)\n((?:>.*\n?)*)", body, re.M):
        text = "\n".join(l[2:] for l in block.splitlines() if not l.startswith("> ![[")).strip()
        if text:
            out.append({"when": when.strip(" ·"), "text": text})
    if old := sections.get("My note"):
        out.append({"when": "", "text": "\n".join(l[2:] if l.startswith("> ") else l for l in old.splitlines()).strip()})
    return out


def _bullets(text: str) -> list[str]:
    return re.findall(r"^- (?!\[[ xX]\] )(.+)$", text, re.M)


def _first(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.M)
    return m.group(1).strip() if m else ""


def _unlink(link: str) -> str:
    return re.sub(r"^\[\[([^\]|]+)(?:\|[^\]]*)?\]\]$", r"\1", link)


def _pdf_cover(folder: Path, base: str, pdf: str) -> str:
    """A picture of a PDF's first page, for the wall. Made once, next to the PDF."""
    name = f"{base} - cover.jpg"
    if not (folder / name).exists():
        try:
            import pypdfium2 as pdfium

            doc = pdfium.PdfDocument(folder / pdf)
            try:
                page = doc[0]
                page.render(scale=640 / page.get_width()).to_pil().convert("RGB").save(folder / name, quality=85)
            finally:
                doc.close()
        except Exception as ex:
            log.warning("No cover for %s: %s", pdf, ex)
            return ""
    return name


def _subs(area: str) -> list[str]:
    """Every category under an area, at any depth, as the pages show them: 'Colour', 'Colour › Palettes'."""
    return [c.path.split(taxonomy.SEP, 1)[1].replace(taxonomy.SEP, " › ") for c in taxonomy.descendants(area)]


# ---- the notes' wall properties ----------------------------------------------------------------------------------

def _set_properties(it: dict) -> None:
    """cover / summary / my_note in the note's frontmatter, right after `saved`, so the wall can show them."""
    note = config.VAULT / it["note"]
    md = note.read_text("utf-8")
    m = re.match(r"---\n(.*?)\n---\n", md, re.S)
    if not m:
        return
    lines = [l for l in m.group(1).split("\n") if l.split(":", 1)[0] not in _PROPS]
    at = next((i + 1 for i, l in enumerate(lines) if l.startswith("saved:")), len(lines))
    mine = " · ".join(n["text"].replace("\n", " ") for n in it["mine"])
    values = {
        "cover": f"[[{it['cover'].rsplit('/', 1)[-1]}]]" if it["cover"] else "",
        "summary": it["summary"],
        "my_note": mine if len(mine) <= 300 else mine[:299] + "…",
    }
    lines[at:at] = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in values.items() if v]
    text = "---\n" + "\n".join(lines) + "\n---\n" + md[m.end():]
    if text != md:
        note.write_text(text, "utf-8")


# ---- Wall.base -----------------------------------------------------------------------------------------------------

def _write_base(colours: dict[str, str]) -> None:
    p = config.VAULT / BASE
    old = p.read_text("utf-8") if p.exists() else None
    if old is not None and _MARK not in old:  # Obsidian saved a change you made to a view: it's yours now
        return
    text = _base_yaml(colours)
    if text != old:
        p.write_text(text, "utf-8")


def _base_yaml(colours: dict[str, str]) -> str:
    # the card picture: the item's cover, else its area's colour (the same colours as the graph)
    picture = json.dumps(GREY)
    for area, hexc in reversed(colours.items()):
        a = json.dumps(area)
        picture = f'if(note.category == {a} || note.category.startsWith({json.dumps(area + "/")}), "{hexc}", {picture})'
    picture = f"if(note.cover, note.cover, {picture})"
    q = lambda s: json.dumps(s, ensure_ascii=False)
    newest = "    sort:\n      - property: note.saved\n        direction: DESC\n"
    cards = "    image: formula.picture\n    imageAspectRatio: 1.1\n    cardSize: 220\n"
    by_topic = "    groupBy:\n      property: note.category\n      direction: ASC\n"
    return (
        f"{_MARK} while this line is here. Change a view in Obsidian and it stops.\n"
        "filters:\n"
        "  and:\n"
        "    - file.hasProperty(\"category\")\n"
        "    - file.hasProperty(\"saved\")\n"
        "    - not:\n"
        f"        - file.inFolder({q(vault.PROJECTS)})\n"
        f"        - file.inFolder({q(vault.CONCEPTS)})\n"
        "formulas:\n"
        f"  picture: {q(picture)}\n"
        f"  topic: {q(_TOPIC)}\n"
        "properties:\n"
        "  file.name:\n    displayName: Title\n"
        "  formula.topic:\n    displayName: Topic\n"
        "  note.my_note:\n    displayName: My note\n"
        "  note.summary:\n    displayName: Gist\n"
        "  note.concepts:\n    displayName: Tools & ideas\n"
        "  note.projects:\n    displayName: Projects\n"
        "  note.also_in:\n    displayName: Also in\n"
        "  note.type:\n    displayName: Type\n"
        "  note.saved:\n    displayName: Saved\n"
        "views:\n"
        "  - type: cards\n    name: Wall\n"
        "    order:\n      - file.name\n      - formula.topic\n      - note.my_note\n      - note.summary\n"
        + newest + cards +
        "  - type: cards\n    name: By topic\n"
        + by_topic +
        "    order:\n      - file.name\n      - note.my_note\n      - note.summary\n"
        + newest + cards +
        "  - type: table\n    name: Compare\n"
        + by_topic +
        "    order:\n      - file.name\n      - note.my_note\n      - note.summary\n      - note.concepts\n"
        "      - note.also_in\n      - note.projects\n      - note.type\n      - note.saved\n"
        + newest +
        "  - type: cards\n    name: My words\n"
        "    filters:\n      and:\n        - file.hasProperty(\"my_note\")\n"
        "    order:\n      - file.name\n      - note.my_note\n      - formula.topic\n"
        + newest + cards
    )


# ---- Boards/<area> board.canvas ------------------------------------------------------------------------------------

CARD, TOPIC = "omni-card-", "omni-topic-"
W, H, GAP = 400, 520, 40  # card size and spacing on a board


def board_path(area: str) -> str:
    return f"{BOARDS}/{area} board.canvas"


def _sync_boards(its: list[dict], colours: dict[str, str]) -> None:
    """Add a card for each new item to its area's board, inside its topic's box. Your own layout is never touched:
    cards are only added (once), re-pointed when their note moves, and taken off a board when the item leaves it."""
    state = config.VAULT / vault.META / "boards.json"
    placed: dict[str, str] = json.loads(state.read_text("utf-8")) if state.exists() else {}
    boards: dict[str, dict] = {}
    for p in sorted((config.VAULT / BOARDS).glob("* board.canvas")):
        try:
            boards[p.name.removesuffix(" board.canvas")] = json.loads(p.read_text("utf-8") or "{}")
        except ValueError:  # half-saved or broken: leave it alone
            log.warning("Can't read %s; not updating it", p.name)
    for c in boards.values():
        c.setdefault("nodes", [])
        c.setdefault("edges", [])
    on_board = {n["id"]: area for area, c in boards.items() for n in c["nodes"]}

    changed, live = set(), set()
    order = {p: i for i, p in enumerate(taxonomy.paths())}  # topic boxes in Categories.md order, oldest card first
    for it in sorted(its, key=lambda it: (order.get(it["category"], len(order)), it["saved"])):
        nid, area = CARD + hashlib.sha1(it["id"].encode()).hexdigest()[:16], it["area"]
        live.add(nid)
        where = on_board.get(nid)
        if where and where != area:  # moved to another area
            _drop(boards[where], nid)
            changed.add(where)
            where = None
        if where:
            node = next(n for n in boards[where]["nodes"] if n["id"] == nid)
            if node.get("file") != it["note"]:
                node["file"] = it["note"]
                changed.add(where)
        elif placed.get(it["id"]) != area:  # new here (if you took it off this board yourself, it stays off)
            if area not in boards:
                boards[area] = _new_board(area)
            _place(boards[area], nid, it, colours.get(area, GREY))
            changed.add(area)
        placed[it["id"]] = area
    for area, c in boards.items():
        for nid in [n["id"] for n in c["nodes"] if n["id"].startswith(CARD) and n["id"] not in live]:
            _drop(c, nid)
            changed.add(area)

    for area in changed:
        p = config.VAULT / board_path(area)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(boards[area], indent="\t", ensure_ascii=False), "utf-8")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(placed, indent=2, ensure_ascii=False), "utf-8")


def _new_board(area: str) -> dict:
    tip = (f"**Brainstorm here.**\n\nDrag cards around, draw arrows between them and double-click empty space to "
           f"write your own ideas.\n\nNew {area} things you save show up in their topic's box. Omnaton never "
           "rearranges your cards.")
    return {"nodes": [{"id": "omni-tip", "type": "text", "text": tip, "x": 0, "y": 0, "width": 360, "height": 260}],
            "edges": []}


def _place(board: dict, nid: str, it: dict, colour: str) -> None:
    """Put the item's card in the first free spot of its topic's box (two cards wide), making the box if needed."""
    nodes = board["nodes"]
    gid = TOPIC + hashlib.sha1(it["category"].encode()).hexdigest()[:12]
    box = next((n for n in nodes if n["id"] == gid), None)
    if not box:
        right = max((n["x"] + n["width"] for n in nodes), default=-120)
        box = {"id": gid, "type": "group", "label": it["sub"] or it["area"], "color": colour,
               "x": right + 120, "y": 0, "width": 2 * W + 3 * GAP, "height": H + 2 * GAP}
        nodes.insert(0, box)  # boxes first, so they're drawn under the cards
    cards = [n for n in nodes if n["type"] != "group"]
    for row in range(10_000):
        for col in range(2):
            x, y = box["x"] + GAP + col * (W + GAP), box["y"] + GAP + row * (H + GAP)
            if not any(x < n["x"] + n["width"] and n["x"] < x + W and y < n["y"] + n["height"] and n["y"] < y + H
                       for n in cards):
                nodes.append({"id": nid, "type": "file", "file": it["note"], "x": x, "y": y, "width": W, "height": H})
                box["height"] = max(box["height"], y + H + GAP - box["y"])
                return


def _drop(board: dict, nid: str) -> None:
    board["nodes"] = [n for n in board["nodes"] if n["id"] != nid]
    board["edges"] = [e for e in board["edges"] if nid not in (e.get("fromNode"), e.get("toNode"))]


# ---- .omnaton/view.html -------------------------------------------------------------------------------------------

def _write_page(its: list[dict], colours: dict[str, str]) -> Path:
    used = {it["area"] for it in its}
    order = [a.path for a in taxonomy.areas()]
    areas = [{
        "name": a,
        "color": colours.get(a, GREY),
        "subs": [c.name for c in taxonomy.children(a)],
        "board": board_path(a) if (config.VAULT / board_path(a)).exists() else "",
    } for a in order + sorted(used - set(order)) if a in used]
    url = lambda rel: "../" + "/".join(quote(part) for part in rel.split("/")) if rel else ""
    page_items = []
    for it in its:
        it = dict(it)
        for key in ("cover", "video", "pdf", "page"):
            it[key] = url(it[key])
        for key in ("audio", "images", "voice"):
            it[key] = [url(r) for r in it[key]]
        it["frames"] = [{"src": url(f["src"]), "t": f["t"]} for f in it["frames"]]
        page_items.append(it)
    data = {"vault": str(config.VAULT), "made": datetime.now().isoformat(timespec="minutes"), "areas": areas,
            "items": page_items}
    html = Path(__file__).with_name("viewer.html").read_text("utf-8")
    html = html.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"), 1)
    out = config.VAULT / vault.META / PAGE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, "utf-8")
    return out
