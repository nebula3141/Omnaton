"""Turn a Material (caption, transcript, on-screen text, document text, the user's own words…) into a knowledge note,
then file it in the user's category tree.

The prompts are written for Gemini (public links) and work with the local model too. They carry the user's profile
(vault/About me.md) and category tree (vault/Categories.md), so editing those notes changes how everything is written
and filed.
"""
import re
from dataclasses import dataclass, field
from typing import Callable

from pydantic import BaseModel, Field

from . import llm, taxonomy
from .sources import Material

# Above this many characters, content is condensed chunk by chunk first so it fits the local model's context.
DIRECT_LIMIT = 14_000
CHUNK = 10_000
LONG_CONTENT = 3_000
FUN = "Life/Fun"


class Concept(BaseModel):
    name: str = Field(description="Canonical name in its usual spelling, e.g. 'GSAP', 'Romanian Deadlift', 'Container Queries'")
    kind: str = Field(description="One of: tool, library, technique, exercise, concept, person, product, resource, place, food")
    what_it_says: str = Field(description="One sentence: what the content says about it")


class Knowledge(BaseModel):
    title: str = Field(description="What it is, findable later (e.g. the tool's name + what it does). Max 8 words, "
                                   "no clickbait, no emojis.")
    summary: str = Field(description="The gist in 1-2 casual sentences")
    key_points: list[str] = Field(description="The concrete takeaways, one per item: 2-6 for a short clip, more only "
                                              "if the content is dense")
    details: str = Field(description="Only for long content (talks, articles, documents, long videos): thorough "
                                     "Markdown notes with ### headings, bullets and tables keeping the specifics. "
                                     "Empty string for short clips.")
    concepts: list[Concept] = Field(description="Specific named things worth looking up")
    action_items: list[str] = Field(description="Real next steps the content gives (a command to run, a setting to "
                                                "try, an exercise to do). Empty if nothing concrete.")
    links: list[str] = Field(description="URLs, @handles, repo or package names that appear in the input")
    tags: list[str] = Field(description="3-6 lowercase kebab-case tags")
    category: str = Field(default="", description="Leave empty; filing is a separate step")
    projects: list[str] = Field(default=[], description="Leave empty; filing is a separate step")


def _about() -> str:
    return f"<about_the_user>\n{taxonomy.profile()}\n</about_the_user>"


def system() -> str:
    return f"""You are Omnaton, the note-taker for one person's second brain (an Obsidian vault). Everything they save
passes through you: reels, YouTube videos, articles, GitHub repos, screenshots, PDFs and documents.

{_about()}

How to write the note:
- Write for this person in the style their profile asks for: casual, like their own notes. The gist, then the key points.
- Their own words about the item (if any) matter most: they say why they saved it. Let them shape the title and
  summary, and follow any instruction in them (e.g. "focus on the pricing part").
- Keep only what the item actually teaches, shows or recommends. Drop hype, "follow for more", ads, filler and
  self-promotion.
- Be concrete: names of tools, libraries, techniques, settings, commands, numbers, exercises. They should be able
  to act on the note without opening the original again.
- Concepts link this note to their other notes: include every specific named thing worth looking up (tools,
  libraries, frameworks, language features by their proper name, techniques, exercises, foods, people, products).
  Skip generic words, property values, file names and variables. Usually 2-8. Reuse an existing concept name when
  it's the same thing.
- Never invent facts, names, links or numbers that aren't in the input. Any part of the input can be empty or noisy
  (transcripts of music-only videos contain junk; on-screen text repeats); if it's mostly noise, say less.
- Write in English. Respond with JSON matching the schema."""


