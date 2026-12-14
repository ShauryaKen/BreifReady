"""Provider adapters for schema-validated AI responses."""

from __future__ import annotations

import email.utils
import json
import time
from dataclasses import dataclass
from datetime import timezone
from typing import Protocol

from pydantic import BaseModel, ValidationError
from google.genai import types


@dataclass(frozen=True)
class ProviderResult:
    value: BaseModel
    provider: str
    model: str


class ProviderFailure(Exception):
    """A provider error with a safe message and a machine-readable category."""

    def __init__(
        self,
        provider: str,
        category: str,
        message: str,
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.provider = provider
        self.category = category
        self.user_message = message
        self.retry_after = retry_after

    @property
    def fallback_eligible(self) -> bool:
        return self.category in {"transient", "ambiguous", "rate_limit"}


class StructuredProvider(Protocol):
    name: str
    cache_identity: str

    def generate(
        self,
        prompt: str,
        schema: type[BaseModel],
        request_id: str,
        deadline: float,
    ) -> ProviderResult: ...


def _response_headers(exc: Exception):
    response = getattr(exc, "response", None)
    return getattr(response, "headers", None) or {}


def retry_after_seconds(exc: Exception) -> float | None:
    """Read Retry-After without exposing provider response bodies."""
    headers = _response_headers(exc)
    for key in ("retry-after-ms", "Retry-After-Ms", "retry-after", "Retry-After"):
        value = headers.get(key) if hasattr(headers, "get") else None
        if value is None:
            continue
        try:
            seconds = float(value)
            if key.lower().endswith("-ms"):
                seconds /= 1000
            return max(0.0, min(seconds, 3600.0))
        except (TypeError, ValueError, OverflowError):
            if key.lower() == "retry-after":
                try:
                    parsed = email.utils.parsedate_to_datetime(str(value))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    return max(0.0, min(parsed.timestamp() - time.time(), 3600.0))
                except (TypeError, ValueError, OverflowError):
                    pass

    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            details = err.get("details", [])
            if isinstance(details, list):
                for detail in details:
                    if isinstance(detail, dict):
                        delay = detail.get("retryDelay") or detail.get("retry_after")
                        if isinstance(delay, (int, float)):
                            return max(0.0, min(float(delay), 3600.0))
                        if isinstance(delay, str) and delay.endswith("s"):
                            try:
                                return max(0.0, min(float(delay[:-1]), 3600.0))
                            except ValueError:
                                pass
    return None


def _status_code(exc: Exception) -> int | None:
    value = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if value is None:
        response = getattr(exc, "response", None)
        value = getattr(response, "status_code", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _provider_error_code(exc: Exception) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error", body)
        if isinstance(error, dict):
            return str(error.get("code") or error.get("type") or "").lower()
    return str(getattr(exc, "code", "") or "").lower()


def classify_provider_exception(provider: str, exc: Exception) -> ProviderFailure:
    """Map SDK exceptions to safe categories; never surface raw exception text."""
    if isinstance(exc, ProviderFailure):
        return exc
    name = provider.lower()
    label = "Gemini" if name == "gemini" else "OpenAI"
    code = _status_code(exc)
    error_code = _provider_error_code(exc)
    retry_after = retry_after_seconds(exc)
    exc_name = type(exc).__name__.lower()

    if isinstance(exc, (ValidationError, json.JSONDecodeError)):
        return ProviderFailure(name, "invalid_response", f"{label} returned data that did not match the required schema.")

    billing_codes = {
        "billing_hard_limit_reached",
        "insufficient_quota",
        "billing_not_active",
        "quota_exhausted",
    }
    if error_code in billing_codes:
        return ProviderFailure(name, "billing", f"{label} API billing or quota is unavailable.")

    if code in (401, 403) or error_code in {"invalid_api_key", "authentication_error", "permission_denied"}:
        return ProviderFailure(name, "authentication", f"The {label} API key was rejected or its permissions are insufficient.")

    if code == 404 or error_code == "model_not_found":
        return ProviderFailure(name, "model_unavailable", f"The configured {label} model is unavailable.")

    if code in (400, 422) or error_code == "invalid_request_error":
        return ProviderFailure(name, "invalid_request", f"{label} rejected the request or configured model.")

    if code == 429:
        # Google uses 429/RESOURCE_EXHAUSTED for both short rate limits and exhausted
        # project quotas. Only treat it as recoverable when Google supplies a retry
        # window or clearly identifies a per-minute/per-second limit. A generic
        # exhausted-quota response must not trigger a second billable provider call.
        msg = str(exc).lower()
        if name == "gemini":
            if any(term in msg for term in (
                "per day", "per-day", "daily quota", "billing", "limit: 0",
                "insufficient_quota", "quota exceeded", "quota has been exceeded",
            )):
                return ProviderFailure(name, "quota", f"{label} quota is exhausted for this project.")
            if retry_after is None and not any(term in msg for term in (
                "per minute", "per-minute", "per second", "per-second", "requests per minute",
            )):
                return ProviderFailure(name, "quota", f"{label} quota is unavailable; no safe retry window was provided.")
        if name == "openai" and ("quota" in msg or "billing" in msg):
            return ProviderFailure(name, "billing", f"{label} API billing or quota is unavailable.")
        if name == "openai" and error_code and error_code not in {"rate_limit_exceeded", "requests", "tokens"}:
            return ProviderFailure(name, "quota", f"{label} quota is unavailable.")
        return ProviderFailure(name, "rate_limit", f"{label} is rate-limited; retry after the indicated delay.", retry_after)

    if code in {408, 409} or (code is not None and 500 <= code <= 599):
        return ProviderFailure(name, "transient", f"{label} is temporarily unavailable.", retry_after)

    if "timeout" in exc_name or "connection" in exc_name or "timeout" in str(exc).lower() or "connection" in str(exc).lower():
        # The server may have completed and billed an operation before the client lost
        # its response. Fail over without resending to this provider.
        return ProviderFailure(name, "ambiguous", f"The connection to {label} failed or timed out; the request was not repeated.", retry_after)

    return ProviderFailure(name, "permanent", f"{label} could not complete the request.")


def _retry_call(provider: str, operation, deadline: float, attempts: int = 2):
    """Retry only classified transient/rate-limit failures within the shared budget."""
    last_error = None
    for attempt in range(attempts):
        try:
            return operation()
        except ProviderFailure as exc:
            last_error = exc
            if not exc.fallback_eligible or exc.category == "ambiguous" or attempt + 1 >= attempts:
                raise
            remaining = deadline - time.monotonic()
            delay = exc.retry_after
            if delay is None:
                delay = min(0.5 * (2**attempt), 2.0)
            if delay >= remaining:
                raise
            time.sleep(delay)
        except Exception as exc:  # adapter boundary: normalize unexpected SDK errors
            last_error = classify_provider_exception(provider, exc)
            if not last_error.fallback_eligible or last_error.category == "ambiguous" or attempt + 1 >= attempts:
                raise last_error from None
            remaining = deadline - time.monotonic()
            delay = last_error.retry_after
            if delay is None:
                delay = min(0.5 * (2**attempt), 2.0)
            if delay >= remaining:
                raise last_error from None
            time.sleep(delay)
    if last_error:
        raise last_error
    raise ProviderFailure(provider, "permanent", "The provider did not return a response.")


class GeminiProvider:
    name = "gemini"

    def __init__(self, client, models: tuple[str, ...], temperature: str, cache_identity: str):
        self.client = client
        self.models = models
        self.temperature = temperature
        self.cache_identity = cache_identity

    def generate(self, prompt, schema, request_id, deadline):
        try:
            available = {
                (getattr(model, "name", "") or "").split("/")[-1]
                for model in self.client.models.list()
            }
        except Exception:
            # Model discovery is advisory. The configured candidates are still tried.
            available = set()
        ordered = [model for model in self.models if not available or model in available]
        if not ordered:
            raise ProviderFailure("gemini", "invalid_request", "None of the configured Gemini models are available for this key.")

        last_error = None
        for model_name in ordered:
            def invoke():
                if time.monotonic() >= deadline:
                    raise ProviderFailure("gemini", "transient", "The shared AI request time budget expired.")
                config = {"response_mime_type": "application/json"}
                if self.temperature:
                    config["temperature"] = float(self.temperature)
                response = self.client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config),
                )
                raw = (getattr(response, "text", None) or "").strip()
                try:
                    value = schema.model_validate_json(raw)
                except (ValidationError, json.JSONDecodeError) as exc:
                    raise ProviderFailure("gemini", "invalid_response", "Gemini returned data that did not match the required schema.") from None
                return ProviderResult(value=value, provider="gemini", model=model_name)

            try:
                return _retry_call("gemini", invoke, deadline)
            except ProviderFailure as exc:
                last_error = exc
                if exc.category == "model_unavailable":
                    continue
                if exc.category == "rate_limit" and model_name != ordered[-1]:
                    continue
                raise
            except Exception as exc:
                failure = classify_provider_exception("gemini", exc)
                last_error = failure
                if failure.category == "model_unavailable" and model_name != ordered[-1]:
                    continue
                if failure.category == "rate_limit" and model_name != ordered[-1]:
                    continue
                raise failure from None
        if last_error:
            raise last_error
        raise ProviderFailure("gemini", "invalid_request", "No configured Gemini model completed the request.")


