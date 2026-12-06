# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler


def build_scheduler(digest_fn, poll_fn=None, nudge_fn=None) -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone="Asia/Kolkata")
    sched.add_job(digest_fn, "cron", hour=7, minute=30, id="morning_digest")
    if poll_fn:
        sched.add_job(poll_fn, "interval", minutes=15, id="gmail_poll")
    if nudge_fn:
        sched.add_job(nudge_fn, "cron", hour=10, minute=0, id="followup_nudges")
    return sched
