# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.
from __future__ import annotations

import json

from ..db import Store
from ..models import Job, Score
from ..notify import Button, Notifier, OutgoingMessage, parse_command
from ..policy import PolicyEngine


def send_morning_digest(
    items: list[tuple[Job, Score]],
    notifier: Notifier,
    limit: int = 5,
    store: Store | None = None,
) -> list[Job]:
    top = items[:limit]
    if not top:
        notifier.send(OutgoingMessage(text="Jarvis Digest: No new matches above threshold today."))
        return []
    notifier.send(OutgoingMessage(text=f"Jarvis Digest: {len(items)} matches found. Top {len(top)} below (reply 'apply 1,3' or tap buttons):"))
    shown: list[Job] = []
    for idx, (job, sc) in enumerate(top, 1):
        miss = ", ".join(sc.missing[:2]) if sc.missing else "none"
        sal = job.salary_text or "CTC undisclosed"
        card = (
            f"{idx}. [{sc.fit}/100] {job.title} — {job.company}\n"
            f"{job.location or 'India'} · {sal}\n"
            f"Why: {sc.reason}\nMissing: {miss}\n{job.url}"
        )
        notifier.send(
            OutgoingMessage(
                text=card,
                buttons=[
                    Button("Apply", f"apply:{idx}"),
                    Button("Skip", f"skip:{idx}"),
                    Button("Details", f"details:{idx}"),
                ],
            )
        )
        shown.append(job)
    if store is not None:
        store.kv_set("last_digest_job_ids", json.dumps([j.id for j in shown]))
    return shown


def load_last_digest(store: Store, profile_hash: str) -> tuple[list[Job], dict[str, Score]]:
    raw = store.kv_get("last_digest_job_ids")
    if not raw:
        return [], {}
    ids = json.loads(raw)
    jobs: list[Job] = []
    scores: dict[str, Score] = {}
    for jid in ids:
        j = store.get_job(jid)
        if j:
            jobs.append(j)
            sc = store.get_score(jid, profile_hash)
            if sc:
                scores[jid] = sc
    return jobs, scores


def handle_inbound_command(
    text: str,
    shown_jobs: list[Job],
    scores: dict[str, Score],
    store: Store,
    policy: PolicyEngine,
    notifier: Notifier,
) -> str:
    cmd = parse_command(text)
    if cmd.kind == "stop":
        store.kv_set("kill_switch", "1")
        store.log_decision("owner", "kill_switch", "global", "activated", "Owner sent STOP")
        notifier.send(OutgoingMessage(text="KILL SWITCH ACTIVATED. All automated actions halted.", priority="immediate"))
        return "killed"

    if cmd.kind == "status":
        apps = store.applications()
        real_apps = [a for a in apps if not a.get("dry_run") and a.get("status") != "dry_run"]
        sim_apps = [a for a in apps if a.get("dry_run") or a.get("status") == "dry_run"]
        pending = len(store.pending_approvals())
        msg = f"Status: {len(real_apps)} applied ({len(sim_apps)} dry-run) | {pending} pending approvals | dry_run={store.dry_run} | killed={store.killed}"
        notifier.send(OutgoingMessage(text=msg))
        return msg

    if cmd.kind == "pending":
        pa = store.pending_approvals()
        msg = f"Pending approvals ({len(pa)}): " + (", ".join(f"{a['id']}:{a['subject']}" for a in pa[:5]) or "none")
        notifier.send(OutgoingMessage(text=msg))
        return msg

    if cmd.kind == "details":
        lines = []
        for idx in cmd.indices:
            if 1 <= idx <= len(shown_jobs):
                j = shown_jobs[idx - 1]
                sc = scores.get(j.id)
                fit_line = f"{sc.fit}/100 ({sc.reason})" if sc else "unscored"
                lines.append(f"#{idx} {j.title} @ {j.company}\nFit: {fit_line}\nURL: {j.url}")
        reply = "\n\n".join(lines) or "No matching job indices."
        notifier.send(OutgoingMessage(text=reply))
        return reply

    if cmd.kind == "apply":
        results = []
        for idx in cmd.indices:
            if 1 <= idx <= len(shown_jobs):
                j = shown_jobs[idx - 1]
                sc = scores.get(j.id)
                if not sc:
                    results.append(f"#{idx} {j.company}: missing score")
                    continue
                tier = "B" if any(h in j.url.lower() for h in ("linkedin.com", "naukri.com")) else "A"
                dec = policy.check_apply(j, sc, tier=tier, owner_approved=True)
                if dec.verdict in ("allow", "dry_run"):
                    is_dry = dec.verdict == "dry_run"
                    store.create_application(
                        j.id,
                        tier,
                        "base",
                        notifier.name,
                        dry_run=is_dry,
                        status="dry_run" if is_dry else "applied",
                    )
                results.append(f"#{idx} {j.company}: {dec.verdict} ({dec.reason})")
        reply = "\n".join(results) or "No matching job indices."
        notifier.send(OutgoingMessage(text=reply))
        return reply

    if cmd.kind == "skip":
        for idx in cmd.indices:
            if 1 <= idx <= len(shown_jobs):
                j = shown_jobs[idx - 1]
                store.log_decision("owner", "skip", j.id, "skipped", f"Skipped {j.title} @ {j.company}")
        reply = f"Skipped {cmd.indices}."
        notifier.send(OutgoingMessage(text=reply))
        return reply

    from ..nl_query import answer_pipeline_query

    reply = answer_pipeline_query(cmd.raw, store)
    notifier.send(OutgoingMessage(text=reply))
    return reply
