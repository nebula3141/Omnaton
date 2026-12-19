"""Write saved items into an Obsidian vault as linked notes.

vault/
  Home.md                                   your areas, with counts, and the picture wall
  Wall.base, Boards/, .omnaton/view.html   ways to see it all at once (see overview.py)
  Categories.md, About me.md                the category tree and your profile (edit them; see taxonomy.py)
  Concepts/GSAP.md                          one note per tool/technique, backlinks to every item mentioning it
  Projects/Corner Cafe.md                   one note per project (made separately); items link to them
  Design/Design.md                          hub for an area
  Design/Motion/Design › Motion.md          hub for a sub-category, listing its items (and the ones also listed there)
  Design/Motion/2026-09-27 Motion One Animations/
      Motion One Animations.md              the knowledge note (embeds the video / audio / images / pdf)
      Motion One Animations.mp4             what was saved (video, audio, image(s), document)
      Motion One Animations - transcript.md
      Motion One Animations - on-screen text.md
      Motion One Animations - text.md       full text of a document / web page
      … - full page.jpg                     a web page: screenshot of all of it (the note shows the first screen)
      Motion One Animations 00m03s.jpg ...  keyframes
File names are kept unique across the vault so plain [[wikilinks]] always resolve.
An item's folder is in its main category; it can also be listed in other categories (`also_in`), which only shows in
its note, its index entry and those categories' hubs.
"""
import json
import re
import shutil
from datetime import date
from pathlib import Path

from . import config, taxonomy
from .extract import Knowledge
from .sources import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, Material

CONCEPTS = "Concepts"
PROJECTS = "Projects"
META = ".omnaton"


def _index_path() -> Path:
    return config.VAULT / META / "index.json"


def load_index() -> dict:
    p = _index_path()
    return json.loads(p.read_text("utf-8")) if p.exists() else {}


def _save_index(index: dict) -> None:
    p = _index_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(index, indent=2, ensure_ascii=False), "utf-8")


