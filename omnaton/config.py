"""Omnaton settings, loaded from .env (see .env.example)."""
import ipaddress
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _path(name: str, default: str) -> Path:
    p = Path(os.getenv(name) or default)
    return p if p.is_absolute() else ROOT / p


TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
# Comma-separated Telegram user ids allowed to use the bot. Empty = nobody (the bot tells you your id).
ALLOWED_USER_IDS = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

VAULT = _path("VAULT_PATH", "vault")

# Optional Instagram login, used only after an anonymous download fails: a cookies.txt file, or a browser to read from.
IG_COOKIES_FILE = str(_path("IG_COOKIES_FILE", "")) if os.getenv("IG_COOKIES_FILE") else ""  # make it with: omnaton cookies
IG_COOKIES_BROWSER = os.getenv("IG_COOKIES_BROWSER", "")  # e.g. "firefox", "chrome", "edge"

# Language you speak in voice notes ("en", "ml", "hi"…); empty = detect. Content you link to is always detected.
VOICE_LANGUAGE = os.getenv("VOICE_LANGUAGE", "en")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "large-v3-turbo")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cuda")  # "cuda" or "cpu"


# ---- Models ---------------------------------------------------------------------------------------------------------
# Every model is "provider:model" (split at the first ':', so "ollama:gemma4:latest" works). Lists are tried in order:
# when one fails, the next one is used.
#   PUBLIC_MODELS   public links (reels, YouTube, articles…)
#   PRIVATE_MODELS  your own files, photos, voice notes and thoughts. Local by default; an online model here is
#                   allowed, but the bot warns about it.
# A provider is a preset below, or any name with <NAME>_BASE_URL (+ <NAME>_API_KEY) set: an OpenAI-compatible server.
# Every preset's url can be changed with <NAME>_BASE_URL; its key is read from <NAME>_API_KEY.

@dataclass(frozen=True)
class Preset:
    kind: str  # "ollama" | "openai" (any OpenAI-compatible /chat/completions) | "anthropic"
    base_url: str
    default_model: str = ""