class OpenAIProvider:
    name = "openai"

    def __init__(self, client, model: str, temperature: str, cache_identity: str):
        self.client = client
        self.model = model
        self.temperature = temperature
        self.cache_identity = cache_identity

    def generate(self, prompt, schema, request_id, deadline):
        def invoke():
            if time.monotonic() >= deadline:
                raise ProviderFailure("openai", "transient", "The shared AI request time budget expired.")
            kwargs = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": "Return a response matching the supplied Pydantic schema. Do not add extra fields."},
                    {"role": "user", "content": prompt},
                ],
                "response_format": schema,
                "extra_headers": {"Idempotency-Key": f"briefready-{request_id}"},
                "timeout": min(25.0, max(1.0, deadline - time.monotonic())),
            }
            if self.temperature:
                kwargs["temperature"] = float(self.temperature)
            try:
                completion = self.client.chat.completions.parse(**kwargs)
            except Exception as exc:
                raise classify_provider_exception("openai", exc) from None
            choices = getattr(completion, "choices", None) or []
            message = getattr(choices[0], "message", None) if choices else None
            value = getattr(message, "parsed", None) if message else None
            if value is None or not isinstance(value, schema):
                raise ProviderFailure("openai", "invalid_response", "OpenAI returned data that did not match the required schema.")
            return ProviderResult(value=value, provider="openai", model=getattr(completion, "model", None) or self.model)

        return _retry_call("openai", invoke, deadline)
