# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import json
import os
from typing import Protocol

from ..config import Settings
from ..db import Store
from .adapters import (
    AdapterError,
    AdapterResponse,
    AnthropicAdapter,
    GeminiAdapter,
    OllamaAdapter,
    OpenAIAdapter,
    SchemaValidationError,
)
from .client import (
    CapExceededError,
    ExperimentalModelRefusedError,
    LLMClient,
    RateLimitError,
    SecretRedactingFilter,
    can_use_hosted,
    redact_secrets,
)
from .registry import (
    BillingProvider,
    ModelSpec,
    NoOpBillingProvider,
    PlanSpec,
    check_global_circuit_breaker,
    estimate_cost,
    load_model_registry,
    load_plans_config,
)
from .resolver import MissingBYOKeyError, resolve_llm_client


class BudgetExceeded(RuntimeError):
    pass


class LLMProvider(Protocol):
    name: str

    def complete(self, prompt: str, *, system: str = "", tier: str = "cheap", purpose: str = "general", run_id: str = "") -> str: ...


class FakeLLM:
    name = "fake"

    def __init__(self, store: Store | None = None, responses: dict[str, str] | None = None):
        self.store = store
        self.responses = responses or {}
        self.calls: list[dict] = []

    def complete(self, prompt: str, *, system: str = "", tier: str = "cheap", purpose: str = "general", run_id: str = "") -> str:
        self.calls.append({"prompt": prompt, "system": system, "tier": tier, "purpose": purpose})
        if self.store:
            ph = hashlib.sha1(prompt.encode()).hexdigest()[:10]
            self.store.record_llm_call(run_id or "local", "fake", purpose, len(prompt) // 4, 20, 0.0, ph)
        for k, v in self.responses.items():
            if k in purpose or k in prompt:
                return v
        if purpose == "score":
            return json.dumps({"fit": 78, "reason": "Strong Playwright/TypeScript & CI/CD match", "matched": ["playwright", "typescript"], "missing": []})
        if purpose == "triage":
            return json.dumps({"category": "needs_human", "summary": "Recruiter outreach", "routine": False})
        return "Draft response prepared in dry-run/fake mode."


def get_llm(settings: Settings, store: Store | None = None) -> LLMProvider:
    if settings.llm_provider in ("anthropic", "gemini", "openai") and store is not None:
        key_env = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}[settings.llm_provider]
        if os.environ.get(key_env):
            try:
                return resolve_llm_client(store, "local", feature="general", settings=settings)
            except Exception:
                pass
    return FakeLLM(store)


__all__ = [
    "AdapterError",
    "AdapterResponse",
    "AnthropicAdapter",
    "BillingProvider",
    "BudgetExceeded",
    "CapExceededError",
    "ExperimentalModelRefusedError",
    "FakeLLM",
    "GeminiAdapter",
    "LLMClient",
    "LLMProvider",
    "MissingBYOKeyError",
    "ModelSpec",
    "NoOpBillingProvider",
    "OllamaAdapter",
    "OpenAIAdapter",
    "PlanSpec",
    "RateLimitError",
    "SchemaValidationError",
    "SecretRedactingFilter",
    "can_use_hosted",
    "check_global_circuit_breaker",
    "estimate_cost",
    "get_llm",
    "load_model_registry",
    "load_plans_config",
    "redact_secrets",
    "resolve_llm_client",
]
