# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import logging
import re
import time
import uuid
from collections import defaultdict

from ..db import Store
from .adapters import (
    AdapterError,
    AdapterResponse,
    SchemaValidationError,
    VendorAdapter,
    extract_json_object,
    validate_json_schema,
)
from .registry import (
    ModelSpec,
    PlanSpec,
    check_global_circuit_breaker,
    estimate_cost,
    load_model_registry,
    load_plans_config,
)

STRUCTURED_OUTPUT_FEATURES = {"offer_extraction", "scoring", "resume_fact_checks"}

_KEY_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-ant-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"(Bearer\s+)[0-9A-Za-z\-_.]{16,}"),
)


def redact_secrets(text: str) -> str:
    out = str(text or "")
    for pat in _KEY_PATTERNS:
        out = pat.sub(lambda m: f"{m.group(1)}[REDACTED]" if m.groups() else "[REDACTED]", out)
    return out


class SecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_secrets(str(record.msg))
        if record.args:
            record.args = tuple(redact_secrets(str(a)) if isinstance(a, str) else a for a in record.args)
        return True


class CapExceededError(AdapterError):
    def __init__(self, message: str):
        super().__init__("cap_reached", message)


class RateLimitError(AdapterError):
    def __init__(self, message: str):
        super().__init__("rate_limited", message)


class ExperimentalModelRefusedError(AdapterError):
    def __init__(self, message: str):
        super().__init__("experimental_model_refused", message)


_USER_MIN_CALLS: dict[str, list[float]] = defaultdict(list)


def can_use_hosted(
    store: Store,
    user_id: str,
    feature: str,
    plan: PlanSpec | None = None,
    billing_enabled: bool = False,
) -> tuple[bool, str]:
    """Execution-time entitlement check for hosted LLM usage."""
    ok_cb, cb_reason = check_global_circuit_breaker(store)
    if not ok_cb:
        return False, cb_reason

    plans, _ = load_plans_config()
    ai_cfg = store.get_ai_settings(user_id)
    p = plan or plans.get(ai_cfg.get("plan_id", "launch_free")) or plans["launch_free"]

    usage = store.user_usage_summary(user_id)
    if usage["hosted_month_cost_usd"] >= p.hosted_monthly_cost_cap_usd:
        return False, f"Hosted monthly cap (${p.hosted_monthly_cost_cap_usd:.2f}) reached; switch to BYO key in Settings > AI"
    if usage["hosted_daily_calls"] >= p.hosted_daily_call_cap:
        return False, f"Hosted daily call cap ({p.hosted_daily_call_cap}) reached; switch to BYO key in Settings > AI"
    fcap = p.per_feature_daily_caps.get(feature)
    if fcap is not None and usage["hosted_daily_by_feature"].get(feature, 0) >= fcap:
        return False, f"Hosted daily cap for '{feature}' ({fcap}) reached; switch to BYO key in Settings > AI"
    return True, "ok"


