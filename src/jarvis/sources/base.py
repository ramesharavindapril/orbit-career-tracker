# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from typing import Protocol

from ..models import Job, SearchQuery


class JobSource(Protocol):
    name: str

    def fetch(self, query: SearchQuery) -> list[Job]: ...
