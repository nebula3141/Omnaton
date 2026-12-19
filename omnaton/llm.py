"""One chat() for every model: Ollama, any OpenAI-compatible server (LM Studio, llama.cpp, Gemini, Groq, OpenAI, …)
or Claude. Each call goes down a list of models (config.PUBLIC_MODELS / PRIVATE_MODELS) until one answers.

Privacy: inside `with private():` calls use PRIVATE_MODELS (local by default), whatever PUBLIC_MODELS says. The
pipeline uses it for everything except public links, so the user's own files, photos and voice notes stay on the PC.
"""
import base64
import contextvars
import json
import logging
import mimetypes
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import ollama
from pydantic import BaseModel, ValidationError

from . import config
from .config import Model

log = logging.getLogger("omnaton")
_private = contextvars.ContextVar("private", default=False)


@contextmanager
def private(on: bool = True):
    """Calls inside use PRIVATE_MODELS. Nested blocks can't switch it back off."""
    token = _private.set(on or _private.get())
    try:
        yield
    finally:
        _private.reset(token)


local_only = private  # older name


def chain(vision: bool = False) -> list[Model]:
    """The models a call made right now would try, in order."""
    if _private.get():
        return config.PRIVATE_VISION_MODELS if vision else config.PRIVATE_MODELS
    return config.PUBLIC_VISION_MODELS if vision else config.PUBLIC_MODELS


def online() -> bool:
    """Would a call made right now go to a model outside this PC first?"""
    models = chain()
    return bool(models) and not models[0].local


def describe() -> str:
    """One line for the logs: which models handle what."""
    pub = ", ".join(m.label for m in config.PUBLIC_MODELS)
    priv = ", ".join(m.label for m in config.PRIVATE_MODELS)
    warn = "" if all(m.local for m in config.PRIVATE_MODELS) else " ⚠️ some of your own stuff can go online"
    return f"public links → {pub}; your own stuff → {priv}{warn}"


class ModelError(RuntimeError):
    pass


def chat(system: str, prompt: str, *, images: list[Path] = (), schema: type[BaseModel] | None = None,
         vision: bool = False, last_call: bool = False) -> str:
    """Return the model's reply text. With `schema`, the reply is JSON matching it.
    `last_call` lets Ollama unload the model right after, freeing VRAM for whisper."""
    return _down_the_list(vision, lambda m, more: ask(m, system, prompt, images=images, schema=schema,
                                                      last_call=last_call, patient=not more))


def structured(system: str, prompt: str, schema: type[BaseModel], *, vision: bool = False, images: list[Path] = (),
               last_call: bool = False) -> BaseModel:
    def attempt(m: Model, more: bool) -> BaseModel:
        reply = ask(m, system, prompt, images=images, schema=schema, last_call=last_call, patient=not more)
        try:
            return schema.model_validate_json(_strip_fences(reply))
        except ValidationError as e:  # one retry with the error shown to the model, then the next model
            reply = ask(m, system, f"{prompt}\n\nYour previous answer was invalid ({e.errors()[:3]}). "
                        "Reply with valid JSON only.", images=images, schema=schema, last_call=last_call,
                        patient=not more)
            return schema.model_validate_json(_strip_fences(reply))

    return _down_the_list(vision, attempt)


def _down_the_list(vision: bool, attempt):
    models = chain(vision)
    if not models:
        raise ModelError("No models set: see PUBLIC_MODELS / PRIVATE_MODELS in .env")
    errors = []
    for i, m in enumerate(models):
        more = i + 1 < len(models)
        try:
            return attempt(m, more)
        except Exception as e:  # noqa: BLE001: any failure moves on to the next model
            errors.append(f"{m.label}: {_short(e)}")
            log.warning("%s failed (%s)%s", m.label, _short(e), f"; trying {models[i + 1].label}" if more else "")
    raise ModelError("Every model failed. " + " | ".join(errors))