class LLMClient:
    """Unified provider-agnostic LLM client with metering, schema validation, and safety guards."""

    def __init__(
        self,
        *,
        adapter: VendorAdapter,
        store: Store,
        user_id: str,
        mode: str,
        model_id: str,
        feature: str = "general",
        registry: dict[str, ModelSpec] | None = None,
        billing_enabled: bool = False,
        allow_experimental: bool = False,
    ):
        self.adapter = adapter
        self.store = store
        self.user_id = user_id
        self.mode = mode  # "byo" | "hosted"
        self.model_id = model_id
        self.feature = feature
        self.name = adapter.provider
        self.registry = registry if registry is not None else load_model_registry()
        self.billing_enabled = billing_enabled
        self.allow_experimental = allow_experimental
        self._job_calls: dict[str, int] = defaultdict(int)

    def count_tokens(self, text: str) -> int:
        return self.adapter.count_tokens(text)

    def _pre_execution_guards(self, feature: str, job_id: str = "") -> None:
        plans, _ = load_plans_config()
        ai_cfg = self.store.get_ai_settings(self.user_id)
        plan = plans.get(ai_cfg.get("plan_id", "launch_free")) or plans["launch_free"]

        # Rate limit (applies to BOTH BYO and hosted)
        now_ts = time.monotonic()
        recent = [t for t in _USER_MIN_CALLS[self.user_id] if now_ts - t < 60.0]
        if len(recent) >= plan.max_calls_per_minute:
            raise RateLimitError(f"Rate limit exceeded ({plan.max_calls_per_minute}/min)")
        recent.append(now_ts)
        _USER_MIN_CALLS[self.user_id] = recent

        # Per-job loop guard (applies to BOTH BYO and hosted)
        if job_id:
            if self._job_calls[job_id] >= plan.max_calls_per_job:
                raise RateLimitError(f"Max calls per job ({plan.max_calls_per_job}) exceeded for {job_id}")
            self._job_calls[job_id] += 1

        # Experimental model gate for structured-output features
        spec = self.registry.get(self.model_id)
        if spec and spec.tier == "experimental" and feature in STRUCTURED_OUTPUT_FEATURES and not self.allow_experimental:
            raise ExperimentalModelRefusedError(
                f"Model '{self.model_id}' is experimental and refused for '{feature}' unless explicitly overridden"
            )

        # Hosted entitlement check at execution time
        if self.mode == "hosted":
            ok, reason = can_use_hosted(self.store, self.user_id, feature, plan=plan, billing_enabled=self.billing_enabled)
            if not ok:
                raise CapExceededError(reason)

    def generate(self, prompt: str, *, system: str = "", feature: str | None = None, job_id: str = "") -> str:
        feat = feature or self.feature
        req_id = uuid.uuid4().hex[:10]
        self._pre_execution_guards(feat, job_id=job_id)

        t0 = time.monotonic()
        try:
            resp: AdapterResponse = self.adapter.generate(prompt, system=system, model=self.model_id)
            lat = int((time.monotonic() - t0) * 1000)
            cost = estimate_cost(self.model_id, resp.input_tokens, resp.output_tokens, self.registry)
            self.store.record_llm_usage(
                user_id=self.user_id,
                feature=feat,
                mode=self.mode,
                provider=self.adapter.provider,
                model=self.model_id,
                input_tokens=resp.input_tokens,
                output_tokens=resp.output_tokens,
                estimated_cost_usd=cost,
                latency_ms=lat,
                success=True,
                request_id=req_id,
            )
            return resp.text
        except AdapterError as e:
            lat = int((time.monotonic() - t0) * 1000)
            self.store.record_llm_usage(
                user_id=self.user_id,
                feature=feat,
                mode=self.mode,
                provider=self.adapter.provider,
                model=self.model_id,
                input_tokens=self.count_tokens(prompt),
                output_tokens=0,
                estimated_cost_usd=0.0,
                latency_ms=lat,
                success=False,
                error_type=e.error_type,
                request_id=req_id,
            )
            raise

    def generate_json(self, prompt: str, schema: dict, *, system: str = "", feature: str | None = None, job_id: str = "") -> dict | list:
        feat = feature or self.feature
        raw = self.generate(prompt, system=system, feature=feat, job_id=job_id)
        try:
            parsed = extract_json_object(raw)
            errs = validate_json_schema(parsed, schema)
            if not errs:
                return parsed  # type: ignore[return-value]
            err_msg = "; ".join(errs)
        except Exception as e:
            err_msg = str(e)

        # Retry once with a repair prompt
        repair_prompt = f"Your previous response failed JSON schema validation ({err_msg}). Return ONLY valid JSON matching this schema:\n{schema}\nPrevious output:\n{raw[:1200]}"
        raw2 = self.generate(repair_prompt, system=system, feature=feat, job_id=job_id)
        try:
            parsed2 = extract_json_object(raw2)
            errs2 = validate_json_schema(parsed2, schema)
            if not errs2:
                return parsed2  # type: ignore[return-value]
            raise SchemaValidationError(f"Schema validation failed after repair retry: {'; '.join(errs2)}")
        except SchemaValidationError:
            raise
        except Exception as e:
            raise SchemaValidationError(f"Invalid JSON after repair retry: {e}") from e

    # Backward-compatible shim for existing callers
    def complete(self, prompt: str, *, system: str = "", tier: str = "cheap", purpose: str = "general", run_id: str = "") -> str:
        return self.generate(prompt, system=system, feature=purpose)
