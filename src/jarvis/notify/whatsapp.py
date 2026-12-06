# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import hashlib
import hmac
import os

import httpx

from .base import OutgoingMessage


def verify_meta_signature(app_secret: str, raw_body: bytes, header_sig: str) -> bool:
    """Verify Meta X-Hub-Signature-256 webhook header."""
    if not app_secret or not header_sig.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_sig)


class WhatsAppNotifier:
    """Official Meta WhatsApp Business Cloud API adapter."""
    name = "whatsapp"

    def __init__(self, token: str | None = None, phone_id: str | None = None, to_number: str | None = None, client: httpx.Client | None = None):
        self.token = token or os.environ.get("WA_TOKEN", "")
        self.phone_id = phone_id or os.environ.get("WA_PHONE_ID", "")
        self.to_number = to_number or os.environ.get("WA_TO_NUMBER", "")
        self.client = client or httpx.Client(timeout=15.0)

    def send(self, msg: OutgoingMessage) -> bool:
        if not (self.token and self.phone_id and self.to_number):
            return False
        url = f"https://graph.facebook.com/v21.0/{self.phone_id}/messages"
        headers = {"Authorization": f"Bearer {self.token}"}
        if msg.buttons:
            payload = {
                "messaging_product": "whatsapp",
                "to": self.to_number,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": msg.text[:1024]},
                    "action": {
                        "buttons": [
                            {"type": "reply", "reply": {"id": b.data[:256], "title": b.label[:20]}}
                            for b in msg.buttons[:3]
                        ]
                    },
                },
            }
        else:
            payload = {
                "messaging_product": "whatsapp",
                "to": self.to_number,
                "type": "text",
                "text": {"body": msg.text[:4096]},
            }
        r = self.client.post(url, headers=headers, json=payload)
        return r.status_code < 400