PRESETS = {
    # on this PC
    "ollama": Preset("ollama", os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434"), "gemma4:latest"),
    "lmstudio": Preset("openai", "http://127.0.0.1:1234/v1"),
    "llamacpp": Preset("openai", "http://127.0.0.1:8080/v1"),
    "vllm": Preset("openai", "http://127.0.0.1:8000/v1"),
    "jan": Preset("openai", "http://127.0.0.1:1337/v1"),
    "localai": Preset("openai", "http://127.0.0.1:8080/v1"),
    # online
    "anthropic": Preset("anthropic", "", "claude-opus-5-5"),
    "openai": Preset("openai", "https://api.openai.com/v1"),
    "gemini": Preset("openai", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-flash-latest"),
    "groq": Preset("openai", "https://api.groq.com/openai/v1", "meta-llama/llama-4-scout-17b-16e-instruct"),
    "openrouter": Preset("openai", "https://openrouter.ai/api/v1", "google/gemma-3-27b-it:free"),
    "mistral": Preset("openai", "https://api.mistral.ai/v1"),
    "deepseek": Preset("openai", "https://api.deepseek.com/v1"),
    "together": Preset("openai", "https://api.together.xyz/v1"),
    "xai": Preset("openai", "https://api.x.ai/v1"),
    "fireworks": Preset("openai", "https://api.fireworks.ai/inference/v1"),
    "cerebras": Preset("openai", "https://api.cerebras.ai/v1"),
}


@dataclass(frozen=True)
class Model:
    provider: str
    kind: str
    name: str
    base_url: str
    api_key: str

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.name}"

    @property
    def local(self) -> bool:
        """Runs on this PC or your own network, so nothing leaves it."""
        if self.kind == "anthropic":
            return False
        host = (urlparse(self.base_url).hostname or "").lower()
        if host == "localhost" or host.endswith(".local"):
            return True
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return False
        return ip.is_loopback or ip.is_private


def model(spec: str, *, base_url: str = "", api_key: str = "") -> Model:
    """'provider:model' (or just 'provider' for its default model) -> Model. Raises ValueError if it can't be used."""
    provider, _, name = spec.strip().partition(":")
    provider = provider.strip().lower()
    env = re.sub(r"\W", "_", provider).upper()
    preset = PRESETS.get(provider)
    url = base_url or os.getenv(f"{env}_BASE_URL") or (preset.base_url if preset else "")
    if not preset and not url:
        raise ValueError(f"unknown provider '{provider}' in '{spec}': use one of {', '.join(PRESETS)}, "
                         f"or set {env}_BASE_URL to an OpenAI-compatible server")
    name = name.strip() or (preset.default_model if preset else "")
    if not name:
        raise ValueError(f"'{spec}' needs a model name: {provider}:<model>")
    key = api_key or os.getenv(f"{env}_API_KEY", "")
    return Model(provider, preset.kind if preset else "openai", name, url.rstrip("/"), key)


def models(text: str) -> list[Model]:
    return [model(s) for s in text.split(",") if s.strip()]


_NEW = ("PUBLIC_MODELS", "PRIVATE_MODELS", "PUBLIC_VISION_MODELS", "PRIVATE_VISION_MODELS")


def _legacy() -> tuple[list[Model], list[Model], list[Model]]:
    """(public, private, public vision) from the older settings (LLM_PROVIDER, LLM_MODEL, LLM_BASE_URL, LLM_API_KEY,
    OLLAMA_MODEL, VISION_MODEL), so a .env written before the model lists keeps working as it did, plus the local
    model as a fallback when the online one fails."""
    provider = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
    local = [model("ollama:" + (os.getenv("OLLAMA_MODEL") or (os.getenv("LLM_MODEL") if provider == "ollama" else "")
                                or "gemma4:latest"))]
    if provider == "ollama":
        return local, local, []
    name = "llm" if provider == "openai" else provider  # "openai" used to mean any server at LLM_BASE_URL
    kw = {"base_url": os.getenv("LLM_BASE_URL", ""), "api_key": os.getenv("LLM_API_KEY", "")}
    preset = PRESETS.get(provider)
    if not (kw["api_key"] or os.getenv(f"{name.upper()}_API_KEY")):
        return local, local, []  # no key: everything local, as before
    try:
        text = model(f"{name}:{os.getenv('LLM_MODEL') or (preset.default_model if preset else '')}", **kw)
        vision = os.getenv("VISION_MODEL", "")
        return [text] + local, local, ([model(f"{name}:{vision}", **kw)] + local if vision else [])
    except ValueError as e:
        print(f"[omnaton] LLM_PROVIDER={provider}: {e}; using the local model", flush=True)
        return local, local, []


def _lists() -> list[list[Model]]:
    if any(os.getenv(v) for v in _NEW):
        public, private, public_vision, private_vision = (models(os.getenv(v, "")) for v in _NEW)
        private = private or models("ollama")
        public = public or private
    else:
        public, private, public_vision = _legacy()
        private_vision = []
    return [public, private, public_vision or public, private_vision or private]


PUBLIC_MODELS, PRIVATE_MODELS, PUBLIC_VISION_MODELS, PRIVATE_VISION_MODELS = _lists()

# Speech-to-text for content you link to: "local" (faster-whisper on this PC) or any OpenAI-compatible provider with
# /audio/transcriptions (groq, openai, a local whisper server…), as "provider" or "provider:model".
# Your own voice notes are always transcribed on this PC.
_TRANSCRIBE_DEFAULTS = {"groq": "whisper-large-v3-turbo", "openai": "whisper-1"}
TRANSCRIBE_PROVIDER = os.getenv("TRANSCRIBE_PROVIDER", "local").strip().lower()
TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "")


def transcriber() -> Model | None:
    """The online/remote speech-to-text model, or None for local whisper."""
    if TRANSCRIBE_PROVIDER in ("", "local"):
        return None
    provider, _, name = TRANSCRIBE_PROVIDER.partition(":")
    name = TRANSCRIBE_MODEL or name or _TRANSCRIBE_DEFAULTS.get(provider, "whisper-1")
    return model(f"{provider}:{name}")
# Daily digest on Telegram at this local time (HH:MM); empty = off.
DIGEST_TIME = os.getenv("DIGEST_TIME", "21:00")
MAX_FRAMES = int(os.getenv("MAX_FRAMES", "8"))
# Videos up to this length are treated like reels/shorts (video + on-screen text); longer ones get audio + transcript only.
SHORT_MAX_SECONDS = int(os.getenv("SHORT_MAX_SECONDS", "180"))
# Telegram: wait this long after your last message for more (e.g. your thoughts about a link) before saving.
NOTE_WAIT_SECONDS = int(os.getenv("NOTE_WAIT_SECONDS", "30"))
# Scanned PDFs: how many pages to read with the vision model.
PDF_OCR_MAX_PAGES = int(os.getenv("PDF_OCR_MAX_PAGES", "15"))


def _find_ffmpeg() -> str:
    if found := os.getenv("FFMPEG") or shutil.which("ffmpeg"):
        return found
    # winget installs aren't on PATH until a new login session
    pkgs = Path(os.getenv("LOCALAPPDATA", "")) / "Microsoft/WinGet/Packages"
    hits = sorted(pkgs.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")) if pkgs.exists() else []
    return str(hits[-1]) if hits else "ffmpeg"


FFMPEG = _find_ffmpeg()
FFPROBE = str(Path(FFMPEG).with_name("ffprobe" + Path(FFMPEG).suffix)) if Path(FFMPEG).is_file() else "ffprobe"
