#!/usr/bin/env python3
"""Idempotently prepend proprietary copyright header to Orbit Python source files."""
from __future__ import annotations

import pathlib

HEADER = "# Copyright (c) 2026 Ramesh Aravind V (Orbit). All rights reserved.\n"
ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "jarvis"


def main() -> int:
    changed = 0
    for p in sorted(ROOT.rglob("*.py")):
        txt = p.read_text(encoding="utf-8")
        if txt.startswith(HEADER):
            continue
        if txt.startswith("# Copyright"):
            continue
        p.write_text(HEADER + txt, encoding="utf-8")
        changed += 1
    print(f"Updated {changed} file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
