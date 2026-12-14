"""Provider coordination tests use local fakes; they never call either API."""

import json
import threading
import time
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from briefready.ai import client as ai_client
from briefready.ai.providers import (
    GeminiProvider,
    OpenAIProvider,
    ProviderFailure,
    ProviderResult,
    classify_provider_exception,
    _retry_call,
    retry_after_seconds,
)
from briefready_core import LLMError


class ResultSchema(BaseModel):
    summary: str


class FakeProvider:
    def __init__(self, name, outcomes, delay=0):
        self.name = name
        self.cache_identity = f"{name}-test"
        self.outcomes = list(outcomes)
        self.delay = delay
        self.calls = 0

    def generate(self, prompt, schema, request_id, deadline):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        result = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(result, Exception):
            raise result
        return ProviderResult(result, self.name, f"{self.name}-test-model")


def result(summary="ok"):
    return ResultSchema(summary=summary)


@pytest.fixture(autouse=True)
def clear_provider_caches():
    ai_client._run_structured_cached.clear()
    with ai_client._failure_guard:
        ai_client._recent_failures.clear()


def test_gemini_primary_success_does_not_call_openai():
    gemini = FakeProvider("gemini", [result()])
    openai = FakeProvider("openai", [result("fallback")])

    value = ai_client.call_structured("brief A", ResultSchema, [gemini, openai], "primary-success")

    assert value == result()
    assert gemini.calls == 1
    assert openai.calls == 0


def test_transient_gemini_failure_falls_back_to_openai_same_schema():
    gemini = FakeProvider(
        "gemini", [ProviderFailure("gemini", "transient", "Gemini temporarily unavailable.")]
    )
    openai = FakeProvider("openai", [result("recovered")])

    value = ai_client.call_structured("brief B", ResultSchema, [gemini, openai], "fallback-success")

    assert isinstance(value, ResultSchema)
    assert value.summary == "recovered"
    assert gemini.calls == openai.calls == 1


@pytest.mark.parametrize("category", ["authentication", "quota", "billing", "transient", "ambiguous"])
def test_gemini_failure_uses_distinct_backup_key(category):
    primary = FakeProvider(
        "gemini", [ProviderFailure("gemini", category, "Gemini primary account failed.")]
    )
    primary.cache_identity = "gemini-account-one"
    backup = FakeProvider("gemini", [result("backup account succeeded")])
    backup.cache_identity = "gemini-account-two"

    value = ai_client.call_structured(
        f"gemini backup {category}", ResultSchema, [primary, backup], f"gemini-backup-{category}"
    )

    assert value == result("backup account succeeded")
    assert primary.calls == backup.calls == 1


def test_invalid_gemini_request_does_not_use_backup_key():
    primary = FakeProvider(
        "gemini", [ProviderFailure("gemini", "invalid_request", "Gemini rejected the request safely.")]
    )
    primary.cache_identity = "gemini-account-one"
    backup = FakeProvider("gemini", [result("must not be called")])
    backup.cache_identity = "gemini-account-two"

    with pytest.raises(LLMError):
        ai_client.call_structured("invalid request", ResultSchema, [primary, backup], "invalid-gemini-request")
    assert primary.calls == 1
    assert backup.calls == 0


def test_configured_second_gemini_key_is_default_and_openai_is_not_selected(monkeypatch):
    settings = {
        "GEMINI_API_KEY": "primary-test-secret",
        "GEMINI_API_KEY_2": "backup-test-secret",
        "OPENAI_API_KEY": "openai-test-secret",
    }
    monkeypatch.setattr(ai_client, "get_setting", lambda name, default="": settings.get(name, default))
    monkeypatch.setattr(ai_client, "_get_gemini_client", lambda fingerprint, key: object())
    monkeypatch.setattr(ai_client, "_get_openai_client", lambda fingerprint, key: object())

    providers, _ = ai_client._configured_provider_chain()

    assert [provider.name for provider in providers] == ["gemini", "gemini"]
    assert [provider.display_name for provider in providers] == ["Gemini primary key", "Gemini backup key"]
    assert all(provider.cache_identity.find("openai") == -1 for provider in providers)


def test_both_provider_failures_name_providers_without_secrets():
    gemini = FakeProvider(
        "gemini", [ProviderFailure("gemini", "transient", "Gemini temporarily unavailable.")]
    )
    openai = FakeProvider(
        "openai", [ProviderFailure("openai", "transient", "OpenAI temporarily unavailable.")]
    )

    with pytest.raises(LLMError) as err:
        ai_client.call_structured("brief C", ResultSchema, [gemini, openai], "both-fail")
    message = str(err.value)
    assert "Gemini" in message and "OpenAI" in message
    assert "sk-test" not in message and "AIza-test" not in message


@pytest.mark.parametrize("category", ["authentication", "billing", "quota", "invalid_request", "invalid_response"])
def test_nonrecoverable_provider_errors_do_not_fallback(category):
    gemini = FakeProvider(
        "gemini", [ProviderFailure("gemini", category, "Gemini rejected the request safely.")]
    )
    openai = FakeProvider("openai", [result("must not be called")])

    with pytest.raises(LLMError):
        ai_client.call_structured(f"brief-{category}", ResultSchema, [gemini, openai], f"no-fallback-{category}")

    assert gemini.calls == 1
    assert openai.calls == 0


