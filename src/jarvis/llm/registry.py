# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Protocol

import yaml

from ..config import ROOT
from ..db import Store


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    provider: str
    context_limit: int
    input_price_per_1m: float
    output_price_per_1m: float
    tier: str  # tested | experimental
    supported_features: tuple[str, ...]


@dataclass(frozen=True)
class PlanSpec:
    plan_id: str
    hosted_monthly_cost_cap_usd: float
    hosted_daily_call_cap: int
    per_feature_daily_caps: dict[str, int]
    allowed_models: tuple[str, ...]
    max_calls_per_minute: int
    max_calls_per_job: int


def load_model_registry(path: pathlib.Path | None = None) -> dict[str, ModelSpec]:
    p = path or (ROOT / "config" / "models.yaml")
    raw = yaml.safe_load(p.read_text()) or {}
    out: dict[str, ModelSpec] = {}
    for key, cfg in (raw.get("models") or {}).items():
        out[key] = ModelSpec(
            model_id=str(cfg.get("model_id", key)),
            provider=str(cfg["provider"]),
            context_limit=int(cfg.get("context_limit", 128000)),
            input_price_per_1m=float(cfg.get("input_price_per_1m", 0.0)),
            output_price_per_1m=float(cfg.get("output_price_per_1m", 0.0)),
            tier=str(cfg.get("tier", "tested")),
            supported_features=tuple(cfg.get("supported_features") or ()),
        )
    return out


def load_plans_config(path: pathlib.Path | None = None) -> tuple[dict[str, PlanSpec], dict[str, float]]:
    p = path or (ROOT / "config" / "plans.yaml")
    raw = yaml.safe_load(p.read_text()) or {}
    plans: dict[str, PlanSpec] = {}
    for pid, cfg in (raw.get("plans") or {}).items():
        plans[pid] = PlanSpec(
            plan_id=pid,
            hosted_monthly_cost_cap_usd=float(cfg.get("hosted_monthly_cost_cap_usd", 5.0)),
            hosted_daily_call_cap=int(cfg.get("hosted_daily_call_cap", 60)),
            per_feature_daily_caps=dict(cfg.get("per_feature_daily_caps") or {}),
            allowed_models=tuple(cfg.get("allowed_models") or ()),
            max_calls_per_minute=int(cfg.get("max_calls_per_minute", 20)),
            max_calls_per_job=int(cfg.get("max_calls_per_job", 5)),
        )
    cb = {k: float(v) for k, v in (raw.get("circuit_breaker") or {}).items()}
    return plans, cb


def estimate_cost(model: str, in_tokens: int, out_tokens: int, registry: dict[str, ModelSpec] | None = None) -> float:
    reg = registry if registry is not None else load_model_registry()
    spec = reg.get(model)
    if not spec:
        return 0.0
    return round((in_tokens * spec.input_price_per_1m + out_tokens * spec.output_price_per_1m) / 1_000_000, 6)


class BillingProvider(Protocol):
    def check_entitlement(self, user_id: str, plan_id: str) -> bool: ...
    def upgrade_plan(self, user_id: str, target_plan: str) -> dict: ...


class NoOpBillingProvider:
    """Stub billing provider used while BILLING_ENABLED=false."""

    def check_entitlement(self, user_id: str, plan_id: str) -> bool:
        return True

    def upgrade_plan(self, user_id: str, target_plan: str) -> dict:
        return {"ok": True, "billing_enabled": False, "user_id": user_id, "plan_id": target_plan}


def check_global_circuit_breaker(store: Store, cb_cfg: dict[str, float] | None = None) -> tuple[bool, str]:
    """Trip hosted mode globally if daily or monthly hosted spend exceeds threshold."""
    if store.kv_get("hosted_circuit_tripped") == "1":
        return False, "Global hosted circuit breaker tripped"
    _, default_cb = load_plans_config()
    cfg = cb_cfg or default_cb
    day_spend, month_spend = store.global_hosted_spend()
    if day_spend >= cfg.get("global_daily_hosted_usd", 25.0):
        store.kv_set("hosted_circuit_tripped", "1")
        store.log_decision("circuit_breaker", "hosted_llm", "global", "deny", f"Daily hosted spend ${day_spend:.2f} exceeded cap", dry_run=store.dry_run)
        return False, "Global daily hosted spend cap exceeded"
    if month_spend >= cfg.get("global_monthly_hosted_usd", 250.0):
        store.kv_set("hosted_circuit_tripped", "1")
        store.log_decision("circuit_breaker", "hosted_llm", "global", "deny", f"Monthly hosted spend ${month_spend:.2f} exceeded cap", dry_run=store.dry_run)
        return False, "Global monthly hosted spend cap exceeded"
    return True, "ok"
