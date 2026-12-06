# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import os
import pathlib

from pydantic import BaseModel

ROOT = pathlib.Path(__file__).resolve().parents[2]


class Settings(BaseModel):
    db_path: str = str(ROOT / "data" / "jarvis.sqlite")
    facts_path: str = ""
    profile_path: str = str(ROOT / "config" / "profile.yaml")
    llm_provider: str = "fake"  # fake | anthropic | gemini
    cheap_model: str = "claude-haiku-4-5"
    strong_model: str = "claude-sonnet-4-5"
    gemini_cheap_model: str = "gemini-flash-latest"
    gemini_strong_model: str = "gemini-pro-latest"
    notifier: str = "console"  # console | telegram | whatsapp
    dry_run_default: bool = True
    public_base_url: str = "http://127.0.0.1:8000"
    daily_llm_budget_usd: float = 2.0
    enable_onboarding: bool = False
    enable_multi_user: bool = False
    billing_enabled: bool = False

    @classmethod
    def load(cls) -> "Settings":
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=False)  # real env vars win over the file
        s = cls()
        for field in cls.model_fields:
            env = os.environ.get("JARVIS_" + field.upper())
            if env is not None:
                cur = getattr(s, field)
                setattr(s, field, (env.lower() in ("1", "true", "yes")) if isinstance(cur, bool) else type(cur)(env))
        if not s.facts_path:
            local = ROOT / "config" / "facts.local.yaml"
            s.facts_path = str(local if local.exists() else ROOT / "config" / "facts.example.yaml")
        return s
