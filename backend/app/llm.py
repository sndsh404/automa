"""One interface over the writing models. Pick with AUTOMA_LLM in .env:

  ollama  (default) free, runs on this laptop        OLLAMA_MODEL, OLLAMA_URL
  openai            any OpenAI-compatible API:        LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
                    Gemini free tier, OpenAI, Grok (xAI), Kimi (Moonshot), OpenRouter - see .env.example
  none              no writing model: master resume is used as-is, essays are yours

Used for resume tailoring and short-answer drafts, and to label unclear form questions (questions.py: is this a
fact or an essay?). It never supplies a factual answer on a form, and matching never calls it.
"""
import json
import os
import re

import httpx

from . import config  # noqa: F401  (loads .env before the getenv calls below)

PROVIDER = os.getenv("AUTOMA_LLM", "ollama").lower()
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
BASE_URL = os.getenv("LLM_BASE_URL", "").rstrip("/")
API_KEY = os.getenv("LLM_API_KEY", "")
OPENAI_MODEL = os.getenv("LLM_MODEL", "")


class Unavailable(RuntimeError):
    pass


def name() -> str:
    return {"ollama": f"ollama:{OLLAMA_MODEL}", "openai": f"openai:{OPENAI_MODEL}"}.get(PROVIDER, "none")


def enabled() -> bool:
    return PROVIDER in ("ollama", "openai")


def _strip(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # reasoning models sometimes inline this
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())


def complete(system: str, context: str, prompt: str, schema: dict | None = None, max_tokens: int = 4000):
    """Returns parsed JSON when `schema` is given, else text. `context` is the large reused part (resume)."""
    if PROVIDER == "ollama":
        return _ollama(system, context, prompt, schema)
    if PROVIDER == "openai":
        return _openai(system, context, prompt, schema, max_tokens)
    raise Unavailable("no writing model configured (AUTOMA_LLM=none)")


def _ollama(system, context, prompt, schema):
    body = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": f"{context}\n\n{prompt}"}],
        "think": False,  # qwen3's reasoning pass takes ~15x longer and doesn't improve rewrites
        # num_predict caps runaway generations; a stuck call then fails fast and the master resume is used
        "options": {"temperature": 0.3, "num_ctx": 12288, "num_predict": 3500},
    }
    if schema:
        body["format"] = schema  # Ollama constrains the output to this JSON schema
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/chat", json=body, timeout=300)
    except httpx.ConnectError as e:
        raise Unavailable("Ollama is not running (start the Ollama app)") from e
    r.raise_for_status()
    text = _strip(r.json()["message"]["content"])
    return json.loads(text) if schema else text


def _openai(system, context, prompt, schema, max_tokens):
    if not (BASE_URL and API_KEY and OPENAI_MODEL):
        raise Unavailable("set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL")
    user = f"{context}\n\n{prompt}"
    if schema:
        user += f"\n\nReply with only a JSON object matching this schema:\n{json.dumps(schema)}"
    body = {"model": OPENAI_MODEL, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if schema:
        body["response_format"] = {"type": "json_object"}
    r = httpx.post(f"{BASE_URL}/chat/completions", json=body, timeout=300,
                   headers={"Authorization": f"Bearer {API_KEY}"})
    r.raise_for_status()
    text = _strip(r.json()["choices"][0]["message"]["content"])
    return json.loads(text) if schema else text
