"""Turn a link or file the user sent into one Material the rest of the pipeline understands. (Your own words alone: thought.py.)"""
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, download, webpage
from .documents import read_document, read_webpage
from .frames import Frame, duration, read_frames, read_image
from .transcribe import Transcript, parse_vtt, transcribe

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".3gp"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac", ".wma"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}

KIND_LABEL = {
    "short": "short video", "video": "video", "audio": "audio recording", "image": "image",
    "document": "document", "article": "web page", "thought": "the user's own thoughts",
}

Progress = Callable[[str], None]


@dataclass
class Material:
    id: str
    kind: str  # short | video | audio | image | document | article (any web page) | thought
    source: str  # URL, or what was sent ("Telegram: plan.pdf")
    platform: str = ""  # Instagram, Youtube, TikTok, …
    title_hint: str = ""
    author: str = ""
    caption: str = ""  # post caption / video description / chapters
    files: list[Path] = field(default_factory=list)  # kept in the vault; images/video/audio/pdf get embedded
    transcript: Transcript | None = None
    transcript_source: str = ""  # "uploader subtitles" | "whisper"
    frames: list[Frame] = field(default_factory=list)
    body: str = ""  # document / article / image text, or the note itself
    body_label: str = ""
    user_note: str = ""  # what the user typed or said about this item
    voice: list[Path] = field(default_factory=list)  # their voice notes about it, kept next to the note
    snapshot: Path | None = None  # screenshot of a whole web page, kept next to the note
    duration: float | None = None

    def describe(self) -> str:
        d = f" ({int(self.duration // 60)} min {int(self.duration % 60)} s)" if self.duration else ""
        on = f" from {self.platform}" if self.platform else ""
        return f"{KIND_LABEL[self.kind]}{on}{d}"


def short_hash(*parts: str) -> str:
    return hashlib.sha1("\x00".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


# ---- links -------------------------------------------------------------------------------------------------

def from_probe(p: download.Probe, work: Path, progress: Progress) -> Material:
    info = p.info
    m = Material(
        id=p.key,
        kind="video" if p.is_long else "short",
        source=info.get("webpage_url") or p.url,
        platform=info.get("extractor_key", ""),
        title_hint=info.get("title") or "",
        author=info.get("uploader") or info.get("channel") or info.get("uploader_id") or "",
        caption=_caption(info),
        duration=info.get("duration"),
    )
    if m.kind == "short":
        progress("⬇️ Downloading video…")
        video = download.fetch_video(p, work)
        m.files = [video]
        _video_contents(m, video, work, progress)
    else:
        progress("⬇️ Downloading audio…")
        audio, subs = download.fetch_audio(p, work)
        m.files = [audio]
        if subs:
            m.transcript, m.transcript_source = parse_vtt(subs, download.subtitle_lang(info) or ""), "uploader subtitles"
        else:
            progress("🎙️ No subtitles from the uploader — transcribing audio…")
            m.transcript, m.transcript_source = transcribe(audio), "whisper"
    return m


def _caption(info: dict) -> str:
    text = (info.get("description") or "").strip()
    if not text and info.get("title") and info.get("extractor_key") == "Instagram":
        text = info["title"]
    if chapters := info.get("chapters"):
        text += "\n\nChapters:\n" + "\n".join(f"{int(c['start_time'] // 60):02d}:{int(c['start_time'] % 60):02d} {c.get('title', '')}" for c in chapters)
    return text.strip()


def web_id(url: str) -> str:
    return "web:" + short_hash(url.split("#")[0])


def from_webpage(url: str, work: Path, progress: Progress) -> Material:
    """Open the page in a headless browser and read it; a link to a file is read like a file you sent."""
    progress("🌐 Opening the page in the browser…")
    try:
        page = webpage.read(url, work / "page")
    except webpage.NoBrowser as e:
        progress(f"⚠️ The browser didn't start ({e}). Reading the page without it…")
        title, author, text = read_webpage(url)
        return Material(id=web_id(url), kind="article", source=url, title_hint=title, author=author, body=text,
                        body_label="Page text")
    if page.file:
        m = from_files([(page.file, short_hash(url))], work, progress)
        m.id, m.source = web_id(url), url
        return m

    m = Material(id=web_id(url), kind="article", source=url, title_hint=page.title, author=page.author,
                 body=page.text, body_label="Page text", files=[page.top] if page.top else [], snapshot=page.full)
    if len(page.text) < 200:  # an image-heavy page, a canvas app…: read what the screenshots show
        parts = []
        shots = webpage.tiles(page.full, work / "page") if page.full else [page.top]
        for i, p in enumerate(shots, 1):
            progress(f"👀 The page has almost no text, reading its screenshots {i}/{len(shots)}…")
            text, desc = read_image(p)
            parts.append(f"{desc}\n{text}".strip())
        m.body, m.body_label = "\n\n".join(filter(None, [page.text, *parts])), "Text read from the page"
    if not m.body.strip():
        raise RuntimeError("Couldn't find anything to read on that page.")
    return m


# ---- files -------------------------------------------------------------------------------------------------

def from_files(files: list[tuple[Path, str]], work: Path, progress: Progress) -> Material:
    """files: (local path, stable id such as Telegram's file_unique_id). Several images = one album note."""
    mid = "file:" + (files[0][1] if len(files) == 1 else short_hash(*(uid for _, uid in files)))
    paths = [p for p, _ in files]
    names = ", ".join(p.name for p in paths)
    m = Material(id=mid, kind="document", source=f"sent file: {names}", title_hint=paths[0].stem, files=paths)

    exts = {p.suffix.lower() for p in paths}
    if exts <= IMAGE_EXT:
        m.kind, m.body_label = "image", "Text in image"
        parts = []
        for i, p in enumerate(paths, 1):
            progress(f"👀 Reading image {i}/{len(paths)}…" if len(paths) > 1 else "👀 Reading the image…")
            text, desc = read_image(p)
            head = f"Image {i}" if len(paths) > 1 else "Image"
            parts.append(f"{head}: {desc}\n{text}".strip())
        m.body = "\n\n".join(parts)
        m.title_hint = ""
        return m

    first = paths[0]
    ext = first.suffix.lower()
    if ext in VIDEO_EXT:
        m.duration = duration(first)
        m.kind = "short" if m.duration <= config.SHORT_MAX_SECONDS else "video"
        _video_contents(m, first, work, progress)
    elif ext in AUDIO_EXT:
        m.kind, m.duration = "audio", duration(first)
        progress("🎙️ Transcribing…")
        m.transcript, m.transcript_source = transcribe(first), "whisper"
    else:
        progress("📄 Reading the document…")
        m.body, m.body_label = read_document(first, work / "pages", progress), "Document text"
    return m


def _video_contents(m: Material, video: Path, work: Path, progress: Progress) -> None:
    progress("🎙️ Transcribing speech…")
    m.transcript, m.transcript_source = transcribe(video), "whisper"
    progress("👀 Reading on-screen text…")
    m.frames = read_frames(video, work / "frames")