def condense(text: str, label: str, progress: Callable[[str], None], depth: int = 0) -> str:
    """Map-reduce long text into dense notes so it fits the model's context."""
    if len(text) <= DIRECT_LIMIT:
        return text
    if depth == 3:  # notes aren't shrinking any more; hand over what fits
        return text[:DIRECT_LIMIT]
    chunks, rest = [], text
    while rest:
        cut = len(rest) if len(rest) <= CHUNK else max(rest.rfind("\n", 0, CHUNK), rest.rfind(". ", 0, CHUNK), CHUNK // 2)
        chunks.append(rest[:cut + 1])
        rest = rest[cut + 1:]
    notes = []
    for i, chunk in enumerate(chunks, 1):
        progress(f"🧠 Reading long {label} — part {i}/{len(chunks)}…")
        notes.append(llm.chat(
            "You take dense, faithful notes. No intro, no filler.",
            f"This is part {i} of {len(chunks)} of a {label}. Write bullet-point notes of every useful fact, step, "
            f"name, number, example and recommendation in it.\n\n{chunk}",
        ).strip())
    return condense("\n\n".join(notes), label, progress, depth + 1)


@dataclass
class Filing:
    category: str
    fits: bool = True  # False: nothing really fit, this is just the closest
    runner_up: str = ""  # set when the bot couldn't decide between two
    projects: list[str] = field(default_factory=list)
    also: list[str] = field(default_factory=list)  # other categories it's also listed in (its folder is `category`)


def extract(m: Material, known_concepts: list[str], projects: list[str], category: str | None,
            progress: Callable[[str], None], also: list[str] | None = None) -> tuple[Knowledge, Filing]:
    """`category`: the user's own #category (already a path in the tree), or None to let the bot file it.
    `also`: more categories the user named (#colour #food), or None to let the bot decide."""
    sections = []
    if m.user_note:
        sections.append(("THE USER'S OWN WORDS ABOUT IT (why they saved it; matters most)", m.user_note))
    sections.append(("WHAT THIS IS", m.describe()))
    if m.title_hint:
        sections.append(("ORIGINAL TITLE", m.title_hint))
    if m.author:
        sections.append(("AUTHOR / CHANNEL", m.author))
    if m.caption:
        sections.append(("CAPTION / DESCRIPTION", condense(m.caption, "description", progress)))
    if m.transcript and m.transcript.text:
        sections.append((f"TRANSCRIPT ({m.transcript_source})", condense(m.transcript.text, "transcript", progress)))
    if m.frames:
        screen = "\n\n".join(f"[{int(f.time)}s] {f.text}" + (f"\n(scene: {f.scene})" if f.scene else "") for f in m.frames)
        sections.append(("ON-SCREEN TEXT (by frame)", screen))
    if m.body:
        sections.append((m.body_label.upper(), condense(m.body, m.body_label.lower(), progress)))

    content = "\n\n".join(f"{name}:\n{text}" for name, text in sections)
    prompt = f"{content}\n\nExisting concept names (reuse the exact spelling when it's the same thing): {known_concepts[:400]}"
    progress("🧠 Writing the note…")
    k = llm.structured(system(), prompt, Knowledge)
    # the concept list above is for spelling only; drop any concept the content doesn't actually mention
    k.concepts = [c for c in k.concepts if _mentioned(c.name, content)]

    # Small models write terse JSON; long content gets its notes from a separate free-text call.
    source_len = len(m.transcript.text if m.transcript else "") + len(m.body)
    if source_len > LONG_CONTENT:
        progress("📝 Writing detailed notes…")
        k.details = llm.chat(details_system(), content).strip()

    f = file_it(k, m.user_note, projects, category, also)
    _apply(k, f)
    return k, f


def _mentioned(name: str, content: str) -> bool:
    """Does the content mention this concept? Any meaningful word of its name will do ('Romanian Deadlift' ~ 'RDL'
    won't match, which only costs a link, never invents one)."""
    text = content.lower()
    words = [w for w in re.findall(r"\w+", name.lower()) if len(w) >= 3] or [name.lower()]
    return any(w in text for w in words)


def details_system() -> str:
    return f"""Write thorough, well-structured notes in Markdown about the content below, for this person's second brain,
so they never need to go back to the original.

{_about()}

Use ### headings for the main sections, bullets for the specifics, and tables where the content has rows of data
(steps, prices, comparisons, exercises). Keep every concrete argument, example, number, command, setting, name and
recommendation. If the user's own words ask for a particular focus, follow it. Casual tone. No title, intro sentence
or conclusion, and nothing that isn't in the content."""


# Filing is a few small decisions, area, then sub-category, then deeper while the tree goes deeper: one choice out of
# ~50 is too much for a small local model. Then one more: does it also belong somewhere else?

class _Area(BaseModel):
    area: str = Field(description="Exact name of the best area")
    fits: bool = Field(description="false if no area really fits and this is only the closest")
    runner_up: str = Field(description="Second-best area, or ''")
    sure: bool = Field(description="false only if area and runner_up fit about equally well")
    projects: list[str] = Field(description="Names from the user's project list that this is clearly for; usually []")


class _Sub(BaseModel):
    category: str = Field(description="Exact name of the best (or closest) sub-category")
    fits: bool = Field(description="false if none really fits and this is only the closest")
    runner_up: str = Field(description="Second-best sub-category, or ''")
    sure: bool = Field(description="false only if category and runner_up fit about equally well")


FILING_RULES = f"""- File by TOPIC: what the item is about, not where they'll use it. A colour palette saved for a client project
  is Design; the project is linked separately.
- Their own words, if any, are the best clue to what it's about.
- Ideas for their own content, posts or reels are Business (marketing), not Life. Life/Fun is only for jokes, memes
  and random entertainment.
- Copy names exactly from the list. Never invent one. If nothing really fits, pick the closest and set fits=false."""


def _describe_item(k: Knowledge, words: str) -> str:
    mine = f"Their own words about it: {words}\n" if words else ""
    return f"""{mine}Title: {k.title}
Summary: {k.summary}
Key points: {"; ".join(k.key_points[:6])}
Tags: {", ".join(k.tags)}"""


def filing_system(projects: list[str]) -> str:
    areas = "\n".join(f"- {a.name} — {a.desc}: " + ", ".join(c.name for c in taxonomy.children(a.path))
                      for a in taxonomy.areas())
    return f"""You file notes into one person's second brain.

{_about()}

Their areas (area — what it covers: its sub-categories):
{areas}

Their projects: {", ".join(projects) or "(none yet)"}

Pick the AREA this item belongs in.
{FILING_RULES}
- projects: only projects from their list that their own words or the content clearly mention or are clearly for.
Respond with JSON matching the schema."""


def _sub_system(node: taxonomy.Category, general: str | None = None) -> str:
    subs = "\n".join(f"- {c.name} — {c.desc}" for c in taxonomy.children(node.path))
    if general:  # below the first level, the broader category itself is an answer too
        subs += f"\n- {general} — about {node.name.lower()} as a whole, or none of the above"
    return f"""This note is about {taxonomy.label(node.path)} ({node.desc}). Which of these is it about?

{subs}

Answer with the name exactly as written above. Always pick one: if none fits well, pick the closest and set
fits=false. Respond with JSON matching the schema."""


class _Also(BaseModel):
    also: list[str] = Field(description="Paths from the tree it ALSO clearly belongs in besides its main one; usually []")


def _also_system(main: str) -> str:
    return f"""You file notes into one person's second brain. This note is filed in {main}.

{_about()}

Their category tree (path — what belongs there):
{taxonomy.for_prompt()}

Should it ALSO be listed somewhere else in the tree? Only when the content itself is about that other topic too, so
someone looking there would clearly expect to find it (a lemon-yellow palette taken from a food photo: also
Life/Food). Not for passing mentions, the tools it uses, or where they might use it later. At most 2; most notes: [].
Copy paths exactly from the tree. Respond with JSON matching the schema."""


def _also(prompt: str, main: str) -> list[str]:
    try:
        r = llm.structured(_also_system(main), prompt, _Also, last_call=True)
    except Exception:  # extra categories are a bonus; never fail a save over them
        return []
    return taxonomy.clean_also(main, r.also)[:2]


def _pick(answer: str, valid: list[str]) -> str | None:
    """'Code/Frontend', 'code › frontend' or 'frontend' -> 'Frontend' when that's one of the options."""
    by_key = {v.lower(): v for v in valid}
    a = re.split(r"\s+[—–-]\s+", answer.strip().lower())[0]  # models sometimes copy the description too
    return by_key.get(a) or by_key.get(re.split(r"\s*[/›>]\s*", a)[-1])


def _ask(system: str, prompt: str, schema, valid: list[str], field: str, last_call: bool = False):
    """Ask; if the answer isn't one of `valid` (after normalising), ask once more naming the options.
    The returned object's `field` (and runner_up) are normalised to an option, or '' if still invalid."""
    r = llm.structured(system, prompt, schema, last_call=last_call)
    if not _pick(getattr(r, field), valid):
        retry = f"{prompt}\n\n\"{getattr(r, field)}\" is not one of the options. Answer with exactly one of: {valid}"
        r = llm.structured(system, retry, schema, last_call=last_call)
    setattr(r, field, _pick(getattr(r, field), valid) or "")
    r.runner_up = _pick(r.runner_up, valid) or ""
    return r


def file_it(k: Knowledge, words: str, projects: list[str], category: str | None,
            also: list[str] | None = None) -> Filing:
    """Pick the main category (area, then down the tree as deep as it goes) and any others it also belongs in.
    `category` / `also`: what the user picked themselves (#tags); then the bot doesn't choose those."""
    prompt = _describe_item(k, words)
    areas = {a.name: a for a in taxonomy.areas()}
    a = _ask(filing_system(projects), prompt, _Area, list(areas), "area", last_call=bool(category and also is not None))
    known = {p.lower(): p for p in projects}
    linked = [known[p.lower()] for p in a.projects if p.lower() in known]
    if category:  # the user said where it goes; only the project links (and maybe other categories) were needed
        return Filing(category, projects=linked,
                      also=taxonomy.clean_also(category, also) if also is not None else _also(prompt, category))

    area = areas.get(a.area) or next(iter(areas.values()))  # _ask already normalised it; first area as a last resort
    best, node, fits = area.path, area, a.fits
    runner = areas[a.runner_up].path if not a.sure and a.runner_up in areas and a.runner_up != area.name else ""
    while kids := taxonomy.children(node.path):
        subs = {c.name: c for c in kids}
        general = f"{node.name} (in general)" if node is not area else None  # an area always gets a sub-category
        s = _ask(_sub_system(node, general), prompt, _Sub, list(subs) + ([general] if general else []), "category")
        if not s.category:  # still no valid answer: its runner-up, else the first one
            s.category, s.runner_up, s.fits = s.runner_up or next(iter(subs)), "", False
        if s.category == general:
            break
        if not s.sure and s.runner_up in subs and s.runner_up != s.category:
            runner = subs[s.runner_up].path  # the doubt closest to the answer is the one worth asking about
        fits = fits and s.fits
        node = subs[s.category]
        best = node.path
    if runner and taxonomy.related(runner, best):
        runner = ""
    return Filing(best, fits=fits, runner_up=runner, projects=linked,
                  also=taxonomy.clean_also(best, also) if also is not None else _also(prompt, best))


def _apply(k: Knowledge, f: Filing) -> None:
    k.category, k.projects = f.category, f.projects
    if f.category == FUN:  # fun stuff: one line, no write-up
        k.key_points, k.details, k.action_items = [], "", []