def _safe(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|#^\[\]]', "", name).strip().strip(".")
    return re.sub(r"\s+", " ", name)[:80] or "Untitled"


def concepts() -> list[str]:
    d = config.VAULT / CONCEPTS
    return sorted(p.stem for p in d.glob("*.md")) if d.exists() else []


def projects() -> list[str]:
    d = config.VAULT / PROJECTS
    return sorted(p.stem for p in d.glob("*.md") if p.stem != PROJECTS) if d.exists() else []


def _folder(path: str) -> Path:
    return config.VAULT.joinpath(*path.split(taxonomy.SEP))


def hub(path: str) -> str:
    """Name of a category's hub note: 'Design' or 'Design › Motion'."""
    return taxonomy.label(path)


def _unique_base(title: str) -> str:
    # not .omnaton: a file being saved waits in .omnaton/incoming under its own name, which would make "X" "X 2"
    stems = {p.stem.lower() for p in config.VAULT.rglob("*") if p.is_file() and META not in p.relative_to(config.VAULT).parts}
    base, n = _safe(title), 2
    while base.lower() in stems or any(st.startswith(base.lower() + " - ") for st in stems):
        base = f"{_safe(title)} {n}"
        n += 1
    return base


def _embed(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in IMAGE_EXT:
        return f"![[{name}|400]]"
    if ext in VIDEO_EXT:
        return f"![[{name}|360]]"
    if ext in AUDIO_EXT or ext == ".pdf":
        return f"![[{name}]]"
    return f"📎 [[{name}]]"


def _ts(t: float) -> str:
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def _yaml_list(items: list[str]) -> str:
    return "[" + ", ".join(json.dumps(i, ensure_ascii=False) for i in items) + "]"


def write(m: Material, k: Knowledge, category: str, also: list[str] | None = None) -> Path:
    base = _unique_base(k.title)
    folder = _folder(category) / f"{date.today().isoformat()} {base}"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        return _fill(folder, base, m, k, category, list(also or []))
    except BaseException:  # don't leave half-written items behind
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _fill(folder: Path, base: str, m: Material, k: Knowledge, category: str, also: list[str]) -> Path:
    raw: list[tuple[str, str]] = []  # (note name, label) for the "Raw" section

    names = []
    for i, f in enumerate(m.files, 1):
        stem = base if len(m.files) == 1 else f"{base} {i}"
        if f.suffix.lower() == ".md":  # don't collide with the knowledge note itself
            stem += " (original)"
        dest = folder / f"{stem}{f.suffix.lower()}"
        shutil.move(f, dest)
        names.append(dest.name)
    voice_names = _move_voice(m.voice, folder, base)

    if m.transcript:
        tr = m.transcript
        lines = [f"# {base} — transcript", "", f"Source: {m.transcript_source} · language `{tr.language or '?'}` · [[{base}]]", ""]
        lines += [f"**{_ts(s)}** {txt}  " for s, _, txt in tr.segments] or ["_No speech detected._"]
        (folder / f"{base} - transcript.md").write_text("\n".join(lines) + "\n", "utf-8")
        raw.append((f"{base} - transcript", "Transcript"))

    if m.frames:
        lines = [f"# {base} — on-screen text", "", f"[[{base}]]", ""]
        for f in m.frames:
            dest = folder / f"{base} {f.path.stem}.jpg"
            shutil.move(f.path, dest)
            lines += [f"## {_ts(f.time)}", f"![[{dest.name}|300]]", ""]
            if f.scene:
                lines += [f"_{f.scene}_", ""]
            lines += [f.text if f.text else "_(no text)_", ""]
        (folder / f"{base} - on-screen text.md").write_text("\n".join(lines) + "\n", "utf-8")
        raw.append((f"{base} - on-screen text", "On-screen text"))

    if m.snapshot:  # a web page: how all of it looked
        dest = folder / f"{base} - full page.jpg"
        shutil.move(m.snapshot, dest)
        raw.append((dest.name, "Full page screenshot"))

    if m.body and m.kind in ("document", "article"):
        (folder / f"{base} - text.md").write_text(f"# {base} — {m.body_label.lower()}\n\n[[{base}]]\n\n{m.body}\n", "utf-8")
        raw.append((f"{base} - text", m.body_label))

    concept_names = []
    for c in k.concepts:
        name = _concept_name(c.name)
        concept_names.append(name)
        _add_to_concept(name, c.kind, category, base, c.what_it_says)

    tags = [m.kind] + ([m.platform.lower()] if m.platform else [])
    tags += [re.sub(r"[^\w/-]", "-", t.lower()).strip("-") for t in k.tags if t.strip()]
    is_url = m.source.startswith("http")
    if is_url:
        origin = f"[Original]({m.source})" + (f" by {m.author}" if m.author else "")
    else:
        origin = f"Source: {m.source}"
    thought = m.kind == "thought"
    md = [
        "---",
        f"type: {m.kind}",
        f"source: {json.dumps(m.source, ensure_ascii=False)}",
        f"author: {json.dumps(m.author, ensure_ascii=False)}",
        f"category: {json.dumps(category)}",
        *([f"also_in: {_yaml_list(also)}"] if also else []),
        f"saved: {date.today().isoformat()}",
        f"projects: {_yaml_list([f'[[{p}]]' for p in k.projects])}",
        f"concepts: {_yaml_list([f'[[{n}]]' for n in concept_names])}",
        f"tags: {_yaml_list(list(dict.fromkeys(tags)))}",
        "---",
        f"# {k.title}",
        "",
    ]
    md += _my_note(m.user_note, voice_names)  # the user's own words come first
    if thought:  # the recording *is* the content
        md += [line for n in voice_names for line in (_embed(n), "")]
    for_projects = "".join(f" · for [[{p}]]" for p in k.projects)
    md += [
        *[line for n in names for line in (_embed(n), "")],
        f"> {k.summary}",
        "",
        f"{_category_line(category, also)}{for_projects} · {origin}",
        "",
    ]
    if k.key_points:
        md += ["## Key points", *[f"- {p}" for p in k.key_points], ""]
    if k.details.strip():
        md += ["## Thoughts" if thought else "## Notes", k.details.strip(), ""]
    if k.action_items:
        md += ["## To do" if thought else "## Try this", *[f"- [ ] {a}" for a in k.action_items], ""]
    if k.concepts:
        md += ["## Concepts", *[f"- [[{n}]] ({c.kind}) — {c.what_it_says}" for n, c in zip(concept_names, k.concepts)], ""]
    if k.links:
        md += ["## Links & mentions", *[f"- {l}" for l in k.links], ""]
    if m.kind == "image" and m.body:
        md += ["## Text in image", m.body, ""]
    if thought and m.body:
        md += ["> [!quote]- Exactly what I said", *[f"> {l}" for l in m.body.splitlines()], ""]
    if m.caption:
        cap = m.caption if len(m.caption) < 3000 else m.caption[:3000] + "…"
        md += ["## Original caption / description", *[f"> {l}" for l in cap.splitlines()], ""]
    if raw:
        md += ["## Raw", *[f"- [[{n}|{label}]]" for n, label in raw], ""]
    note = folder / f"{base}.md"
    note.write_text("\n".join(md), "utf-8")

    index = load_index()
    index[m.id] = {
        "title": k.title,
        "base": base,
        "kind": m.kind,
        "category": category,
        **({"also": also} if also else {}),
        "folder": folder.relative_to(config.VAULT).as_posix(),
        "url": m.source if is_url else "",
        "saved": date.today().isoformat(),
    }
    _save_index(index)
    _write_hubs()
    return note


def _my_note(text: str, voice_names: list[str], when: str = "") -> list[str]:
    """The user's own words about an item, shown as a callout (with their voice recordings when they spoke them)."""
    if not text.strip():
        return []
    head = f"> [!note] My note{f' · {when}' if when else ''}"
    return [head, *[f"> {l}" for l in text.strip().splitlines()], *[f"> {_embed(n)}" for n in voice_names], ""]


def _move_voice(voice: list[Path], folder: Path, base: str) -> list[str]:
    names = []
    for i, f in enumerate(voice, 1):
        stem = f"{base} - my voice note" + (f" {i}" if len(voice) > 1 else "")
        n = 2
        while (folder / f"{stem}{f.suffix.lower()}").exists():  # adding to an item that already has voice notes
            stem, n = f"{base} - my voice note {n}", n + 1
        dest = folder / f"{stem}{f.suffix.lower()}"
        shutil.move(f, dest)
        names.append(dest.name)
    return names


def add_note(item_id: str, text: str, voice: list[Path]) -> Path:
    """Add more of the user's own words to an item that's already saved (sent again, or a reply to the bot's result)."""
    e = load_index()[item_id]
    folder = config.VAULT / e["folder"]
    note = folder / f"{e['base']}.md"
    md = note.read_text("utf-8")
    block = "\n".join(_my_note(text, _move_voice(voice, folder, e["base"]), date.today().isoformat()))
    if title := re.search(r"^# .*\n", md, re.M):  # right under the title, so the newest thoughts are on top
        md = f"{md[:title.end()]}\n{block}{md[title.end():]}"
    else:
        md = f"{md.rstrip()}\n\n{block}"
    note.write_text(md, "utf-8")
    from . import overview
    overview.sync()
    return note


def _concept_name(raw: str) -> str:
    """Reuse an existing concept note when only case/punctuation differs ('scroll-linked animations' == 'Scroll Linked Animations')."""
    name = _safe(raw)
    key = re.sub(r"[\W_]+", "", name).lower()
    for existing in concepts():
        if re.sub(r"[\W_]+", "", existing).lower() == key:
            return existing
    if name == name.lower() and re.fullmatch(r"[a-z ]+", name):  # plain lowercase words -> Title Case; leave code-ish names alone
        name = " ".join(w if len(w) <= 3 else w[:1].upper() + w[1:] for w in name.split(" "))  # keep npm, css, of
    return name


def _add_to_concept(name: str, kind: str, category: str, item: str, says: str) -> None:
    p = config.VAULT / CONCEPTS / f"{name}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(f"---\nkind: {kind}\ntags: [concept]\n---\n# {name}\n\n## Mentioned in\n", "utf-8")
    text = p.read_text("utf-8")
    line = f"- [[{item}]] ({taxonomy.label(category)}) — {says}"
    if f"[[{item}]]" not in text:
        p.write_text(text.rstrip("\n") + "\n" + line + "\n", "utf-8")


def move(media_id: str, new_category: str) -> str:
    """Move an item to another category: a path, or anything taxonomy.match understands ('#colour', 'AI tools')."""
    index = load_index()
    e = index[media_id]
    old_cat = e["category"]
    new_category = new_category if new_category in taxonomy.paths() else taxonomy.match(new_category)
    if not new_category:
        raise ValueError("That's not one of your categories. Send /cats to see them, or add it to Categories.md.")
    if new_category == old_cat:
        return new_category
    also = [a for a in e.get("also", []) if not taxonomy.related(a, new_category)]
    src = config.VAULT / e["folder"]
    dst = _folder(new_category) / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(src, dst)
    note = dst / f"{e['base']}.md"
    text = note.read_text("utf-8")
    text = text.replace(f"category: {json.dumps(old_cat)}", f"category: {json.dumps(new_category)}", 1)
    note.write_text(_set_also_text(text, new_category, also), "utf-8")
    old_mark, new_mark = f"[[{e['base']}]] ({taxonomy.label(old_cat)})", f"[[{e['base']}]] ({taxonomy.label(new_category)})"
    for c in (config.VAULT / CONCEPTS).glob("*.md"):
        t = c.read_text("utf-8")
        if old_mark in t:
            c.write_text(t.replace(old_mark, new_mark), "utf-8")
    e["category"], e["folder"] = new_category, dst.relative_to(config.VAULT).as_posix()
    _store_also(e, also)
    _save_index(index)
    _write_hubs()
    return new_category


def set_also(media_id: str, also: list[str]) -> list[str]:
    """List an item in these other categories too (replacing the ones it had). Its folder doesn't move."""
    index = load_index()
    e = index[media_id]
    also = taxonomy.clean_also(e["category"], also)
    if also == e.get("also", []):
        return also
    note = config.VAULT / e["folder"] / f"{e['base']}.md"
    note.write_text(_set_also_text(note.read_text("utf-8"), e["category"], also), "utf-8")
    _store_also(e, also)
    _save_index(index)
    _write_hubs()
    return also


def _store_also(e: dict, also: list[str]) -> None:
    if also:
        e["also"] = also
    else:
        e.pop("also", None)


def _category_line(category: str, also: list[str]) -> str:
    """'Category: [[Design › Colour]] · also in [[Life › Food]]' (projects and the source follow it)."""
    return f"Category: [[{hub(category)}]]" + (" · also in " + ", ".join(f"[[{hub(a)}]]" for a in also) if also else "")


_CAT_LINE = re.compile(r"^Category: \[\[[^\]]*\]\](?: · also in \[\[[^\]]*\]\](?:, \[\[[^\]]*\]\])*)?", re.M)


def _set_also_text(text: str, category: str, also: list[str]) -> str:
    """The note's `also_in` property and its Category line, for this main category and these others."""
    text = re.sub(r"^also_in: .*\n", "", text, count=1, flags=re.M)
    if also:
        text = re.sub(r"^(category: .*\n)", lambda m: f"{m.group(1)}also_in: {_yaml_list(also)}\n", text, count=1,
                      flags=re.M)
    return _CAT_LINE.sub(lambda _: _category_line(category, also), text, count=1)


def _write_hubs() -> None:
    """A hub note per category in use (and its parents), Home with counts, and graph colours per area."""
    index = load_index()
    by_cat: dict[str, list[dict]] = {}  # filed here
    also_cat: dict[str, list[dict]] = {}  # filed elsewhere, also listed here
    for e in index.values():
        by_cat.setdefault(e["category"], []).append(e)
        for a in e.get("also", []):
            also_cat.setdefault(a, []).append(e)
    cats = set(by_cat) | set(also_cat)
    used = {taxonomy.SEP.join(c.split(taxonomy.SEP)[:i]) for c in cats for i in range(1, len(c.split(taxonomy.SEP)) + 1)}
    inside = lambda c, path: c == path or c.startswith(path + taxonomy.SEP)
    count = lambda path: sum(1 for e in index.values() if any(inside(c, path) for c in [e["category"], *e.get("also", [])]))
    newest = lambda es: sorted(es, key=lambda e: e["saved"], reverse=True)
    line = lambda e, extra="": f"- {e['saved']} · [[{e['base']}|{e['title']}]] · {e.get('kind', '')}{extra}"

    for path in sorted(used):
        children = sorted(c for c in used if c.rsplit(taxonomy.SEP, 1)[0] == path and c != path)
        parent = path.rsplit(taxonomy.SEP, 1)[0] if taxonomy.SEP in path else ""
        md = [f"# {hub(path)}", ""]
        if parent:
            md += [f"Part of [[{hub(parent)}]]", ""]
        md += [f"Items: {count(path)}", ""]
        if children:
            md += ["## Sub-categories", *[f"- [[{hub(c)}|{c.rsplit(taxonomy.SEP, 1)[-1]}]] ({count(c)})" for c in children], ""]
        if entries := newest(by_cat.get(path, [])):
            md += ["## Saved", *[line(e) for e in entries], ""]
        if entries := newest(also_cat.get(path, [])):
            md += ["## Also here", *[line(e, f" · filed in [[{hub(e['category'])}]]") for e in entries], ""]
        _folder(path).mkdir(parents=True, exist_ok=True)
        (_folder(path) / f"{hub(path)}.md").write_text("\n".join(md).rstrip() + "\n", "utf-8")
    _remove_stale_hubs(used)

    tops = sorted({c.split(taxonomy.SEP)[0] for c in cats})
    home = ["# Home", "", "Your second brain, by area. Edit [[Categories]] to change the areas, [[About me]] to change "
            "how notes are written.", ""]
    home += [f"- [[{t}]] ({count(t)})" for t in tops]
    if projects():
        home += ["", "Projects: " + " · ".join(f"[[{p}]]" for p in projects())]
    from . import overview
    overview.sync()
    boards = [t for t in tops if (config.VAULT / overview.board_path(t)).exists()]
    if boards:
        home += ["", "Brainstorm boards: " + " · ".join(f"[[{overview.board_path(t)}|{t}]]" for t in boards)]
    home += ["", f"Every tool & technique has a note in `{CONCEPTS}`. Open Graph view to see how it all connects."]
    home += ["", "## Everything you saved", f"![[{overview.BASE}#Wall]]"]
    (config.VAULT / "Home.md").write_text("\n".join(home) + "\n", "utf-8")
    _graph_colours()



def _remove_stale_hubs(used: set[str]) -> None:
    """Delete hub notes (and then-empty folders) of categories nothing is filed in any more, e.g. after a move."""
    for p in sorted(config.VAULT.rglob("*.md"), key=lambda p: -len(p.parts)):
        rel = p.parent.relative_to(config.VAULT)
        if not rel.parts or rel.parts[0] in (CONCEPTS, PROJECTS, META):
            continue
        path = taxonomy.SEP.join(rel.parts)
        if p.stem == hub(path) and path not in used:
            p.unlink()
    for d in sorted((d for d in config.VAULT.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
        if d.relative_to(config.VAULT).parts[0] not in (META, ".obsidian") and not any(d.iterdir()):
            try:
                d.rmdir()
            except OSError:  # open in Obsidian / Explorer right now; it'll go next time
                pass


_PALETTE = [0xE8590C, 0x1C7ED6, 0x7048E8, 0xE03131, 0x2F9E44, 0xF08C00, 0x0CA678, 0xD6336C, 0x868E96]


def area_colours() -> dict[str, str]:
    """Each area of Categories.md and its colour, the same everywhere: graph, wall, boards, browser page."""
    tops = list(dict.fromkeys(c.path.split(taxonomy.SEP)[0] for c in taxonomy.load()))
    return {t: f"#{_PALETTE[i % len(_PALETTE)]:06x}" for i, t in enumerate(tops)}


def _graph_colours() -> None:
    """Colour Obsidian's graph by area (keeps any other graph settings you've changed)."""
    p = config.VAULT / ".obsidian" / "graph.json"
    try:
        settings = json.loads(p.read_text("utf-8")) if p.exists() else {}
    except ValueError:
        settings = {}
    groups = [{"query": f'path:"{t}/"', "color": {"a": 1, "rgb": int(c[1:], 16)}} for t, c in area_colours().items()]
    groups.append({"query": f'path:"{CONCEPTS}/"', "color": {"a": 1, "rgb": 0xADB5BD}})
    if settings.get("colorGroups") != groups:
        settings["colorGroups"] = groups
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(settings, indent=2), "utf-8")
