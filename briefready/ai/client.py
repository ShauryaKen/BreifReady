"""Gemini client setup and structured response handling."""
import hashlib
import json
import os
import threading
import time

import streamlit as st
from google import genai
from google.genai import types
from pydantic import BaseModel

from briefready_core import LLMError, classify_llm_error

def get_setting(name: str, default: str = "") -> str:
    """Read a setting from Streamlit Secrets first, then environment variables."""
    try:
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    return os.environ.get(name, default).strip()


def get_api_key() -> str:
    return get_setting("GEMINI_API_KEY")


# Verify these names against the models your API key can use. At runtime the app intersects
# this list with client.models.list() and skips unavailable names; override without code
# changes via the GEMINI_MODELS secret / env var (comma-separated, in priority order).
DEFAULT_MODEL_FALLBACKS = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
)
MODEL_FALLBACKS = DEFAULT_MODEL_FALLBACKS

LLM_TOTAL_BUDGET_S = 60  # hard cap for one user action across all retries / fallbacks
LLM_REQUEST_TIMEOUT_MS = 25_000  # per HTTP request
MAX_CONCURRENT_LLM_CALLS = 3  # protects a shared key when several people click at once


def get_model_list() -> tuple:
    raw = get_setting("GEMINI_MODELS")
    models = tuple(m.strip() for m in raw.split(",") if m.strip()) if raw else ()
    return models or DEFAULT_MODEL_FALLBACKS


def _extract_json_object(text: str) -> str:
    start = text.find("{")
    if start == -1:
        raise ValueError("Response did not contain a JSON object.")

    try:
        _, end = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise ValueError("Response did not contain a valid JSON object.") from exc

    return text[start : start + end]


@st.cache_resource
def _get_client(api_key: str):
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=LLM_REQUEST_TIMEOUT_MS),
    )


@st.cache_resource
def _llm_gate():
    return threading.BoundedSemaphore(MAX_CONCURRENT_LLM_CALLS)


@st.cache_data(ttl=3600, show_spinner=False)
def _available_model_names(key_fp: str, _client) -> tuple:
    names = []
    for m in _client.models.list():
        names.append((getattr(m, "name", "") or "").split("/")[-1])
    return tuple(names)


@st.cache_data(ttl=3600, max_entries=64, show_spinner=False)
def _run_structured(
    prompt: str,
    schema_name: str,
    key_fp: str,
    models: tuple,
    temperature: str,
    _api_key: str,
    _schema_cls,
):
    """
    One cached LLM call. Identical prompts return identical results instantly, so a repeated
    action costs nothing and stays consistent. Failures are never cached.
    Returns (validated_json_text, model_used).
    """
    client = _get_client(_api_key)
    full_prompt = (
        f"{prompt}\n\n"
        "Respond ONLY with a valid JSON object matching this JSON Schema:\n"
        f"{json.dumps(_schema_cls.model_json_schema())}"
    )

    gate = _llm_gate()
    if not gate.acquire(timeout=25):
        raise LLMError(
            "The app is busy with other requests. Please try again in a few seconds."
        )
    try:
        deadline = time.monotonic() + LLM_TOTAL_BUDGET_S

        try:
            available = _available_model_names(key_fp, client)
        except Exception:
            available = ()
        ordered = [m for m in models if m in available] if available else list(models)
        if available and not ordered:
            sample = ", ".join(n for n in available if n.startswith("gemini"))[:240]
            raise LLMError(
                "None of the configured Gemini models are available for this API key. "
                f"Set GEMINI_MODELS to one of: {sample or 'see Google AI Studio'}"
            )

        last_exc = None
        last_friendly = "The AI request failed. Please try again."
        for model_name in ordered:
            for attempt in range(2):
                if time.monotonic() > deadline:
                    raise LLMError(
                        "The AI service is taking too long. Please try again."
                    ) from last_exc
                try:
                    cfg = dict(response_mime_type="application/json")
                    if temperature:
                        cfg["temperature"] = float(temperature)
                    response = client.models.generate_content(
                        model=model_name,
                        contents=full_prompt,
                        config=types.GenerateContentConfig(**cfg),
                    )
                    raw_text = (getattr(response, "text", None) or "").strip()
                    validated = _schema_cls.model_validate_json(
                        _extract_json_object(raw_text)
                    )
                    return validated.model_dump_json(), model_name
                except LLMError:
                    raise
                except Exception as exc:  # noqa: BLE001 - classified below
                    last_exc = exc
                    action, friendly = classify_llm_error(exc)
                    last_friendly = friendly
                    if action == "fatal":
                        raise LLMError(friendly) from exc
                    if action == "next_model":
                        break
                    time.sleep(
                        min(0.8 * (attempt + 1), max(0.0, deadline - time.monotonic()))
                    )
        raise LLMError(last_friendly) from last_exc
    finally:
        gate.release()


def call_gemini_structured(prompt: str, schema_cls: type[BaseModel]):
    api_key = get_api_key()
    if not api_key:
        raise LLMError(
            "Missing GEMINI_API_KEY. Add it to Streamlit Secrets or environment variables."
        )
    key_fp = hashlib.sha256(api_key.encode()).hexdigest()[:10]
    json_text, model_used = _run_structured(
        prompt,
        schema_cls.__name__,
        key_fp,
        get_model_list(),
        get_setting("GEMINI_TEMPERATURE", "0.2"),
        api_key,
        schema_cls,
    )
    st.session_state.last_model_used = model_used
    return schema_cls.model_validate_json(json_text)


def friendly_error(prefix: str, exc: Exception) -> str:
    if isinstance(exc, LLMError):
        return exc.user_message
    if isinstance(exc, ValueError):
        return f"{prefix}: {exc}"
    return f"{prefix}: something unexpected went wrong ({type(exc).__name__}). See the technical details below."
