# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from enum import Enum
from urllib.parse import urlparse, urlunparse

from pydantic import BaseModel, Field


class SearchQuery(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: ["sdet", "test automation", "qa automation", "quality engineer"])
    locations: list[str] = Field(default_factory=lambda: ["bengaluru", "bangalore", "remote", "india"])
    remote_ok: bool = True
    max_age_days: int = 14


def canonical_url(url: str) -> str:
    """Strip tracking params/fragments so the same posting dedupes across sources."""
    p = urlparse(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/")
    # LinkedIn: keep only the numeric job id
    m = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)", path)
    if "linkedin.com" in host and m:
        return f"linkedin.com/jobs/view/{m.group(1)}"
    return urlunparse(("https", host, path, "", "", "")).removeprefix("https://")


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).strip()


class Job(BaseModel):
    title: str
    company: str
    location: str = ""
    url: str
    source: str
    description: str = ""
    salary_text: str | None = None
    posted_at: datetime | None = None
    remote_mode: str | None = None  # remote | hybrid | onsite | None
    sources: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    raw: dict = Field(default_factory=dict)

    @property
    def id(self) -> str:
        key = f"{norm(self.company)}|{norm(self.title)}|{norm(self.location)[:20]}"
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def model_post_init(self, _ctx) -> None:
        if self.source not in self.sources:
            self.sources.append(self.source)
        if self.url not in self.urls:
            self.urls.append(self.url)


class Score(BaseModel):
    job_id: str
    fit: int  # 0-100
    reason: str
    matched: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    method: str = "rules"  # rules | llm
    profile_hash: str = ""


class ApplicationStatus(str, Enum):
    saved = "saved"
    applied = "applied"
    screening = "screening"
    interview = "interview"
    offer = "offer"
    closed = "closed"


class ApplicationPackage(BaseModel):
    job_id: str
    resume_version: str
    resume_text: str
    cover_note: str = ""
    answers: dict[str, str] = Field(default_factory=dict)


class ApplyResult(BaseModel):
    ok: bool
    dry_run: bool = True
    status: str = "prepared"  # prepared | submitted | handoff | blocked | needs_input
    detail: str = ""
    handoff_url: str | None = None
    missing_answers: list[str] = Field(default_factory=list)
