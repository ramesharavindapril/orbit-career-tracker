# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import pathlib
import re

import yaml
from pydantic import BaseModel, Field


class Profile(BaseModel):
    target_titles: list[str] = Field(default_factory=list)
    avoid_title_terms: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    min_ctc_lpa: float = 0
    min_years: int = 0
    max_years: int = 99
    skills: dict[str, int] = Field(default_factory=dict)
    blocklist_companies: list[str] = Field(default_factory=list)

    @classmethod
    def load(cls, path: str) -> "Profile":
        return cls(**yaml.safe_load(pathlib.Path(path).read_text()))

    @property
    def hash(self) -> str:
        return hashlib.sha1(repr(sorted(self.skills.items()) + [self.min_ctc_lpa, self.target_titles]).encode()).hexdigest()[:10]


PLACEHOLDER = re.compile(r"\[FILL IN\]", re.I)

# Question patterns -> fact key. Only these may be answered automatically.
QUESTION_MAP: list[tuple[re.Pattern, str]] = [
    (re.compile(r"notice\s*period|how soon can you join|joining time", re.I), "notice_period"),
    (re.compile(r"current\s*(ctc|salary|compensation)|present\s*(ctc|salary)", re.I), "current_ctc"),
    (re.compile(r"expected\s*(ctc|salary|compensation)|salary expectation", re.I), "expected_ctc"),
    (re.compile(r"years?\s*of\s*(total\s*)?experience|total experience", re.I), "years_experience"),
    (re.compile(r"(current|preferred)?\s*location|where are you (based|located)|relocat", re.I), "work_location_preference"),
    (re.compile(r"linkedin", re.I), "linkedin"),
    (re.compile(r"portfolio|website", re.I), "portfolio"),
    (re.compile(r"github", re.I), "github"),
    (re.compile(r"e-?mail", re.I), "email"),
    (re.compile(r"phone|mobile|contact number", re.I), "phone"),
    (re.compile(r"first name", re.I), "first_name"),
    (re.compile(r"last name|surname", re.I), "last_name"),
    (re.compile(r"full name|your name", re.I), "full_name"),
    (re.compile(r"availab(le|ility).*(call|interview)", re.I), "availability_for_calls"),
    (re.compile(r"sponsor|work authori[sz]ation|visa", re.I), "work_authorization"),
]


class Facts(BaseModel):
    data: dict[str, str]

    @classmethod
    def load(cls, path: str) -> "Facts":
        raw = yaml.safe_load(pathlib.Path(path).read_text()) or {}
        data = {k: str(v) for k, v in raw.items()}
        parts = data.get("full_name", "").split()
        if parts:
            data.setdefault("first_name", parts[0])
            data.setdefault("last_name", parts[-1] if len(parts) > 1 else "")
        return cls(data=data)

    def get(self, key: str) -> str | None:
        v = self.data.get(key)
        if v is None or PLACEHOLDER.search(v):
            return None
        return v

    def answer(self, question: str) -> str | None:
        """Return a fact for a form question, or None => pause and ask the owner. Never guesses."""
        for pat, key in QUESTION_MAP:
            if pat.search(question):
                return self.get(key)
        return None

    def trimmed_profile(self) -> dict[str, str]:
        """What third parties may see by default: no phone, no CTC."""
        keep = ("full_name", "email", "location", "linkedin", "portfolio", "github", "years_experience")
        return {k: self.data[k] for k in keep if k in self.data}
