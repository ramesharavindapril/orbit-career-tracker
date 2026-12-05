# Jarvis — personal job-hunt agent

Human-in-the-loop job-hunt agent with a dashboard, reachable on Telegram/WhatsApp.
Policy is enforced in code (outside the model); the facts sheet is the only source of truth about the owner.

- Design: [docs/DESIGN.md](docs/DESIGN.md)
- Inputs needed from the owner: [docs/INPUTS_NEEDED.md](docs/INPUTS_NEEDED.md)
- Progress board: `python tracker/serve.py` then open http://127.0.0.1:8777 (Linear-style kanban, drag to change status)
- CLI: `python tracker/tasks.py summary | list | set <key> <status>`

## Quick start
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"      # installs the `jarvis` package (required for uvicorn)
.venv/bin/pytest                        # 16 tests
.venv/bin/uvicorn jarvis.api.app:app --reload    # dashboard at http://127.0.0.1:8000
```
Real personal facts live in `config/facts.local.yaml` (git-ignored; copy from `config/facts.example.yaml`).
Dry-run is ON by default; nothing is sent or submitted until you turn it off in Settings.
