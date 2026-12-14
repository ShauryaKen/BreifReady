"""Structured AI provider selection, caching, retries, and safe errors."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict

import streamlit as st
from google import genai
from google.genai import types
from pydantic import BaseModel

from briefready_core import LLMError
from briefready.ai.providers import (
    GeminiProvider,
    OpenAIProvider,
    ProviderFailure,
    ProviderResult,
    StructuredProvider,
)

DEFAULT_MODEL_FALLBACKS = (
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
)
MODEL_FALLBACKS = DEFAULT_MODEL_FALLBACKS
LLM_TOTAL_BUDGET_S = 60
LLM_REQUEST_TIMEOUT_MS = 25_000
MAX_CONCURRENT_LLM_CALLS = 3
FAILURE_DEDUP_SECONDS = 5
FAILURE_CACHE_LIMIT = 128


def get_setting(name: str, default: str = "") -> str:
    """Read Streamlit secrets first, then environment variables."""
    try:
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    return os.environ.get(name, default).strip()


def get_api_key() -> str:
    """Return the Gemini key without logging or otherwise exposing it."""
    return get_setting("GEMINI_API_KEY")


def get_openai_api_key() -> str:
    """Return the optional OpenAI key without logging or otherwise exposing it."""
    return get_setting("OPENAI_API_KEY")


def get_model_list() -> tuple[str, ...]:
    raw = get_setting("GEMINI_MODELS")
    models = tuple(m.strip() for m in raw.split(",") if m.strip()) if raw else ()
    return models or DEFAULT_MODEL_FALLBACKS


def _fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]


@st.cache_resource
def _get_gemini_client(key_fingerprint: str, _api_key: str):
    return genai.Client(
        api_key=_api_key,
        http_options=types.HttpOptions(
            timeout=LLM_REQUEST_TIMEOUT_MS,
            # The provider coordinator owns bounded retries and Retry-After handling.
            # Disable the SDK's hidden retries to avoid duplicate sends/billing.
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


@st.cache_resource
def _get_openai_client(key_fingerprint: str, _api_key: str):
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise LLMError(
            "OpenAI fallback is configured but its optional SDK is not installed. Install requirements.txt."
        ) from None
    # Disable built-in retries so Retry-After, retry bounds, and fallback decisions
    # remain centralized in this module.
    return OpenAI(api_key=_api_key, timeout=LLM_REQUEST_TIMEOUT_MS / 1000, max_retries=0)


@st.cache_resource
def _llm_gate():
    return threading.BoundedSemaphore(MAX_CONCURRENT_LLM_CALLS)


def _configured_provider_chain() -> tuple[list[StructuredProvider], str]:
    primary_name = get_setting("AI_PRIMARY_PROVIDER", "gemini").lower() or "gemini"
    fallback_name = get_setting("AI_FALLBACK_PROVIDER", "openai").lower() or "openai"
    if primary_name not in {"gemini", "openai"}:
        raise LLMError("AI_PRIMARY_PROVIDER must be 'gemini' or 'openai'.")
    if fallback_name not in {"openai", "gemini", "none", ""}:
        raise LLMError("AI_FALLBACK_PROVIDER must be 'openai', 'gemini', or 'none'.")

    keys = {"gemini": get_api_key(), "openai": get_openai_api_key()}
    if not keys[primary_name]:
        key_name = "GEMINI_API_KEY" if primary_name == "gemini" else "OPENAI_API_KEY"
        raise LLMError(f"Missing {key_name}. Add it to Streamlit Secrets or the environment.")

    names = [primary_name]
    if fallback_name not in {"none", "", primary_name} and keys[fallback_name]:
        names.append(fallback_name)

    models = get_model_list()
    temperature = get_setting("GEMINI_TEMPERATURE", "0.2")
    openai_model = get_setting("OPENAI_MODEL", "gpt-4o-mini")
    chain: list[StructuredProvider] = []
    identity = []
    for name in names:
        key = keys[name]
        fp = _fingerprint(key)
        if name == "gemini":
            identity.append((name, fp, models, temperature))
            chain.append(
                GeminiProvider(
                    _get_gemini_client(fp, key), models, temperature,
                    f"gemini:{fp}:{','.join(models)}:{temperature}",
                )
            )
        else:
            identity.append((name, fp, openai_model, temperature))
            chain.append(
                OpenAIProvider(
                    _get_openai_client(fp, key), openai_model, temperature,
                    f"openai:{fp}:{openai_model}:{temperature}",
                )
            )
    signature = hashlib.sha256(
        json.dumps(identity, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return chain, signature


def _provider_label(name: str) -> str:
    return "Gemini" if name == "gemini" else "OpenAI"


def _execute_provider_chain(
    prompt: str,
    schema: type[BaseModel],
    providers: list[StructuredProvider],
    request_id: str,
) -> ProviderResult:
    deadline = time.monotonic() + LLM_TOTAL_BUDGET_S
    full_prompt = (
        f"{prompt}\n\nRespond ONLY with a valid JSON object matching this JSON Schema:\n"
        f"{json.dumps(schema.model_json_schema())}"
    )
    failures: list[ProviderFailure] = []
    gate = _llm_gate()
    if not gate.acquire(timeout=25):
        raise LLMError("The app is busy with other requests. Please try again shortly.")
    try:
        for index, provider in enumerate(providers):
            try:
                return provider.generate(full_prompt, schema, request_id, deadline)
            except ProviderFailure as failure:
                failures.append(failure)
                has_fallback = index + 1 < len(providers)
                if not has_fallback or not failure.fallback_eligible:
                    retry = failure.retry_after
                    if len(failures) > 1:
                        details = "; ".join(
                            f"{_provider_label(item.provider)}: {item.user_message}"
                            for item in failures
                        )
                        raise LLMError(
                            f"AI providers could not complete the request ({details}). Please try again later.",
                            retry_after_s=retry,
                        ) from None
                    raise LLMError(
                        f"{_provider_label(failure.provider)} failed: {failure.user_message}",
                        retry_after_s=retry,
                    ) from None
        if failures:
            details = "; ".join(
                f"{_provider_label(failure.provider)}: {failure.user_message}"
                for failure in failures
            )
            retry_values = [f.retry_after for f in failures if f.retry_after is not None]
            raise LLMError(
                f"AI providers could not complete the request ({details}). Please try again later.",
                retry_after_s=max(retry_values) if retry_values else None,
            ) from None
        raise LLMError("No AI provider is configured.")
    finally:
        gate.release()


@st.cache_data(ttl=3600, max_entries=64, show_spinner=False)
def _run_structured_cached(
    prompt: str,
    schema_name: str,
    config_signature: str,
    request_id: str,
    _schema: type[BaseModel],
    _providers: list[StructuredProvider],
) -> tuple[str, str, str]:
    """Cache only schema-validated successes; provider failures never become data."""
    result = _execute_provider_chain(prompt, _schema, _providers, request_id)
    return result.value.model_dump_json(), result.provider, result.model


_request_locks_guard = threading.Lock()
_request_locks: dict[str, tuple[threading.Lock, int]] = {}
_failure_guard = threading.Lock()
_recent_failures: OrderedDict[str, tuple[float, str]] = OrderedDict()


class _RequestLock:
    """Per-request single-flight lock; unrelated analyses may still run concurrently."""

    def __init__(self, key: str):
        self.key = key
        self.lock = None

    def __enter__(self):
        with _request_locks_guard:
            lock, users = _request_locks.get(self.key, (threading.Lock(), 0))
            _request_locks[self.key] = (lock, users + 1)
            self.lock = lock
        self.lock.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.lock.release()
        with _request_locks_guard:
            lock, users = _request_locks[self.key]
            if users <= 1:
                _request_locks.pop(self.key, None)
            else:
                _request_locks[self.key] = (lock, users - 1)


def _recent_failure(key: str) -> str | None:
    now = time.monotonic()
    with _failure_guard:
        item = _recent_failures.get(key)
        if item is None:
            return None
        expires, message = item
        if expires <= now:
            _recent_failures.pop(key, None)
            return None
        _recent_failures.move_to_end(key)
        return message


def _remember_failure(key: str, message: str, retry_after: float | None) -> None:
    cooldown = max(FAILURE_DEDUP_SECONDS, min(retry_after or 0, 30))
    with _failure_guard:
        _recent_failures[key] = (time.monotonic() + cooldown, message)
        _recent_failures.move_to_end(key)
        while len(_recent_failures) > FAILURE_CACHE_LIMIT:
            _recent_failures.popitem(last=False)


def call_structured(
    prompt: str,
    schema_cls: type[BaseModel],
    providers: list[StructuredProvider] | None = None,
    config_signature: str | None = None,
):
    """Return the exact Pydantic schema, using Gemini first by default."""
    if providers is None:
        providers, config_signature = _configured_provider_chain()
    if not providers:
        raise LLMError("No AI provider is configured.")
    config_signature = config_signature or "|".join(p.cache_identity for p in providers)
    request_id = hashlib.sha256(
        f"{config_signature}\0{schema_cls.__name__}\0{prompt}".encode("utf-8")
    ).hexdigest()
    dedupe_key = hashlib.sha256(
        f"{config_signature}\0{schema_cls.__name__}\0{prompt}".encode("utf-8")
    ).hexdigest()

    with _RequestLock(dedupe_key):
        recent_error = _recent_failure(dedupe_key)
        if recent_error:
            raise LLMError(recent_error) from None
        try:
            json_text, provider_name, model_name = _run_structured_cached(
                prompt,
                schema_cls.__name__,
                config_signature,
                request_id,
                schema_cls,
                providers,
            )
        except LLMError as exc:
            _remember_failure(dedupe_key, exc.user_message, exc.retry_after_s)
            raise
        value = schema_cls.model_validate_json(json_text)
    st.session_state.last_model_used = f"{provider_name}:{model_name}"
    return value


# Compatibility for older callers; new code uses the provider-neutral name.
call_gemini_structured = call_structured


def friendly_error(prefix: str, exc: Exception) -> str:
    if isinstance(exc, LLMError):
        return exc.user_message
    if isinstance(exc, ValueError):
        return f"{prefix}: {exc}"
    return f"{prefix}: something unexpected went wrong ({type(exc).__name__}). See the technical details below."
