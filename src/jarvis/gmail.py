from __future__ import annotations

import pathlib


class GmailClient:
    """Official Google Gmail API wrapper (polling in local dev; Pub/Sub when hosted)."""

    def __init__(self, credentials_path: str = "secrets/credentials.json", token_path: str = "secrets/token.json"):
        self.credentials_path = pathlib.Path(credentials_path)
        self.token_path = pathlib.Path(token_path)

    def configured(self) -> bool:
        return self.credentials_path.exists()

    def status(self) -> dict:
        return {
            "configured": self.configured(),
            "token_present": self.token_path.exists(),
            "note": "Place Google OAuth credentials.json in secrets/ to enable live Gmail polling." if not self.configured() else "Ready",
        }
