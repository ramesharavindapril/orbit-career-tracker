from __future__ import annotations

import os

import httpx

from .base import OutgoingMessage


class TelegramNotifier:
    name = "telegram"

    def __init__(self, token: str | None = None, chat_id: str | None = None, client: httpx.Client | None = None):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")
        self.client = client or httpx.Client(timeout=15.0)

    def send(self, msg: OutgoingMessage) -> bool:
        if not self.token or not self.chat_id:
            return False
        payload: dict = {"chat_id": self.chat_id, "text": msg.text}
        if msg.buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": b.label, "callback_data": b.data} for b in msg.buttons[:3]]]
            }
        r = self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json=payload)
        return r.status_code < 400
