# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Button:
    label: str
    data: str  # e.g. "apply:1"


@dataclass
class OutgoingMessage:
    text: str
    buttons: list[Button] = field(default_factory=list)
    priority: str = "routine"  # immediate | routine | silent


@dataclass
class ParsedCommand:
    kind: str  # stop | status | pending | apply | skip | details | query
    indices: list[int] = field(default_factory=list)
    raw: str = ""


def parse_command(text: str) -> ParsedCommand:
    t = (text or "").strip()
    low = t.lower()
    if low in ("stop", "/stop", "kill"):
        return ParsedCommand(kind="stop", raw=t)
    if low in ("status", "/status"):
        return ParsedCommand(kind="status", raw=t)
    if low in ("pending", "/pending"):
        return ParsedCommand(kind="pending", raw=t)
    for verb in ("apply", "skip", "details"):
        m = re.match(rf"^{verb}[:\s]+([\d,\s]+)$", low)
        if m:
            nums = [int(x) for x in re.findall(r"\d+", m.group(1))]
            return ParsedCommand(kind=verb, indices=nums, raw=t)
    return ParsedCommand(kind="query", raw=t)


class Notifier(Protocol):
    name: str

    def send(self, msg: OutgoingMessage) -> bool: ...
