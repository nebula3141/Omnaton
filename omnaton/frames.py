"""Read text and content from pictures: keyframes of a video, or standalone images / scanned pages."""
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import config, llm

FRAME_PROMPT = """This is a frame from a video. Reply in exactly this format:
TEXT:
<every piece of text visible in the frame, exactly as shown: titles, captions, code, UI labels, lists; keep line breaks; write NONE if there is no readable text>
SCENE: <one short sentence describing what is shown, e.g. a website demo, a person doing a squat, a code editor>"""

IMAGE_PROMPT = """Reply in exactly this format:
TEXT:
<every piece of text visible in the image, exactly as shown, in reading order; keep line breaks, lists and tables; write NONE if there is no readable text>
DESCRIPTION: <2-3 sentences on what the image shows and what is useful about it, e.g. what a diagram explains, the dish, the exercise, the product>"""


@dataclass
class Frame:
    time: float
    path: Path
    text: str
    scene: str


def _ask(prompt: str, path: Path, marker: str) -> tuple[str, str]:
    raw = llm.chat("You read text from images accurately.", prompt, images=[path], vision=True).strip()
    text, found, rest = raw.rpartition(marker)
    if not found:  # model skipped the second part
        text, rest = raw, ""
    text = text.strip().removeprefix("TEXT:").strip()
    if text.upper().rstrip(".") in ("NONE", "NO TEXT"):
        text = ""
    return text, rest.strip()


def read_image(path: Path) -> tuple[str, str]:
    """-> (text in the image, description)"""
    return _ask(IMAGE_PROMPT, path, "DESCRIPTION:")


def _dhash(path: Path, size: int = 8) -> int:
    img = Image.open(path).convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = list(img.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | (px[row * (size + 1) + col] > px[row * (size + 1) + col + 1])
    return bits


def duration(media: Path) -> float:
    out = subprocess.run([config.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(media)],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 0.0


def extract_frames(video: Path, out_dir: Path) -> list[tuple[float, Path]]:
    """Sample frames (1/s for short clips, sparser for long videos), drop near-duplicates, keep at most MAX_FRAMES."""
    every = max(1.0, duration(video) / (config.MAX_FRAMES * 4))
    tmp = out_dir / "_all"
    tmp.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [config.FFMPEG, "-v", "error", "-y", "-i", str(video), "-vf", f"fps=1/{every},scale='min(768,iw)':-2", "-q:v", "3", str(tmp / "%04d.jpg")],
        check=True,
    )
    distinct: list[tuple[float, Path]] = []
    last = None
    for i, p in enumerate(sorted(tmp.glob("*.jpg"))):
        h = _dhash(p)
        if last is None or bin(h ^ last).count("1") > 6:
            distinct.append((i * every, p))
            last = h
    if len(distinct) > config.MAX_FRAMES:
        step = len(distinct) / config.MAX_FRAMES
        distinct = [distinct[int(i * step)] for i in range(config.MAX_FRAMES)]

    kept = []
    for t, p in distinct:
        dest = out_dir / f"{int(t // 60):02d}m{int(t % 60):02d}s.jpg"
        shutil.move(p, dest)
        kept.append((t, dest))
    shutil.rmtree(tmp, ignore_errors=True)
    return kept


def read_frames(video: Path, out_dir: Path) -> list[Frame]:
    frames = []
    for t, path in extract_frames(video, out_dir):
        text, scene = _ask(FRAME_PROMPT, path, "SCENE:")
        frames.append(Frame(t, path, text, scene))
    return frames
