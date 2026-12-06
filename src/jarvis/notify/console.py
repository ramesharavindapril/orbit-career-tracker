# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from .base import OutgoingMessage


class ConsoleNotifier:
    name = "console"

    def __init__(self):
        self.sent: list[OutgoingMessage] = []

    def send(self, msg: OutgoingMessage) -> bool:
        self.sent.append(msg)
        return True
