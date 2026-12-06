# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
from bs4 import BeautifulSoup

from ..models import Job, SearchQuery


def _clean_html(html: str) -> str:
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


NON_INDIA_RE = ("usa", "united states", "u.s.", "poland", "uk", "united kingdom", "london", "europe", "emea", "canada", "germany", "berlin", "france", "brazil", "mexico", "latam", "australia")


def _matches(job: Job, q: SearchQuery) -> bool:
    hay = f"{job.title} {job.description}".lower()
    kw_ok = not q.keywords or any(k.lower() in hay for k in q.keywords)
    loc = job.location.lower()
    if any(re_tok in loc for re_tok in NON_INDIA_RE) and not any(ok in loc for ok in ("india", "bengaluru", "bangalore", "global")):
        return False
    loc_ok = not q.locations or not loc or any(l.lower() in loc for l in q.locations) or (q.remote_ok and "remote" in loc)
    return kw_ok and loc_ok


class GreenhouseSource:
    name = "greenhouse"

    def __init__(self, boards: list[str], client: httpx.Client | None = None):
        self.boards = boards
        self.client = client or httpx.Client(timeout=15.0)

    def fetch(self, query: SearchQuery) -> list[Job]:
        jobs: list[Job] = []
        for board in self.boards:
            r = self.client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
            if r.status_code >= 400:
                continue
            for item in r.json().get("jobs", []):
                j = self._parse(board, item)
                if _matches(j, query):
                    jobs.append(j)
        return jobs

    @staticmethod
    def _parse(board: str, item: dict[str, Any]) -> Job:
        loc = (item.get("location") or {}).get("name", "")
        posted = None
        if item.get("updated_at"):
            try:
                posted = datetime.fromisoformat(item["updated_at"].replace("Z", "+00:00"))
            except ValueError:
                pass
        return Job(
            title=item.get("title", ""),
            company=board,
            location=loc,
            url=item.get("absolute_url", ""),
            source="greenhouse",
            description=_clean_html(item.get("content", "")),
            posted_at=posted,
            remote_mode="remote" if "remote" in loc.lower() else None,
            raw=item,
        )


class LeverSource:
    name = "lever"

    def __init__(self, boards: list[str], client: httpx.Client | None = None):
        self.boards = boards
        self.client = client or httpx.Client(timeout=15.0)

    def fetch(self, query: SearchQuery) -> list[Job]:
        jobs: list[Job] = []
        for board in self.boards:
            r = self.client.get(f"https://api.lever.co/v0/postings/{board}?mode=json")
            if r.status_code >= 400:
                continue
            for item in r.json():
                j = self._parse(board, item)
                if _matches(j, query):
                    jobs.append(j)
        return jobs

    @staticmethod
    def _parse(board: str, item: dict[str, Any]) -> Job:
        cats = item.get("categories") or {}
        loc = cats.get("location", "")
        return Job(
            title=item.get("text", ""),
            company=board,
            location=loc,
            url=item.get("hostedUrl", ""),
            source="lever",
            description=_clean_html(item.get("description", "") or item.get("descriptionPlain", "")),
            remote_mode="remote" if "remote" in loc.lower() else None,
            raw=item,
        )


class AshbySource:
    name = "ashby"

    def __init__(self, boards: list[str], client: httpx.Client | None = None):
        self.boards = boards
        self.client = client or httpx.Client(timeout=15.0)

    def fetch(self, query: SearchQuery) -> list[Job]:
        jobs: list[Job] = []
        for board in self.boards:
            r = self.client.get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
            if r.status_code >= 400:
                continue
            for item in r.json().get("jobs", []):
                j = self._parse(board, item)
                if _matches(j, query):
                    jobs.append(j)
        return jobs

    @staticmethod
    def _parse(board: str, item: dict[str, Any]) -> Job:
        loc = item.get("location", "")
        return Job(
            title=item.get("title", ""),
            company=board,
            location=loc,
            url=item.get("jobUrl", ""),
            source="ashby",
            description=_clean_html(item.get("descriptionHtml", "") or item.get("descriptionPlain", "")),
            remote_mode="remote" if item.get("isRemote") or "remote" in loc.lower() else None,
            raw=item,
        )
