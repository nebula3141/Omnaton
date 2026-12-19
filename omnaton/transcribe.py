"""Speech-to-text: faster-whisper on this PC, or any OpenAI-compatible /audio/transcriptions API (Groq, OpenAI, a
whisper server on your network…) for content you link to."""
import gc
import html
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import config


def _add_cuda_dlls() -> None:
    """On Windows, the pip-installed CUDA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12) aren't on the DLL path."""
    if sys.platform != "win32":
        return
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for lib in ("cublas", "cudnn", "cuda_runtime"):
            d = Path(base) / lib / "bin"
            if d.is_dir():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ["PATH"]


@dataclass
class Transcript:
    language: str
    segments: list[tuple[float, float, str]]

    @property
    def text(self) -> str:
        return " ".join(s[2] for s in self.segments).strip()


def transcribe(video: Path, *, voice_note: bool = False) -> Transcript:
    """voice_note: the user talking. Always transcribed on this PC, in their language (VOICE_LANGUAGE)."""
    if not voice_note and (remote := config.transcriber()):
        return _remote(remote, video)
    language = (config.VOICE_LANGUAGE or None) if voice_note else None
    _add_cuda_dlls()
    from faster_whisper import WhisperModel

    device = config.WHISPER_DEVICE
    try:
        model = WhisperModel(config.WHISPER_MODEL, device=device, compute_type="float16" if device == "cuda" else "int8")
        return _run(model, video, language)
    except RuntimeError as e:
        if device != "cuda":
            raise
        print(f"[whisper] CUDA failed ({e}); falling back to CPU", flush=True)
        model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
        return _run(model, video, language)
    finally:
        # Free VRAM so the Ollama model that runs next has room.
        model = None
        gc.collect()


def _run(model, video: Path, language: str | None) -> Transcript:
    segments, info = model.transcribe(
        str(video),
        language=language,
        vad_filter=True,  # skip background music; avoids hallucinated "thanks for watching"
        condition_on_previous_text=False,
        beam_size=5,
    )
    segs = [(s.start, s.end, s.text.strip()) for s in segments if s.text.strip()]
    return Transcript(language=info.language, segments=segs)


def _remote(m: config.Model, video: Path) -> Transcript:
    if not m.api_key and not m.local:
        raise RuntimeError(f"TRANSCRIBE_PROVIDER={m.provider} needs {m.provider.upper()}_API_KEY in .env")
    audio = video.with_name("audio.mp3")  # small mono mp3 stays well under the upload limit
    subprocess.run([config.FFMPEG, "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio)], check=True)
    with audio.open("rb") as f:
        r = httpx.post(
            f"{m.base_url}/audio/transcriptions",
            headers={"Authorization": f"Bearer {m.api_key}"} if m.api_key else {},
            data={"model": m.name, "response_format": "verbose_json"},
            files={"file": (audio.name, f, "audio/mpeg")},
            timeout=300,
        )
    if r.status_code >= 400:
        raise RuntimeError(f"{m.label} transcription error {r.status_code}: {r.text[:500]}")
    j = r.json()
    if not j.get("segments"):  # servers that ignore verbose_json return just the text
        text = (j.get("text") or "").strip()
        return Transcript(language=j.get("language", ""), segments=[(0.0, 0.0, text)] if text else [])
    # no_speech_prob: whisper's guess that a segment is music/silence (those produce junk text)
    segs = [(s["start"], s["end"], s["text"].strip()) for s in j["segments"]
            if s["text"].strip() and s.get("no_speech_prob", 0) < 0.6]
    return Transcript(language=j.get("language", ""), segments=segs)


_CUE = re.compile(r"(\d+:)?(\d+):(\d+)[.,](\d+)\s+-->\s+(\d+:)?(\d+):(\d+)[.,](\d+)")


def _secs(h, m, s, ms) -> float:
    return int((h or "0:")[:-1]) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_vtt(path: Path, language: str = "") -> Transcript:
    """Uploader subtitles (.vtt) -> the same segments whisper produces."""
    segs: list[tuple[float, float, str]] = []
    blocks = re.split(r"\n\s*\n", path.read_text("utf-8", errors="replace").replace("\r", ""))
    for block in blocks:
        lines = block.strip().split("\n")
        for i, line in enumerate(lines):
            if m := _CUE.search(line):
                g = m.groups()
                text = " ".join(re.sub(r"<[^>]+>", "", l).strip() for l in lines[i + 1:]).strip()
                if text and (not segs or segs[-1][2] != text):
                    segs.append((_secs(*g[:4]), _secs(*g[4:]), html.unescape(text)))
                break
    return Transcript(language=language, segments=segs)
