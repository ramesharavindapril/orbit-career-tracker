# Inputs needed from you (cannot be automated)

| # | Input | Used for | How to provide |
| - | ----- | -------- | -------------- |
| 1 | `ANTHROPIC_API_KEY` and/or `GEMINI_API_KEY` | LLM scoring, triage, drafting | Put in local `.env` (git-ignored) |
| 2 | Telegram bot token + your chat id | Mobile channel (tested first) | Create bot via @BotFather, put `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` in `.env` |
| 3 | Meta WhatsApp Cloud API credentials (`WA_TOKEN`, `WA_PHONE_ID`, `WA_VERIFY_TOKEN`, `WA_APP_SECRET`) + approved digest template | WhatsApp channel | Meta developer console; optional until you want WhatsApp |
| 4 | Google OAuth client (`credentials.json`) with Gmail + Calendar scopes | Alerts, triage, interviews | Google Cloud Console; place in `secrets/` (git-ignored) |
| 5 | Exact CTC numbers and call availability | Facts sheet | Edit `config/facts.local.yaml` (git-ignored) |
| 6 | Base resume as text/markdown | Tailoring and honesty check | `config/resume.base.md` (a sanitized copy is generated from your PDF) |
| 7 | LoopCV free API key (optional) | Bake-off source | `.env` `LOOPCV_API_KEY` |
| 8 | ngrok/Cloudflare tunnel (when testing webhooks) | WhatsApp/Telegram webhooks | Run tunnel, set `PUBLIC_BASE_URL` |
