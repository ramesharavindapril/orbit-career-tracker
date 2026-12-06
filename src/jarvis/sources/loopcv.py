# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import os

import httpx

from ..models import Job, SearchQuery


class LoopCVSource:
    """LoopCV job aggregation adapter (optional; requires LOOPCV_API_KEY)."""
    name = "loopcv"

    def __init__(self, api_key: str | None = None, client: httpx.Client | None = None):
        self.api_key = api_key or os.environ.get("LOOPCV_API_KEY", "")
        self.client = client or httpx.Client(timeout=20.0)

    def fetch(self, query: SearchQuery) -> list[Job]:
        if not self.api_key:
            return []
        headers = {"Authorization": f"Bearer {self.api_key}"}
        params = {"q": " ".join(query.keywords[:2]), "location": query.locations[0] if query.locations else "India"}
        r = self.client.get("https://api.loopcv.pro/v1/jobs", headers=headers, params=params)
        if r.status_code >= 400:
            return []
        jobs: list[Job] = []
        for item in r.json().get("jobs", []):
            jobs.append(
                Job(
                    title=item.get("title", ""),
                    company=item.get("company", ""),
                    location=item.get("location", ""),
                    url=item.get("url", ""),
                    source="loopcv",
                    description=item.get("description", ""),
                    salary_text=item.get("salary"),
                    raw=item,
                )
            )
        return jobs
