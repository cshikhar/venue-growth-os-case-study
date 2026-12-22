#!/usr/bin/env python3
"""Hooks that keep health/notes.md current.

  require_notes.py start   SubagentStart: record when the agent started.
  require_notes.py stop    SubagentStop: a study agent (health/config.json
                           "notes_required_from") that did not rewrite health/notes.md
                           during its run is sent back once to do it (exit 2).

Fails open: if the event doesn't say which agent ran or when it started, the agent
is allowed to finish. The field names each event carries are logged (names only, no
values) to .claude/state/hook-fields.log so the setup can be checked against reality.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or ".")
STATE = ROOT / ".claude/state"
NOTES = ROOT / "health/notes.md"
TYPE_FIELDS = ("agent_type", "subagent_type", "agent_name")


def log_fields(mode, event):
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "hook-fields.log").open("a") as f:
        f.write("%s %s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), mode, sorted(event)))


def stamp_path(event):
    agent_id = re.sub(r"[^A-Za-z0-9_-]", "", str(event.get("agent_id") or ""))
    return STATE / ("start-%s" % agent_id) if agent_id else None


def started_at(event):
    p = stamp_path(event)
    if p and p.exists():
        return float(p.read_text().strip() or 0)
    transcript = event.get("agent_transcript_path")
    if transcript and Path(transcript).exists():
        st = Path(transcript).stat()
        return getattr(st, "st_birthtime", st.st_ctime)
    return None


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    log_fields(mode, event)

    if mode == "start":
        p = stamp_path(event)
        if p:
            p.write_text(str(time.time()))
        return 0

    if mode != "stop" or event.get("stop_hook_active"):
        return 0  # sent back once already: let it finish (loops need exits)
    agent = next((str(event[k]) for k in TYPE_FIELDS if event.get(k)), "")
    try:
        required = json.loads((ROOT / "health/config.json").read_text())["notes_required_from"]
    except (OSError, ValueError, KeyError):
        return 0
    if agent not in required:
        return 0
    start = started_at(event)
    if start is None:
        return 0
    if NOTES.exists() and NOTES.stat().st_mtime >= start:
        p = stamp_path(event)
        if p and p.exists():
            p.unlink()
        return 0
    sys.stderr.write(
        "Before you finish: rewrite health/notes.md in full. Set 'Updated: <today> by %s', then write "
        "the three sections 'Health note' (one line on how the project is going and why), 'Next steps' "
        "and 'Watch out'. Judgement only, no numbers: scripts/health.py computes those.\n" % agent)
    return 2


if __name__ == "__main__":
    sys.exit(main())
