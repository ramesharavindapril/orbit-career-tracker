# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import base64
import pathlib
from datetime import datetime, timedelta, timezone
from typing import Any

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


def _decode_b64(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode()).decode("utf-8", errors="replace")


def _extract_body(payload: dict[str, Any]) -> str:
    if payload.get("body", {}).get("data"):
        return _decode_b64(payload["body"]["data"])
    parts = payload.get("parts") or []
    html_part = ""
    text_part = ""
    for p in parts:
        mime = p.get("mimeType", "")
        if mime == "text/html" and p.get("body", {}).get("data"):
            html_part = _decode_b64(p["body"]["data"])
        elif mime == "text/plain" and p.get("body", {}).get("data"):
            text_part = _decode_b64(p["body"]["data"])
        elif p.get("parts"):
            nested = _extract_body(p)
            if nested:
                return nested
    return html_part or text_part


class GmailClient:
    """Official Google Gmail & Calendar API client (polling in local dev)."""

    def __init__(self, credentials_path: str = "secrets/credentials.json", token_path: str = "secrets/token.json"):
        self.credentials_path = pathlib.Path(credentials_path)
        self.token_path = pathlib.Path(token_path)

    def configured(self) -> bool:
        return self.credentials_path.exists()

    def status(self) -> dict:
        return {
            "configured": self.configured(),
            "token_present": self.token_path.exists(),
            "note": (
                "Run `.venv/bin/python scripts/google_auth.py` to complete OAuth consent."
                if self.configured() and not self.token_path.exists()
                else ("Ready" if self.token_path.exists() else "Place credentials.json in secrets/")
            ),
        }

    def get_credentials(self, interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if self.token_path.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self.token_path.write_text(creds.to_json())
            return creds
        if not interactive or not self.credentials_path.exists():
            return None
        import json
        from urllib.parse import urlparse

        raw_cfg = json.loads(self.credentials_path.read_text())
        port = 0
        if "web" in raw_cfg:
            uris = raw_cfg["web"].get("redirect_uris") or []
            if uris:
                port = urlparse(uris[0]).port or 8085
            else:
                port = 8085
        flow = InstalledAppFlow.from_client_secrets_file(str(self.credentials_path), SCOPES)
        creds = flow.run_local_server(port=port)
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(creds.to_json())
        return creds

    def _fetch_with_creds(self, creds, max_results: int, query: str) -> list[dict]:
        from googleapiclient.discovery import build

        svc = build("gmail", "v1", credentials=creds)
        res = svc.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
        out: list[dict] = []
        for m in res.get("messages", []):
            full = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
            headers = {h["name"].lower(): h["value"] for h in full.get("payload", {}).get("headers", [])}
            out.append(
                {
                    "id": m["id"],
                    "sender": headers.get("from", ""),
                    "subject": headers.get("subject", ""),
                    "body": _extract_body(full.get("payload", {})),
                }
            )
        return out

    def fetch_recent_messages(self, max_results: int = 15, query: str = "newer_than:2d") -> list[dict]:
        creds = self.get_credentials(interactive=False)
        if not creds:
            return []
        return self._fetch_with_creds(creds, max_results=max_results, query=query)

    def fetch_recent_messages_for_token(
        self,
        token_data: dict | str,
        max_results: int = 15,
        query: str = "newer_than:2d",
    ) -> tuple[list[dict], dict | None]:
        import json
        import os
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        tok = json.loads(token_data) if isinstance(token_data, str) else dict(token_data)
        creds = Credentials(
            token=tok.get("access_token") or tok.get("token"),
            refresh_token=tok.get("refresh_token"),
            token_uri="https://oauth2.googleapis.com/token",
            client_id=tok.get("client_id") or os.environ.get("GOOGLE_CLIENT_ID"),
            client_secret=tok.get("client_secret") or os.environ.get("GOOGLE_CLIENT_SECRET"),
            scopes=SCOPES,
        )
        updated: dict | None = None
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
            updated = {**tok, "access_token": creds.token}
        return self._fetch_with_creds(creds, max_results=max_results, query=query), updated

    def create_calendar_event(self, summary: str, starts_at_iso: str, duration_min: int = 45, location: str = "") -> str | None:
        creds = self.get_credentials(interactive=False)
        if not creds:
            return None
        from googleapiclient.discovery import build

        dt = datetime.fromisoformat(starts_at_iso.replace("Z", "+00:00")).astimezone(timezone.utc)
        end = dt + timedelta(minutes=duration_min)
        svc = build("calendar", "v3", credentials=creds)
        event = svc.events().insert(
            calendarId="primary",
            body={
                "summary": summary,
                "location": location,
                "start": {"dateTime": dt.isoformat()},
                "end": {"dateTime": end.isoformat()},
            },
        ).execute()
        return event.get("htmlLink")
