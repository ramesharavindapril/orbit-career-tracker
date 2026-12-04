"""Mirror tracker/tasks.json to GitHub: milestones per phase, labels, one issue per task.

Idempotent: tasks that already have an `issue` URL are skipped (closed if status == done).
Requires `gh` authenticated with repo scope.   python tracker/sync_github.py <owner/repo>
"""
import json
import pathlib
import subprocess
import sys

F = pathlib.Path(__file__).parent / "tasks.json"
repo = sys.argv[1]


def gh(*args, check=True):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"gh {' '.join(args)} failed: {r.stderr}")
    return r.stdout.strip()


d = json.loads(F.read_text())

existing = json.loads(gh("api", f"repos/{repo}/milestones?state=all&per_page=100") or "[]")
ms = {m["title"]: m["number"] for m in existing}
for name in d["phases"].values():
    if name not in ms:
        out = gh("api", f"repos/{repo}/milestones", "-f", f"title={name}")
        ms[name] = json.loads(out)["number"]

for label, color in (("P0", "d73a4a"), ("P1", "fbca04"), ("P2", "cfd3d7"), ("needs-input", "a78bfa"), ("jarvis", "22d3ee")):
    gh("label", "create", label, "--repo", repo, "--color", color, "--force", check=False)

for t in d["tasks"]:
    if t.get("issue"):
        continue
    body = (
        f"**{t['id']}** · {t['phase_name']} · epic: {t['epic']}\n\n"
        f"Task key: `{t['key']}`. See docs/DESIGN.md for the full design.\n"
    )
    if t["blocked_on"]:
        body += f"\n⚠ Needs owner input: **{t['blocked_on']}** (see docs/INPUTS_NEEDED.md)\n"
    labels = ["jarvis", t["priority"]] + (["needs-input"] if t["blocked_on"] else [])
    args = ["issue", "create", "--repo", repo, "--title", f"[{t['id']}] {t['title']}", "--body", body,
            "--milestone", t["phase_name"]]
    for lb in labels:
        args += ["--label", lb]
    url = gh(*args)
    t["issue"] = url
    F.write_text(json.dumps(d, indent=2))
    print(t["id"], url, flush=True)

# close done tasks
for t in d["tasks"]:
    if t["status"] == "done" and t.get("issue"):
        num = t["issue"].rstrip("/").split("/")[-1]
        gh("issue", "close", num, "--repo", repo, check=False)
print("sync complete")
