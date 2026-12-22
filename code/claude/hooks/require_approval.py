#!/usr/bin/env python3
"""PreToolUse hook: paid scraper calls need an APPROVED file that only Shikhar writes.

Blocks (exit 2, reason on stderr):
1. Bash commands that look like a paid scraper call (apify, outscraper, scripts/scrape_*)
   unless the active study folder has a non-empty APPROVED file, and the spend in
   that study's ledger.csv is still under the APPROVED ceiling_usd.
2. Any attempt by an agent to create, edit, move or delete an APPROVED file.

The active study is read from the "Active study:" line in the root CLAUDE.md.
This is a guardrail, not a sandbox: it matches command text, so keep every paid
call in a scripts/scrape_*.py file or a command that names the service.
"""
import csv
import json
import os
import re
import sys
from pathlib import Path

PAID = re.compile(r"apify|outscraper|scripts/scrape_\w*", re.IGNORECASE)
TOUCHES_APPROVED = re.compile(r"\bAPPROVED\b")


def block(msg):
    sys.stderr.write("BLOCKED by .claude/hooks/require_approval.py: " + msg + "\n")
    sys.exit(2)


def active_study(root):
    try:
        text = (root / "CLAUDE.md").read_text()
    except OSError:
        return None
    m = re.search(r"Active study:\s*`([^`]+)`", text)
    return root / m.group(1).strip().rstrip("/") if m else None


def parse_approved(path):
    fields = {}
    for line in path.read_text().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return fields


def ledger_spend(path):
    if not path.exists():
        return 0.0
    total = 0.0
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            try:
                total += float(row.get("actual_usd") or 0)
            except ValueError:
                pass
    return total


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return  # not our business; never break the tool on bad input
    tool = event.get("tool_name", "")
    inp = event.get("tool_input", {}) or {}
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")

    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        target = inp.get("file_path") or inp.get("notebook_path") or ""
        if Path(target).name == "APPROVED":
            block("only Shikhar creates or edits APPROVED files. Stop and ask Shikhar.")
        return

    if tool != "Bash":
        return
    cmd = inp.get("command", "")

    if TOUCHES_APPROVED.search(cmd):
        block("commands that mention APPROVED are reserved for Shikhar. "
              "To read it, use the Read tool. Do not create, edit, move or delete it.")

    if not PAID.search(cmd):
        return

    study = active_study(root)
    if study is None:
        block("paid scraper call, but no 'Active study:' line found in CLAUDE.md.")
    approved = study / "APPROVED"
    if not approved.exists() or not approved.read_text().strip():
        block("paid scraper call with no approval. %s does not exist. Write the plan "
              "with costs in PROGRESS.md, stop, and ask Shikhar to approve it." % approved)

    fields = parse_approved(approved)
    try:
        ceiling = float(fields.get("ceiling_usd", ""))
    except ValueError:
        block("APPROVED has no valid 'ceiling_usd:' line. Ask Shikhar to add one.")
    spent = ledger_spend(study / "ledger.csv")
    if spent >= ceiling:
        block("ledger.csv shows $%.2f spent, which reaches the approved ceiling of $%.2f. "
              "Stop and ask Shikhar." % (spent, ceiling))


if __name__ == "__main__":
    main()
