from __future__ import annotations

import hashlib
import json
import os
from typing import Protocol

import httpx

from .config import Settings
from .db import Store

# Approximate USD per 1M tokens (input, output)
PRICING: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5": (0.80, 4.00),
    "claude-sonnet-4-5": (3.00, 15.00),
    "gemini-flash-latest": (0.15, 0.60),
    "gemini-pro-latest": (1.25, 10.00),
    "fake": (0.0, 0.0),
}


def estimate_cost(model: str, in_tokens: int, out_tokens: int) -> float:
    pin, pout = PRICING.get(model, (1.0, 5.0))
    return round((in_tokens * pin + out_tokens * pout) / 1_000_000, 6)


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


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings, store: Store | None = None):
        self.settings = settings
        self.store = store
        import anthropic  # local import so tests work offline
        self.client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))

    def complete(self, prompt: str, *, system: str = "", tier: str = "cheap", purpose: str = "general", run_id: str = "") -> str:
        if self.store and self.store.cost_today() >= self.settings.daily_llm_budget_usd:
            raise BudgetExceeded("Daily LLM budget exceeded")
        model = self.settings.cheap_model if tier == "cheap" else self.settings.strong_model
        resp = self.client.messages.create(
            model=model,
            max_tokens=1024,
            system=system or "You are Jarvis, a concise, factual job-search assistant.",
            messages=[{"role": "user", "content": prompt}],
        )
        text = "".join(getattr(b, "text", "") for b in resp.content)
        in_t = getattr(resp.usage, "input_tokens", 0)
        out_t = getattr(resp.usage, "output_tokens", 0)
        if self.store:
            ph = hashlib.sha1(prompt.encode()).hexdigest()[:10]
            self.store.record_llm_call(run_id or "live", model, purpose, in_t, out_t, estimate_cost(model, in_t, out_t), ph)
        return text


class GeminiProvider:
    name = "gemini"

    def __init__(self, settings: Settings, store: Store | None = None):
        self.settings = settings
        self.store = store
        self.api_key = os.environ.get("GEMINI_API_KEY", "")

    def complete(self, prompt: str, *, system: str = "", tier: str = "cheap", purpose: str = "general", run_id: str = "") -> str:
        if self.store and self.store.cost_today() >= self.settings.daily_llm_budget_usd:
            raise BudgetExceeded("Daily LLM budget exceeded")
        model = self.settings.gemini_cheap_model if tier == "cheap" else self.settings.gemini_strong_model
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
        payload = {
            "contents": [{"parts": [{"text": f"{system}\n\n{prompt}" if system else prompt}]}],
        }
        r = httpx.post(url, json=payload, timeout=30.0)
        r.raise_for_status()
        data = r.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        in_t = int(usage.get("promptTokenCount", 0))
        out_t = int(usage.get("candidatesTokenCount", 0))
        if self.store:
            ph = hashlib.sha1(prompt.encode()).hexdigest()[:10]
            self.store.record_llm_call(run_id or "live", model, purpose, in_t, out_t, estimate_cost(model, in_t, out_t), ph)
        return text


def get_llm(settings: Settings, store: Store | None = None) -> LLMProvider:
    if settings.llm_provider == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
        return AnthropicProvider(settings, store)
    if settings.llm_provider == "gemini" and os.environ.get("GEMINI_API_KEY"):
        return GeminiProvider(settings, store)
    return FakeLLM(store)