def ask(m: Model, system: str, prompt: str, *, images: list[Path] = (), schema: type[BaseModel] | None = None,
        last_call: bool = False, patient: bool = True) -> str:
    """One call to one model. `patient`: keep retrying rate limits for a while (no other model to fall back to)."""
    if m.kind == "ollama":
        return _ollama(m, system, prompt, images, schema, last_call)
    if m.kind == "anthropic":
        return _anthropic(m, system, prompt, images, schema)
    return _openai_compat(m, system, prompt, images, schema, patient)


def _short(e: Exception) -> str:
    return " ".join(str(e).split())[:200] or type(e).__name__


def _strip_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1].rsplit("```", 1)[0]
    return s


def _mime(p: Path) -> str:
    return mimetypes.guess_type(str(p))[0] or "image/jpeg"


def _b64(p: Path) -> str:
    return base64.b64encode(Path(p).read_bytes()).decode()


_thinks: dict[str, bool] = {}


def _ollama(m: Model, system, prompt, images, schema, last_call) -> str:
    client = ollama.Client(host=m.base_url)
    if m.label not in _thinks:
        try:
            _thinks[m.label] = "thinking" in (client.show(m.name).capabilities or [])
        except Exception:
            _thinks[m.label] = False
    resp = client.chat(
        model=m.name,
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": prompt, "images": [str(p) for p in images]}],
        format=schema.model_json_schema() if schema else None,
        options={"temperature": 0.2, "num_ctx": 8192},
        keep_alive=0 if last_call else "5m",
        # thinking models (gemma4, qwen3) think first by default: ~10x slower per call, and the prompts are written
        # for a model that answers straight away
        **({"think": False} if _thinks[m.label] else {}),
    )
    return resp.message.content


def _openai_compat(m: Model, system, prompt, images, schema, patient) -> str:
    content: list[dict] = [{"type": "text", "text": prompt}]
    for p in images:
        content.append({"type": "image_url", "image_url": {"url": f"data:{_mime(p)};base64,{_b64(p)}"}})
    if schema:
        system += "\n\nRespond with a single JSON object matching this JSON schema:\n" + json.dumps(schema.model_json_schema())
    body = {
        "model": m.name,
        "temperature": 0.2,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
    }
    if schema:
        body["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {m.api_key}"} if m.api_key else {}
    tries = 6 if patient else 2
    for attempt in range(tries):
        r = httpx.post(f"{m.base_url}/chat/completions", json=body, timeout=180, headers=headers)
        if r.status_code not in (429, 500, 502, 503) or attempt == tries - 1:
            break
        # free tiers allow ~10 requests a minute: wait as told, or back off
        wait = float(r.headers.get("retry-after", 0) or 0) or min(60, 8 * 2 ** attempt)
        log.info("%s says %s; retrying in %.0fs", m.label, r.status_code, wait)
        time.sleep(wait)
    if r.status_code >= 400:
        raise ModelError(f"API error {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _anthropic(m: Model, system, prompt, images, schema) -> str:
    import anthropic  # only needed when a Claude model is in a list

    # No key in .env: the SDK finds ANTHROPIC_API_KEY or an `ant auth login` sign-in by itself.
    client = anthropic.Anthropic(api_key=m.api_key or None, base_url=m.base_url or None)
    content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": _mime(p), "data": _b64(p)}}
                           for p in images]
    content.append({"type": "text", "text": prompt})
    kw = dict(model=m.name, max_tokens=16000, system=system, messages=[{"role": "user", "content": content}],
              # on a policy decline, the API re-runs the request on the model's default fallback model
              betas=[_FALLBACK_BETA], fallbacks="default")
    if schema:
        resp = client.beta.messages.parse(output_format=schema, **kw)
    else:
        resp = client.beta.messages.create(**kw)
    if resp.stop_reason == "refusal":
        raise ModelError("Claude declined this request")
    if schema:
        if resp.parsed_output is None:
            raise ModelError(f"no JSON in the reply (stop reason: {resp.stop_reason})")
        return resp.parsed_output.model_dump_json()
    return "".join(b.text for b in resp.content if b.type == "text")
