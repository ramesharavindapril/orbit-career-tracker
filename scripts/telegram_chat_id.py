"""Find your Telegram chat id using the token in .env, and save it as TELEGRAM_CHAT_ID.

  .venv/bin/python scripts/telegram_chat_id.py

Send your bot any message first (e.g. "hi"), otherwise Telegram returns no updates.
The token is never printed.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

import httpx
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
load_dotenv(ENV)

token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip().strip("<>")
if token.lower().startswith("bot"):
    token = token[3:]
if not token:
    sys.exit("TELEGRAM_BOT_TOKEN is empty in .env")
if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", token):
    sys.exit("TELEGRAM_BOT_TOKEN does not look like <digits>:<35 chars>. Re-copy it from BotFather (no quotes/spaces).")

base = f"https://api.telegram.org/bot{token}"
me = httpx.get(f"{base}/getMe", timeout=15.0)
if me.status_code != 200:
    sys.exit(f"getMe failed: HTTP {me.status_code} {me.json().get('description', '')} (token invalid or revoked)")
username = me.json()["result"]["username"]
print(f"Token OK. Bot: @{username}")

r = httpx.get(f"{base}/getUpdates", timeout=15.0)
r.raise_for_status()
chats: dict[int, str] = {}
for u in r.json().get("result", []):
    msg = u.get("message") or u.get("channel_post") or (u.get("callback_query") or {}).get("message")
    if msg and "chat" in msg:
        c = msg["chat"]
        chats[c["id"]] = c.get("first_name") or c.get("title") or c.get("username") or "?"

if not chats:
    sys.exit(f"No messages yet. Open https://t.me/{username}, press Start, send 'hi', then re-run this script.")

chat_id = next(iter(chats))
print("Chats found:", {k: v for k, v in chats.items()})
text = ENV.read_text()
if re.search(r"^TELEGRAM_CHAT_ID=.*$", text, re.M):
    text = re.sub(r"^TELEGRAM_CHAT_ID=.*$", f"TELEGRAM_CHAT_ID={chat_id}", text, flags=re.M)
else:
    text += f"\nTELEGRAM_CHAT_ID={chat_id}\n"
ENV.write_text(text)
print(f"Saved TELEGRAM_CHAT_ID={chat_id} to .env")
