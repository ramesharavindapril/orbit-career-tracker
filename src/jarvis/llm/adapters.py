# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Protocol

import httpx


class AdapterError(RuntimeError):
    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type


class SchemaValidationError(AdapterError):
    def __init__(self, message: str):
        super().__init__("schema_failure", message)


@dataclass
class AdapterResponse:
    text: str
    input_tokens: int
    output_tokens: int


class VendorAdapter(Protocol):
    provider: str

    def generate(self, prompt: str, *, system: str = "", model: str = "") -> AdapterResponse: ...
    def count_tokens(self, text: str) -> int: ...


def validate_json_schema(data: object, schema: dict) -> list[str]:
    """Lightweight deterministic JSON Schema validator (type, required, properties, enum)."""
    errs: list[str] = []
    expected_type = schema.get("type")
    if expected_type == "object":
        if not isinstance(data, dict):
            return [f"expected object, got {type(data).__name__}"]
        for req in schema.get("required") or ():
            if req not in data:
                errs.append(f"missing required key '{req}'")
        props = schema.get("properties") or {}
        for k, sub in props.items():
            if k in data:
                errs.extend(validate_json_schema(data[k], sub))
    elif expected_type == "array":
        if not isinstance(data, list):
            return [f"expected array, got {type(data).__name__}"]
    elif expected_type == "number":
        if not isinstance(data, (int, float)) or isinstance(data, bool):
            errs.append(f"expected number, got {type(data).__name__}")
    elif expected_type == "integer":
        if not isinstance(data, int) or isinstance(data, bool):
            errs.append(f"expected integer, got {type(data).__name__}")
    elif expected_type == "string":
        if not isinstance(data, str):
            errs.append(f"expected string, got {type(data).__name__}")
    if "enum" in schema and data not in schema["enum"]:
        errs.append(f"value {data!r} not in {schema['enum']}")
    return errs


def extract_json_object(raw: str) -> object:
    t = (raw or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S).strip()
    return json.loads(t)


class GeminiAdapter:
    provider = "gemini"

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=30.0)

    def count_tokens(self, text: str) -> int:
        return max(1, len(text or "") // 4)

    def generate(self, prompt: str, *, system: str = "", model: str = "gemini-flash-latest") -> AdapterResponse:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
        payload = {"contents": [{"parts": [{"text": f"{system}\n\n{prompt}" if system else prompt}]}]}
        try:
            r = self.client.post(url, json=payload)
        except httpx.TimeoutException as e:
            raise AdapterError("timeout", "Gemini request timed out") from e
        if r.status_code in (401, 403):
            raise AdapterError("invalid_key", "Gemini API key rejected")
        if r.status_code == 429:
            raise AdapterError("quota_exceeded", "Gemini quota exceeded")
        if r.status_code >= 400:
            raise AdapterError("provider_down", f"Gemini HTTP {r.status_code}")
        data = r.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        return AdapterResponse(
            text=text,
            input_tokens=int(usage.get("promptTokenCount", self.count_tokens(prompt))),
            output_tokens=int(usage.get("candidatesTokenCount", self.count_tokens(text))),
        )


class AnthropicAdapter:
    provider = "anthropic"

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=30.0)

    def count_tokens(self, text: str) -> int:
        return max(1, len(text or "") // 4)

    def generate(self, prompt: str, *, system: str = "", model: str = "claude-haiku-4-5") -> AdapterResponse:
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        payload = {"model": model, "max_tokens": 1024, "messages": [{"role": "user", "content": prompt}]}
        if system:
            payload["system"] = system
        try:
            r = self.client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        except httpx.TimeoutException as e:
            raise AdapterError("timeout", "Anthropic request timed out") from e
        if r.status_code in (401, 403):
            raise AdapterError("invalid_key", "Anthropic API key rejected")
        if r.status_code == 429:
            raise AdapterError("quota_exceeded", "Anthropic quota exceeded")
        if r.status_code >= 400:
            raise AdapterError("provider_down", f"Anthropic HTTP {r.status_code}")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []))
        usage = data.get("usage", {})
        return AdapterResponse(
            text=text,
            input_tokens=int(usage.get("input_tokens", self.count_tokens(prompt))),
            output_tokens=int(usage.get("output_tokens", self.count_tokens(text))),
        )


class OpenAIAdapter:
    provider = "openai"

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=30.0)

    def count_tokens(self, text: str) -> int:
        return max(1, len(text or "") // 4)

    def generate(self, prompt: str, *, system: str = "", model: str = "gpt-4o-mini") -> AdapterResponse:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        try:
            r = self.client.post("https://api.openai.com/v1/chat/completions", headers=headers, json={"model": model, "messages": msgs})
        except httpx.TimeoutException as e:
            raise AdapterError("timeout", "OpenAI request timed out") from e
        if r.status_code in (401, 403):
            raise AdapterError("invalid_key", "OpenAI API key rejected")
        if r.status_code == 429:
            raise AdapterError("quota_exceeded", "OpenAI quota exceeded")
        if r.status_code >= 400:
            raise AdapterError("provider_down", f"OpenAI HTTP {r.status_code}")
        data = r.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return AdapterResponse(
            text=text,
            input_tokens=int(usage.get("prompt_tokens", self.count_tokens(prompt))),
            output_tokens=int(usage.get("completion_tokens", self.count_tokens(text))),
        )


class OllamaAdapter:
    provider = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434", client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=30.0)

    def count_tokens(self, text: str) -> int:
        return max(1, len(text or "") // 4)

    def generate(self, prompt: str, *, system: str = "", model: str = "llama3.1") -> AdapterResponse:
        payload = {"model": model, "prompt": f"{system}\n\n{prompt}" if system else prompt, "stream": False}
        try:
            r = self.client.post(f"{self.base_url}/api/generate", json=payload)
        except httpx.TimeoutException as e:
            raise AdapterError("timeout", "Ollama request timed out") from e
        if r.status_code >= 400:
            raise AdapterError("provider_down", f"Ollama HTTP {r.status_code}")
        data = r.json()
        text = data.get("response", "")
        return AdapterResponse(text=text, input_tokens=self.count_tokens(prompt), output_tokens=self.count_tokens(text))
