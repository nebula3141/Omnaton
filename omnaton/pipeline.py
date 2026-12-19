"""One message from the user -> one note in their second brain. All AI runs locally unless an online provider is set.

A "message" is everything the user sent together: a link or file, plus the text they typed and/or the voice notes they
recorded with it (their own words). Their words come first: they shape the title, summary and category.
Words without a link or file are the user's own thoughts and become one organized note (thought.py).
"""
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, download, llm, redact, sources, taxonomy, thought, vault
from .extract import Knowledge, extract
from .transcribe import transcribe


@dataclass
class Input:
    text: str = ""  # everything the user typed with it: may hold a link, a #category and/or their own words
    files: list[tuple[Path, str]] = field(default_factory=list)  # content to save (video, image, document…): (path, stable id)
    voice: list[tuple[Path, str]] = field(default_factory=list)  # the user talking: transcribed into their own words
    category: str | None = None  # explicit override (CLI)
    add_to: str | None = None  # id of a saved item to add these words to (a reply to one of the bot's results)


@dataclass
class Result:
    id: str
    note: Path
    category: str
    kind: str
    knowledge: Knowledge | None  # None when the item was already saved
    duplicate: bool = False
    added: bool = False  # the user's words were added to an existing note
    fits: bool = True  # False: no category really fit; filed in the closest one
    runner_up: str = ""  # set when the bot couldn't decide between two categories
    removed: int = 0  # secrets taken out (passwords, keys, payment details…)
    also: list[str] = field(default_factory=list)  # other categories it's listed in too


def interpret(text: str, has_files: bool) -> tuple[str | None, list[str], str]:
    """Split the user's text into (link, category paths, their words).
    '#colour' anywhere picks a category from the tree; '#colour #food' picks the main one and another it's also in.
    With a link or file, a few words on their own that name a category ('ai tools') do too. Everything else is the
    user's own words."""
    url = None if has_files else download.find_url(text)
    rest = text.replace(url, " ") if url else text
    url = url and download.clean_url(url)
    categories = []
    for m in re.finditer(r"(?<!\S)#([\w-]+(?:\s*›\s*[\w-]+)*)", rest):
        if (path := taxonomy.match(m.group(1).replace("-", " "))) and path not in categories:
            categories.append(path)
            rest = rest.replace(m.group(0), " ", 1)
    rest = rest.strip()
    if not categories and (url or has_files) and rest and len(rest.split()) <= 3:
        if path := taxonomy.match(rest):
            categories, rest = [path], ""
    return url, categories, rest


def process(inp: Input, progress: Callable[[str], None] = print) -> Result:
    # Public links may go to the online model; the user's own files, photos, voice notes and thoughts never leave the PC.
    public = not (inp.files or inp.voice) and bool(download.find_url(inp.text)) and not inp.add_to
    with llm.local_only(not public):
        return _process(inp, progress)


def _process(inp: Input, progress: Callable[[str], None]) -> Result:
    spoken = _listen(inp.voice, progress)
    text = "\n".join(filter(None, [inp.text, spoken]))
    keep_secrets = redact.wants_secrets(text)  # "yolo" anywhere = keep everything as sent
    if keep_secrets:
        text = redact.strip_yolo(text)
    url, categories, words = interpret(text, bool(inp.files))
    category = categories[0] if categories else None
    also = categories[1:] or None  # one #tag picks the main category; the bot may still list it elsewhere too
    removed = 0
    if not keep_secrets:
        words, removed = redact.redact(words)
    category = inp.category or category
    recordings = [p for p, _ in inp.voice]
    if removed and recordings:  # the recording itself says the secret: don't keep it
        recordings = []

    if inp.add_to:
        return _add_words(inp.add_to, words, recordings, removed)
    if not (url or inp.files or words):
        raise ValueError("Nothing to save — send a link, a file, some text or a voice note.")
    if not (url or inp.files):
        return _thought(words, inp.voice if recordings else [], category, also, removed, progress)

    probe = None
    if inp.files:
        mid = "file:" + (inp.files[0][1] if len(inp.files) == 1 else sources.short_hash(*(u for _, u in inp.files)))
    else:
        progress("🔎 Looking at the link…")
        probe = download.probe(url)
        mid = probe.key if probe and not probe.is_article else sources.web_id(url)

    if mid in vault.load_index():  # already saved: keep any new words, don't process it again
        return _add_words(mid, words, recordings, removed) if words else _existing(mid)

    work = config.VAULT / vault.META / "work" / re.sub(r"\W+", "_", mid)
    shutil.rmtree(work, ignore_errors=True)
    try:
        if inp.files:
            m = sources.from_files(inp.files, work, progress)
        elif probe and not probe.is_article:
            m = sources.from_probe(probe, work, progress)
        else:
            m = sources.from_webpage(url, work, progress)
        m.user_note, m.voice = words, recordings
        if inp.files and not keep_secrets:  # the user's own files: scrub what was read out of them
            removed += _scrub(m)

        k, f = extract(m, vault.concepts(), vault.projects(), category, progress, also)
        path = vault.write(m, k, f.category, f.also)
        return Result(m.id, path, f.category, m.kind, k, fits=f.fits, runner_up=f.runner_up, removed=removed,
                      also=f.also)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _scrub(m: sources.Material) -> int:
    """Remove secrets from text read out of the user's files. A file that contained any is not kept in the vault."""
    n = 0
    m.body, c = redact.redact(m.body)
    n += c
    for f in m.frames:
        f.text, c = redact.redact(f.text)
        n += c
    if m.transcript:
        segs = []
        for s, e, t in m.transcript.segments:
            t, c = redact.redact(t)
            n += c
            segs.append((s, e, t))
        m.transcript.segments = segs
    if n:
        m.files = []
    return n


def _listen(voice: list[tuple[Path, str]], progress: Callable[[str], None]) -> str:
    if not voice:
        return ""
    progress("🎙️ Listening…")
    text = "\n".join(t for p, _ in voice if (t := transcribe(p, voice_note=True).text))
    if not text:
        raise ValueError("I couldn't make out any words in that recording.")
    return text


def _thought(words: str, voice: list[tuple[Path, str]], category: str | None, also: list[str] | None,
             removed: int, progress: Callable[[str], None]) -> Result:
    mid = "thought:" + (sources.short_hash(*(u for _, u in voice)) if voice else sources.short_hash(words))
    if mid in vault.load_index():
        return _existing(mid)
    m = sources.Material(id=mid, kind="thought", source="my thoughts" + (" (voice note)" if voice else ""),
                         body=words, voice=[p for p, _ in voice])
    k, f = thought.organize(words, vault.projects(), category, progress, also)
    return Result(mid, vault.write(m, k, f.category, f.also), f.category, "thought", k, fits=f.fits,
                  runner_up=f.runner_up, removed=removed, also=f.also)


def _add_words(item_id: str, words: str, recordings: list[Path], removed: int = 0) -> Result:
    if not words:
        raise ValueError("There were no words to add.")
    e = vault.load_index()[item_id]
    return Result(item_id, vault.add_note(item_id, words, recordings), e["category"], e.get("kind", ""), None,
                  duplicate=True, added=True, removed=removed, also=e.get("also", []))


def _existing(item_id: str) -> Result:
    e = vault.load_index()[item_id]
    return Result(item_id, config.VAULT / e["folder"] / f"{e['base']}.md", e["category"], e.get("kind", ""), None,
                  duplicate=True, also=e.get("also", []))
