import json
import logging

import httpx
import pytest

from jarvis.db import Store, now
from jarvis.llm import (
    AnthropicAdapter,
    CapExceededError,
    ExperimentalModelRefusedError,
    GeminiAdapter,
    LLMClient,
    MissingBYOKeyError,
    OllamaAdapter,
    OpenAIAdapter,
    RateLimitError,
    SchemaValidationError,
    SecretRedactingFilter,
    can_use_hosted,
    estimate_cost,
    redact_secrets,
    resolve_llm_client,
)
from jarvis.llm.adapters import AdapterError, AdapterResponse


class _ScriptedAdapter:
    provider = "gemini"

    def __init__(self, responses):
        self._resps = list(responses)

    def count_tokens(self, text: str) -> int:
        return max(1, len(text) // 4)

    def generate(self, prompt: str, *, system: str = "", model: str = "") -> AdapterResponse:
        nxt = self._resps.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return AdapterResponse(text=nxt, input_tokens=100, output_tokens=40)


def test_registry_pricing_and_schema_repair_retry(tmp_path):
    store = Store(tmp_path / "llm.sqlite")
    cost = estimate_cost("gemini-flash-latest", 1_000_000, 1_000_000)
    assert cost == pytest.approx(0.75, rel=1e-4)

    schema = {"type": "object", "required": ["fit"], "properties": {"fit": {"type": "integer"}}}
    ad = _ScriptedAdapter(["not json", '{"fit": 82}'])
    client = LLMClient(adapter=ad, store=store, user_id="local", mode="byo", model_id="gemini-flash-latest", feature="scoring")
    res = client.generate_json("Score this job", schema)
    assert res == {"fit": 82}

    ad_bad = _ScriptedAdapter(["bad", "still bad"])
    client2 = LLMClient(adapter=ad_bad, store=store, user_id="local", mode="byo", model_id="gemini-flash-latest", feature="scoring")
    with pytest.raises(SchemaValidationError):
        client2.generate_json("Score this job", schema)


def test_resolver_never_falls_back_from_byo_to_hosted(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyServerHostedKey1234567890123")
    store = Store(tmp_path / "res.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('u1', 'u1@example.com', 'U1', ?)", (now(),))
    store.save_ai_settings("u1", llm_mode="byo", llm_provider="gemini", llm_model="gemini-flash-latest")

    with pytest.raises(MissingBYOKeyError):
        resolve_llm_client(store, "u1", feature="scoring")


def test_key_redaction_and_cross_tenant_isolation(tmp_path):
    store = Store(tmp_path / "sec.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('u1', 'u1@e.com', 'U1', ?)", (now(),))
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('u2', 'u2@e.com', 'U2', ?)", (now(),))
    secret_key = "sk-ant-secretkey1234567890abcd"
    store.store_encrypted_secret("u1", "llm:anthropic", {"api_key": secret_key, "last4": "abcd"})

    assert store.load_encrypted_secret("u2", "llm:anthropic") is None
    assert secret_key not in redact_secrets(f"failed with {secret_key}")

    rec = logging.LogRecord("orbit", logging.ERROR, "", 0, f"auth error {secret_key}", (), None)
    SecretRedactingFilter().filter(rec)
    assert secret_key not in str(rec.msg)


def test_execution_time_caps_circuit_breaker_and_experimental_gate(tmp_path):
    store = Store(tmp_path / "caps.sqlite")
    store.x("INSERT INTO users(id, email, display_name, created_at) VALUES('u1', 'u1@e.com', 'U1', ?)", (now(),))
    store.save_ai_settings("u1", llm_mode="hosted", llm_provider="gemini", llm_model="gemini-flash-latest")

    # Experimental model refused for structured output unless overridden
    exp_client = LLMClient(adapter=_ScriptedAdapter(['{"fit": 70}']), store=store, user_id="u1", mode="byo", model_id="ollama/llama3.1", feature="offer_extraction")
    with pytest.raises(ExperimentalModelRefusedError):
        exp_client.generate("extract offer")

    # Exceed hosted monthly cap
    store.record_llm_usage(user_id="u1", feature="scoring", mode="hosted", provider="gemini", model="gemini-flash-latest", input_tokens=10, output_tokens=10, estimated_cost_usd=6.0, latency_ms=50, success=True)
    ok, reason = can_use_hosted(store, "u1", "scoring")
    assert ok is False and "BYO" in reason

    hosted_client = LLMClient(adapter=_ScriptedAdapter(["ok"]), store=store, user_id="u1", mode="hosted", model_id="gemini-flash-latest", feature="scoring")
    with pytest.raises(CapExceededError):
        hosted_client.generate("score")

    # BYO is unaffected by hosted caps, but still respects per-job loop guard
    byo_client = LLMClient(adapter=_ScriptedAdapter(["ok"] * 10), store=store, user_id="u1", mode="byo", model_id="gemini-flash-latest", feature="scoring")
    for _ in range(5):
        assert byo_client.generate("ok", job_id="job-loop") == "ok"
    with pytest.raises(RateLimitError):
        byo_client.generate("ok", job_id="job-loop")

    # Global circuit breaker trips when daily spend >= $25
    store.record_llm_usage(user_id="u1", feature="scoring", mode="hosted", provider="gemini", model="gemini-flash-latest", input_tokens=10, output_tokens=10, estimated_cost_usd=26.0, latency_ms=50, success=True)
    ok_cb, _ = can_use_hosted(store, "u1", "scoring")
    assert ok_cb is False
    assert store.kv_get("hosted_circuit_tripped") == "1"


def test_adapter_contracts_mocked():
    def _mock_transport(status_code=200, body=None, exc=None):
        def handler(request):
            if exc:
                raise exc
            return httpx.Response(status_code, json=body or {})
        return httpx.Client(transport=httpx.MockTransport(handler))

    # Gemini success + 429 quota
    g_ok = GeminiAdapter("AIzaFake123", client=_mock_transport(200, {"candidates": [{"content": {"parts": [{"text": "hi"}]}}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2}}))
    assert g_ok.generate("hello").text == "hi"
    with pytest.raises(AdapterError) as e_q:
        GeminiAdapter("AIzaFake123", client=_mock_transport(429, {})).generate("hello")
    assert e_q.value.error_type == "quota_exceeded"

    # Anthropic timeout
    with pytest.raises(AdapterError) as e_to:
        AnthropicAdapter("sk-ant-123", client=_mock_transport(exc=httpx.ReadTimeout("timeout"))).generate("hello")
    assert e_to.value.error_type == "timeout"

    # OpenAI invalid key
    with pytest.raises(AdapterError) as e_ik:
        OpenAIAdapter("sk-123", client=_mock_transport(401, {})).generate("hello")
    assert e_ik.value.error_type == "invalid_key"

    # Ollama success
    ol = OllamaAdapter(client=_mock_transport(200, {"response": "local ok"}))
    assert ol.generate("hello").text == "local ok"
