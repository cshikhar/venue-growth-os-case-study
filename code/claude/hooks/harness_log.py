"""Shared by the hooks: append one row per safeguard event to the active study's harness_log.csv.

Columns: timestamp, hook, agent, event, milestone, detail.
Events: blocked (an action was stopped), sent_back (a gate failed and the agent was sent back),
stopped (a gate failed again and the stage was recorded as Stopped), gate_passed (detail says
whether on the first try or after a send-back).

The file is written by hooks only, so the case study's numbers on the team (blocks, first-time
pass rate) are counted by code. Logging never breaks a hook: any error here is swallowed.
"""
import csv
import datetime as dt
import os
import re
from pathlib import Path

COLS = ["timestamp", "hook", "agent", "event", "milestone", "detail"]


def active_study(root):
    try:
        m = re.search(r"Active study:\s*`([^`]+)`", (root / "CLAUDE.md").read_text())
    except OSError:
        return None
    return root / m.group(1).strip().rstrip("/") if m else None


def log(hook, event, agent="", milestone="", detail="", root=None):
    try:
        root = root or Path(os.environ.get("CLAUDE_PROJECT_DIR") or ".")
        study = active_study(root)
        if study is None or not study.is_dir():
            return
        path = study / "harness_log.csv"
        new = not path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(COLS)
            w.writerow([dt.datetime.now().isoformat(timespec="seconds"), hook, agent or "main session",
                        event, milestone, re.sub(r"\s+", " ", detail)[:300]])
    except Exception:
        pass
