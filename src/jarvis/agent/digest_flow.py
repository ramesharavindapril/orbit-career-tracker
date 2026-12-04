from __future__ import annotations

from ..db import Store
from ..models import Job, Score
from ..notify import Button, Notifier, OutgoingMessage, parse_command
from ..policy import PolicyEngine


def send_morning_digest(items: list[tuple[Job, Score]], notifier: Notifier, limit: int = 5) -> list[Job]:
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
    return shown


def handle_inbound_command(text: str, shown_jobs: list[Job], scores: dict[str, Score], store: Store, policy: PolicyEngine, notifier: Notifier) -> str:
    cmd = parse_command(text)
    if cmd.kind == "stop":
        store.kv_set("kill_switch", "1")
        store.log_decision("owner", "kill_switch", "global", "activated", "Owner sent STOP")
        notifier.send(OutgoingMessage(text="KILL SWITCH ACTIVATED. All automated actions halted.", priority="immediate"))
        return "killed"

    if cmd.kind == "status":
        apps = store.applications()
        pending = len(store.pending_approvals())
        msg = f"Status: {len(apps)} applications | {pending} pending approvals | dry_run={store.dry_run} | killed={store.killed}"
        notifier.send(OutgoingMessage(text=msg))
        return msg

    if cmd.kind == "pending":
        pa = store.pending_approvals()
        msg = f"Pending approvals ({len(pa)}): " + (", ".join(f"{a['id']}:{a['subject']}" for a in pa[:5]) or "none")
        notifier.send(OutgoingMessage(text=msg))
        return msg

    if cmd.kind == "apply":
        results = []
        for idx in cmd.indices:
            if 1 <= idx <= len(shown_jobs):
                j = shown_jobs[idx - 1]
                sc = scores[j.id]
                tier = "B" if any(h in j.url.lower() for h in ("linkedin.com", "naukri.com")) else "A"
                dec = policy.check_apply(j, sc, tier=tier)
                if dec.verdict in ("allow", "dry_run"):
                    store.create_application(j.id, tier, "base", notifier.name, dry_run=(dec.verdict == "dry_run"))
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

    notifier.send(OutgoingMessage(text="Commands: status, pending, apply 1,3, skip 2, STOP"))
    return "help"
