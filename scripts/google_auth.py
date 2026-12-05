"""Run one-time Google OAuth browser consent to create secrets/token.json.

  .venv/bin/python scripts/google_auth.py
"""
from __future__ import annotations

import pathlib

from jarvis.gmail import GmailClient

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main() -> None:
    client = GmailClient(
        credentials_path=str(ROOT / "secrets" / "credentials.json"),
        token_path=str(ROOT / "secrets" / "token.json"),
    )
    if not client.configured():
        raise SystemExit("Missing secrets/credentials.json")
    creds = client.get_credentials(interactive=True)
    if not creds:
        raise SystemExit("OAuth failed")
    msgs = client.fetch_recent_messages(max_results=3)
    print(f"Google OAuth OK! Token saved to secrets/token.json. Sample recent inbox messages: {len(msgs)}")


if __name__ == "__main__":
    main()
