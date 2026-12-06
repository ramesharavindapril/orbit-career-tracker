# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import os

from ..config import Settings
from ..db import Store
from .adapters import AdapterError, AnthropicAdapter, GeminiAdapter, OllamaAdapter, OpenAIAdapter, VendorAdapter
from .client import LLMClient
from .registry import load_model_registry


class MissingBYOKeyError(AdapterError):
    def __init__(self, provider: str):
        super().__init__(
            "missing_byo_key",
            f"BYO mode requires your {provider} API key. Add it in Settings > AI (never falls back to hosted).",
        )


def _hosted_env_key(provider: str) -> str:
    env_map = {
        "gemini": "GEMINI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "openai": "OPENAI_API_KEY",
        "ollama": "OLLAMA_BASE_URL",
    }
    return os.environ.get(env_map.get(provider, ""), "")


def _build_adapter(provider: str, key: str) -> VendorAdapter:
    if provider == "gemini":
        return GeminiAdapter(key)
    if provider == "anthropic":
        return AnthropicAdapter(key)
    if provider == "openai":
        return OpenAIAdapter(key)
    if provider == "ollama":
        return OllamaAdapter(key or "http://127.0.0.1:11434")
    raise AdapterError("unknown_provider", f"Unsupported provider: {provider}")


def resolve_llm_client(
    store: Store,
    user_id: str,
    feature: str = "general",
    *,
    settings: Settings | None = None,
    allow_experimental: bool = False,
) -> LLMClient:
    """Resolve per-user LLMClient. Never silently falls back from BYO to hosted."""
    ai_cfg = store.get_ai_settings(user_id)
    mode = ai_cfg["llm_mode"]
    provider = ai_cfg["llm_provider"]
    model_id = ai_cfg["llm_model"]
    reg = load_model_registry()
    if model_id in reg:
        provider = reg[model_id].provider

    if mode == "byo":
        sec = store.load_encrypted_secret(user_id, f"llm:{provider}")
        key = (sec or {}).get("api_key", "")
        if not key and user_id == "local":
            key = _hosted_env_key(provider)
        if not key and provider != "ollama":
            raise MissingBYOKeyError(provider)
        adapter = _build_adapter(provider, key)
    else:
        key = _hosted_env_key(provider)
        if not key and provider != "ollama":
            raise AdapterError("provider_down", f"Hosted provider '{provider}' is not configured on server")
        adapter = _build_adapter(provider, key)

    return LLMClient(
        adapter=adapter,
        store=store,
        user_id=user_id,
        mode=mode,
        model_id=model_id,
        feature=feature,
        registry=reg,
        billing_enabled=bool(settings.billing_enabled) if settings else False,
        allow_experimental=allow_experimental,
    )
