#!/usr/bin/env python3
"""PreToolUse hook: paid scraper calls need an APPROVED file that only Shikhar writes.

Blocks (exit 2, reason on stderr):
1. Bash commands that look like a paid scraper call (apify, outscraper, scripts/scrape_*)
   unless the active study folder has a non-empty APPROVED file, ledger.csv has a pending
   row (an estimate, no actual yet) for a run in APPROVED's approved_runs, and what the
   ledger commits (actual cost, or the estimate where no actual is logged) fits under
   APPROVED's ceiling_usd. Known gap: two calls made before the first actual is logged
   both count as the one estimate.
2. Any attempt by an agent to create, edit, move or delete an APPROVED file.
3. Any subagent writing a "Gate override:" line (in a file edit or a terminal command).
   Overrides let a stage proceed below a volume bar, so only Shikhar writes them, from the
   main session. Subagent events carry agent_id; main-session events don't.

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

from harness_log import log

PAID = re.compile(r"apify|outscraper|scripts/scrape_\w*", re.IGNORECASE)
TOUCHES_APPROVED = re.compile(r"\bAPPROVED\b")
GATE_OVERRIDE = re.compile(r"gate\s+override\s*:", re.IGNORECASE)


AGENT = ""  # set in main() from the event, for the harness log


def block(msg):
    log("require_approval", "blocked", agent=AGENT, detail=msg)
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


def money(value):
    try:
        return float(str(value).replace("$", "").strip())
    except ValueError:
        return None


def ledger(path):
    """(committed_usd, pending_rows, problems).

    committed counts each row's actual_usd, or its estimated_usd while no actual is logged,
    so a run whose cost was never written down still counts against the ceiling.
    pending rows have an estimate and no actual yet: runs that are about to happen.
    """
    if not path.exists():
        return 0.0, [], []
    committed, pending, problems = 0.0, [], []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            rid = (row.get("run_id") or "").strip() or "?"
            actual = (row.get("actual_usd") or "").strip()
            if actual:
                value = money(actual)
                if value is None:
                    problems.append("run %s has an unreadable actual_usd" % rid)
                    continue
                committed += value
                continue
            est = money(row.get("estimated_usd") or "")
            if est is None:
                problems.append("run %s has no actual_usd and no readable estimated_usd" % rid)
                continue
            committed += est
            pending.append(rid)
    return committed, pending, problems


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return  # not our business; never break the tool on bad input
    global AGENT
    AGENT = str(event.get("agent_type") or "")
    tool = event.get("tool_name", "")
    inp = event.get("tool_input", {}) or {}
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")

    if event.get("agent_id") and GATE_OVERRIDE.search(json.dumps(inp)):
        block("only Shikhar writes gate overrides. Say in your hand-back which check is below its "
              "bar and why, and ask Shikhar to decide.")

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
    committed, pending, problems = ledger(study / "ledger.csv")
    if problems:
        block("ledger.csv can't be read safely: %s. Fix the row (an estimate before a run, "
              "the actual after it), then retry." % "; ".join(problems))
    approved_runs = [r.strip() for r in re.split(r"[,\s]+", fields.get("approved_runs", "")) if r.strip()]
    usable = [r for r in pending if not approved_runs or r in approved_runs]
    if not usable:
        block("no pending run in ledger.csv%s. Before each paid call, add a ledger row with run_id "
              "and estimated_usd and leave actual_usd empty. After the run, fill in actual_usd. If a "
              "planned run is dropped, set its actual_usd to 0."
              % (" for an approved run (%s)" % ", ".join(approved_runs) if approved_runs else ""))
    if committed > ceiling:
        block("ledger.csv commits $%.2f (actual cost, or the estimate where no actual is logged yet), "
              "which is over the approved ceiling of $%.2f. Stop and ask Shikhar." % (committed, ceiling))


if __name__ == "__main__":
    main()
