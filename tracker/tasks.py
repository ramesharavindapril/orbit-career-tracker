"""Tiny CLI for the tracker.

  python tracker/tasks.py list [--phase N] [--status S]
  python tracker/tasks.py set <key> <todo|doing|blocked|done> [note]
  python tracker/tasks.py summary
"""
import json
import pathlib
import sys

F = pathlib.Path(__file__).parent / "tasks.json"
STATUSES = ("todo", "doing", "blocked", "done")


def load():
    return json.loads(F.read_text())


def save(d):
    F.write_text(json.dumps(d, indent=2))


def main(argv):
    d = load()
    cmd = argv[1] if len(argv) > 1 else "summary"
    if cmd == "set":
        key, status = argv[2], argv[3]
        assert status in STATUSES, f"status must be one of {STATUSES}"
        note = " ".join(argv[4:])
        for t in d["tasks"]:
            if t["key"] == key:
                t["status"] = status
                if note:
                    t["notes"] = note
                save(d)
                print(f'{t["id"]} {key} -> {status}')
                return
        raise SystemExit(f"unknown task key: {key}")
    if cmd == "list":
        phase = None
        status = None
        if "--phase" in argv:
            phase = int(argv[argv.index("--phase") + 1])
        if "--status" in argv:
            status = argv[argv.index("--status") + 1]
        for t in d["tasks"]:
            if (phase is None or t["phase"] == phase) and (status is None or t["status"] == status):
                print(f'{t["id"]} [{t["status"]:7}] P{t["phase"]} {t["key"]:18} {t["title"]}')
        return
    total = len(d["tasks"])
    by = {s: sum(1 for t in d["tasks"] if t["status"] == s) for s in STATUSES}
    print(f"total={total} " + " ".join(f"{k}={v}" for k, v in by.items()))
    for p, name in d["phases"].items():
        ts = [t for t in d["tasks"] if str(t["phase"]) == str(p)]
        done = sum(1 for t in ts if t["status"] == "done")
        print(f"  {name}: {done}/{len(ts)}")


if __name__ == "__main__":
    main(sys.argv)