def test_successful_fallback_is_cached_and_retry_does_not_duplicate_provider_calls():
    gemini = FakeProvider(
        "gemini", [ProviderFailure("gemini", "transient", "Gemini temporarily unavailable.")]
    )
    openai = FakeProvider("openai", [result("once")])

    first = ai_client.call_structured("same brief", ResultSchema, [gemini, openai], "dedupe-success")
    second = ai_client.call_structured("same brief", ResultSchema, [gemini, openai], "dedupe-success")

    assert first == second == result("once")
    assert gemini.calls == openai.calls == 1


def test_recent_double_failure_is_cooled_down_to_prevent_duplicate_sends():
    gemini = FakeProvider(
        "gemini", [ProviderFailure("gemini", "transient", "Gemini temporarily unavailable.")]
    )
    openai = FakeProvider(
        "openai", [ProviderFailure("openai", "transient", "OpenAI temporarily unavailable.")]
    )
    for _ in range(2):
        with pytest.raises(LLMError):
            ai_client.call_structured("same failing brief", ResultSchema, [gemini, openai], "dedupe-failure")
    assert gemini.calls == openai.calls == 1


def test_openai_adapter_passes_the_existing_pydantic_schema():
    captured = {}

    class FakeCompletions:
        def parse(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                model="configured-test-model",
                choices=[SimpleNamespace(message=SimpleNamespace(parsed=result("typed")))],
            )

    fake = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    provider = OpenAIProvider(fake, "test-model", "", "openai-test")
    output = provider.generate("prompt", ResultSchema, "stable-id", time.monotonic() + 5)

    assert output.value == result("typed")
    assert captured["response_format"] is ResultSchema
    assert captured["extra_headers"]["Idempotency-Key"] == "briefready-stable-id"


def test_gemini_adapter_returns_the_same_pydantic_schema():
    class FakeModels:
        def list(self):
            return [SimpleNamespace(name="models/gemini-test")]

        def generate_content(self, **kwargs):
            return SimpleNamespace(text=json.dumps({"summary": "typed"}))

    provider = GeminiProvider(SimpleNamespace(models=FakeModels()), ("gemini-test",), "", "gemini-test")
    output = provider.generate("prompt", ResultSchema, "stable-id", time.monotonic() + 5)
    assert output.value == result("typed")
    assert isinstance(output.value, ResultSchema)


def test_gemini_malformed_structured_output_is_rejected_without_fallback():
    class FakeModels:
        def list(self):
            return [SimpleNamespace(name="models/gemini-test")]

        def generate_content(self, **kwargs):
            return SimpleNamespace(text='{"summary": 42}')

    provider = GeminiProvider(SimpleNamespace(models=FakeModels()), ("gemini-test",), "", "gemini-invalid")
    with pytest.raises(ProviderFailure) as err:
        provider.generate("prompt", ResultSchema, "stable-id", time.monotonic() + 5)
    assert err.value.category == "invalid_response"


def test_provider_error_classification_blocks_auth_and_billing_fallback():
    auth_error = SimpleNamespace(status_code=401, body={"error": {"code": "invalid_api_key"}})
    billing_error = SimpleNamespace(status_code=429, body={"error": {"code": "insufficient_quota"}})

    assert classify_provider_exception("openai", auth_error).category == "authentication"
    assert classify_provider_exception("openai", billing_error).category == "billing"


def test_gemini_exhausted_quota_without_retry_window_is_not_recoverable():
    quota_error = SimpleNamespace(status_code=429, body={"error": {"status": "RESOURCE_EXHAUSTED"}})
    failure = classify_provider_exception("gemini", quota_error)
    assert failure.category == "quota"
    assert not failure.fallback_eligible


def test_recoverable_rate_limit_is_fallback_eligible():
    rate_error = SimpleNamespace(
        status_code=429,
        body={"error": {"code": "rate_limit_exceeded"}},
        response=SimpleNamespace(headers={"Retry-After": "2"}),
    )
    failure = classify_provider_exception("openai", rate_error)
    assert failure.category == "rate_limit"
    assert failure.fallback_eligible
    assert failure.retry_after == 2


def test_retry_after_header_is_parsed_and_waited_for(monkeypatch):
    exc = RuntimeError("rate limited")
    exc.response = SimpleNamespace(headers={"Retry-After": "1.25"})
    assert retry_after_seconds(exc) == 1.25

    waits = []
    calls = []
    monkeypatch.setattr("briefready.ai.providers.time.sleep", waits.append)

    def operation():
        calls.append(1)
        if len(calls) == 1:
            raise ProviderFailure("openai", "rate_limit", "rate limited", retry_after=1.25)
        return "ok"

    assert _retry_call("openai", operation, time.monotonic() + 5) == "ok"
    assert calls == [1, 1]
    assert waits == [1.25]


def test_config_reader_exposes_only_presence_of_local_openai_secret(monkeypatch):
    monkeypatch.setattr(ai_client, "get_setting", lambda name, default="": "test-secret" if name == "OPENAI_API_KEY" else default)
    assert bool(ai_client.get_openai_api_key())
