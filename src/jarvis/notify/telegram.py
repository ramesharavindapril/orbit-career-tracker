# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import os
from typing import Callable

import httpx

from ..db import Store
from .base import OutgoingMessage


class TelegramNotifier:
    name = "telegram"

    def __init__(self, token: str | None = None, chat_id: str | None = None, client: httpx.Client | None = None):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = str(chat_id or os.environ.get("TELEGRAM_CHAT_ID", ""))
        self.client = client or httpx.Client(timeout=15.0)

    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(self, msg: OutgoingMessage) -> bool:
        if not self.configured():
            return False
        payload: dict = {"chat_id": self.chat_id, "text": msg.text}
        if msg.buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": b.label, "callback_data": b.data} for b in msg.buttons[:3]]]
            }
        r = self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json=payload)
        return r.status_code < 400

    def poll_once(self, store: Store, on_command: Callable[[str], str]) -> int:
        """Fetch new updates from Telegram, ignore unauthorized chats, and dispatch commands."""
        if not self.configured():
            return 0
        offset = int(store.kv_get("telegram_offset") or 0)
        r = self.client.get(
            f"https://api.telegram.org/bot{self.token}/getUpdates",
            params={"offset": offset, "timeout": 0, "allowed_updates": ["message", "callback_query"]},
        )
        if r.status_code >= 400:
            return 0
        processed = 0
        for upd in r.json().get("result", []):
            uid = int(upd["update_id"])
            store.kv_set("telegram_offset", str(uid + 1))

            cb = upd.get("callback_query")
            if cb:
                chat_id = str((cb.get("message") or {}).get("chat", {}).get("id", ""))
                if chat_id == self.chat_id or store.user_by_telegram_chat(chat_id):
                    on_command(cb.get("data", ""))
                    self.client.post(
                        f"https://api.telegram.org/bot{self.token}/answerCallbackQuery",
                        json={"callback_query_id": cb["id"]},
                    )
                    processed += 1
                continue

            msg = upd.get("message")
            if msg:
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                text = (msg.get("text") or "").strip()
                if text.lower().startswith("/link "):
                    code = text.split(None, 1)[1].strip()
                    linked_uid = store.link_telegram_by_code(code, chat_id)
                    reply = "Linked Telegram to your Orbit account." if linked_uid else "Invalid or expired link code."
                    self.client.post(f"https://api.telegram.org/bot{self.token}/sendMessage", json={"chat_id": chat_id, "text": reply})
                    processed += 1
                    continue
                if (chat_id == self.chat_id or store.user_by_telegram_chat(chat_id)) and text:
                    on_command(text)
                    processed += 1
        return processed
