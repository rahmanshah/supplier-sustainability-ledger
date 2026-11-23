"""Adapted from Lingonberry (junction26-lingonberry-equal-care, MIT, Copyright (c) 2026 Shah Rahman),
src/gemini.py. Changes: OpenAI SDK instead of google-genai; raw calls go to data/model_calls/
(gitignored: they can contain invoice text).

Thin wrapper around the OpenAI SDK: one structured call, raw response saved to disk.

Every call's full request (system, prompt, model, settings) and raw response are written to
data/model_calls/<tag>_<UTC time>.json. The API key is read from .env and never written or logged.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import openai
from dotenv import load_dotenv
from pydantic import BaseModel

RAW_DIR = Path("data/model_calls")
load_dotenv()


def model_name(env_var: str) -> str:
    name = os.environ.get(env_var)
    if not name:
        raise SystemExit(f"{env_var} missing from .env")
    return name


def extract_model() -> str:
    return model_name("MODEL_EXTRACT")


def reason_model() -> str:
    return model_name("MODEL_REASON")


_CLIENT: openai.OpenAI | None = None
_CLIENT_LOCK = threading.Lock()


def client() -> openai.OpenAI:
    """One client per process, created under a lock so parallel threads share it. The SDK's own
    retries are off (max_retries=0): structured_call is the single place that retries."""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None:
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise SystemExit("OPENAI_API_KEY missing from .env")
            _CLIENT = openai.OpenAI(api_key=key, max_retries=0)
        return _CLIENT


TRANSIENT = {408, 409, 429, 500, 502, 503, 504}


def is_transient(e: Exception) -> bool:
    """Rate limit / overload / timeout (API status code) or a dropped connection (the SDK wraps HTTP
    transport errors in APIConnectionError). A 429 for an exhausted quota is not transient: waiting
    does not fix billing. Auth (401/403) and validation (400/422) errors are never retried."""
    if isinstance(e, openai.APIConnectionError):
        return True
    if isinstance(e, openai.APIStatusError):
        if e.code == "insufficient_quota":
            return False
        return e.status_code in TRANSIENT
    return False


def structured_call(model: str, system: str, prompt: str, schema: type[BaseModel], tag: str,
                    reasoning_effort: str | None = None, temperature: float | None = None,
                    seed: int | None = None, retries: int = 4) -> tuple[BaseModel | None, str, Path]:
    """Call `model` with JSON output matching `schema`. Returns (parsed, raw text, raw file path).
    parsed is None when the output is truncated, refused, filtered or does not validate; the raw
    response is saved either way. Transient API errors are retried with exponential backoff.
    temperature, seed and reasoning_effort are sent only when set (some models reject them)."""
    optional = {"reasoning_effort": reasoning_effort, "temperature": temperature, "seed": seed}
    optional = {k: v for k, v in optional.items() if v is not None}
    settings = {**optional, "response_format": schema.__name__}
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    started = datetime.now(timezone.utc)
    for attempt in range(retries + 1):
        try:
            # with_raw_response: keep the HTTP body to save it before parsing, so a response that
            # fails to parse is still on disk.
            raw = client().chat.completions.with_raw_response.parse(
                model=model, messages=messages, response_format=schema, **optional)
            break
        except Exception as e:  # noqa: BLE001 - re-raised below unless transient
            if not is_transient(e) or attempt == retries:
                raise
            time.sleep(15 * 2 ** attempt)
    body = raw.text
    try:
        response = json.loads(body)
    except ValueError:
        response = body
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{tag}_{started.strftime('%Y%m%dT%H%M%S%fZ')}.json"
    record = {
        "tag": tag, "model": model, "requested_at": started.isoformat(),
        "model_version": response.get("model") if isinstance(response, dict) else None,
        "config": settings, "system_instruction": system, "prompt": prompt, "response": response,
    }
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        text = response["choices"][0]["message"].get("content") or ""
    except (TypeError, KeyError, IndexError):
        text = ""
    try:
        parsed = raw.parse().choices[0].message.parsed
    except (openai.LengthFinishReasonError, openai.ContentFilterFinishReasonError, ValueError):
        parsed = None  # truncated, filtered, or invalid JSON / failed validation (pydantic: ValueError)
    return (parsed if isinstance(parsed, schema) else None), text, path
