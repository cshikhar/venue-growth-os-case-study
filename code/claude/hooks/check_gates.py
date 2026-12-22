#!/usr/bin/env python3
"""Hooks that run a stage's gate when an agent marks the stage Done in PROGRESS.md.

  check_gates.py start   SubagentStart: remember how many PROGRESS.md rows each milestone has.
  check_gates.py stop    SubagentStop: for each milestone that got a new row during the run and
                         whose latest row says Done, run its gate from the study's gates.json.
                         Counting rows, not comparing status words, means a stage that was Done,
                         reopened and marked Done again is still checked.

A failing gate sends the agent back once with the gate output (exit 2). If the same gate
still fails on a later stop, the agent is let go, a "Stopped" row goes into PROGRESS.md
(HEALTH.md turns red), and HEALTH.md is rebuilt. Loops need exits. Every pass, send-back and
stop is logged to the study's harness_log.csv.

Milestone ids match the stage numbers in the study's AGENTS.md pipeline (M1 = stage 1).
gates.json maps an id to a gate:
  {"cmd": [...]}                  command run from the study folder; exit 0 is a pass
  {"cmd": [...], "ignore": "..."} a FAIL line passes if every problem on it contains this text
  {"file": "APPROVED"}            the file must exist and not be empty
  {"ledger": true}                every ledger.csv row has actual_usd, and actual spend <= ceiling_usd
  "_overridable_checks": [...]    check ids (volume bars) that Shikhar may override; all others are fixed

Gate overrides: Shikhar proceeds below a volume bar by adding a DECISIONS.md row whose Decision
starts "Gate override: M1 A8: <reason>". A cmd gate whose only failing checks are overridable and
named in such a row for that milestone passes "with exception". Integrity checks (privacy, quotes,
counts, the answer key) and the file and ledger gates can never be overridden. Subagents can't
write override rows: require_approval.py blocks them.

Fails open on missing state (no start snapshot, no active study): the agent may finish.
"""
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from harness_log import log

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or ".")
STATE = ROOT / ".claude/state"


def active_study():
    try:
        m = re.search(r"Active study:\s*`([^`]+)`", (ROOT / "CLAUDE.md").read_text())
    except OSError:
        return None
    return ROOT / m.group(1).strip().rstrip("/") if m else None


def milestone_rows(study):
    """{'M1': ['Done', ...], ...}: statuses per milestone id, in order, from PROGRESS.md's first table."""
    path = study / "PROGRESS.md"
    if not path.exists():
        return {}
    latest, in_table = {}, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            if in_table:
                break
            continue
        in_table = True
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        m = re.match(r"(M\d+)\b", cells[1]) if len(cells) >= 4 else None
        if m:
            latest.setdefault(m.group(1), []).append(cells[2])
    return latest


def safe_id(event):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(event.get("agent_id") or ""))


def gate_overrides(study):
    """{'M1': [(date, {'A8'}, reason), ...]} from DECISIONS.md rows starting 'Gate override:'."""
    path = study / "DECISIONS.md"
    found = {}
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        m = re.match(r"Gate override:\s*(M\d+)\s+((?:A\d+[\s,]*)+):?\s*(.*)", cells[1], re.IGNORECASE)
        if m:
            checks = {c.upper() for c in re.findall(r"A\d+", m.group(2), re.IGNORECASE)}
            found.setdefault(m.group(1).upper(), []).append((cells[0], checks, m.group(3)))
    return found


def failing_checks(out):
    return {m.group(1) for m in re.finditer(r"^(A\d+)\s+(?:FAIL|NOT READY)", out, re.MULTILINE)}


def run_gate(study, gate, mid=None, overridable=(), overrides=None):
    """(passed, output). A pass covered by a gate override carries 'PASSED WITH EXCEPTION' in its output."""
    if "file" in gate:
        p = study / gate["file"]
        ok = p.exists() and bool(p.read_text().strip())
        return ok, "%s %s" % (gate["file"], "exists" if ok else "is missing or empty")
    if gate.get("ledger"):
        return ledger_gate(study)
    try:
        p = subprocess.run(gate["cmd"], cwd=str(study), capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "gate command could not run: %s" % e
    out = (p.stdout + p.stderr).strip()
    if p.returncode == 0:
        return True, out
    ignore = gate.get("ignore")
    if ignore:
        fails = [l for l in out.splitlines() if re.match(r"^A\d\s+(FAIL|NOT READY)", l)]
        def only_ignored(line):
            parts = line.split(" | ", 1)
            probs = parts[1].split("; ") if len(parts) > 1 else []
            return bool(probs) and all(ignore in pr for pr in probs)
        if fails and all(only_ignored(l) for l in fails):
            return True, out + "\n(passes: the only problem is '%s', allowed at this stage)" % ignore
    failing = failing_checks(out)
    if failing and failing <= set(overridable):
        for date, checks, reason in (overrides or {}).get(mid, []):
            if failing <= checks:
                return True, out + "\nPASSED WITH EXCEPTION: %s below its bar, gate override of %s (%s)" % (
                    ", ".join(sorted(failing)), date, reason)
    return False, out


def ledger_gate(study):
    path = study / "ledger.csv"
    rows = list(csv.DictReader(path.open(newline=""))) if path.exists() else []
    if not rows:
        return False, "ledger.csv has no runs"
    missing = [r.get("run_id") or "?" for r in rows if not (r.get("actual_usd") or "").strip()]
    if missing:
        return False, "ledger.csv rows with no actual_usd: %s" % ", ".join(missing)
    spent = sum(float(r["actual_usd"]) for r in rows)
    approved = study / "APPROVED"
    m = re.search(r"ceiling_usd:\s*([\d.]+)", approved.read_text()) if approved.exists() else None
    if not m:
        return False, "APPROVED has no ceiling_usd"
    ok = spent <= float(m.group(1))
    return ok, "actual spend $%.2f against ceiling $%s" % (spent, m.group(1))


def record_stopped(study, mid, agent):
    """Append a Stopped row to PROGRESS.md's table and rebuild HEALTH.md."""
    path = study / "PROGRESS.md"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    first = next((i for i, l in enumerate(lines) if l.startswith("|")), None)
    if first is None:
        return
    last = first
    while last + 1 < len(lines) and lines[last + 1].startswith("|"):
        last += 1
    row = ("| %s | %s: gate failed after one send-back | Stopped: %s marked it Done but its gate still fails "
           "(check_gates hook) | Shikhar decides. Rerun the gate in gates.json to see the output. |\n"
           % (dt.date.today().isoformat(), mid, agent or "an agent"))
    if not lines[last].endswith("\n"):
        lines[last] += "\n"
    lines.insert(last + 1, row)
    path.write_text("".join(lines), encoding="utf-8")
    subprocess.run([sys.executable, str(ROOT / "scripts/health.py")], cwd=str(ROOT),
                   capture_output=True, timeout=300)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    study, aid = active_study(), safe_id(event)
    if study is None or not aid:
        return 0
    snap = STATE / ("gates-%s.json" % aid)

    if mode == "start":
        STATE.mkdir(parents=True, exist_ok=True)
        rows = milestone_rows(study)
        snap.write_text(json.dumps({"start": {k: len(v) for k, v in rows.items()}, "sent_back": []}))
        return 0
    if mode != "stop" or not snap.exists():
        return 0

    state = json.loads(snap.read_text())
    try:
        gates = json.loads((study / "gates.json").read_text())
    except (OSError, ValueError):
        return 0
    now = milestone_rows(study)
    claimed = [mid for mid, sts in now.items()
               if mid in gates and sts[-1].lower().startswith("done") and len(sts) > state["start"].get(mid, 0)]
    agent = str(event.get("agent_type") or "")

    overridable = gates.get("_overridable_checks", [])
    overrides = gate_overrides(study)
    failures, give_up = [], []
    for mid in sorted(claimed, key=lambda x: int(x[1:])):
        ok, out = run_gate(study, gates[mid], mid, overridable, overrides)
        if ok:
            how = "after send-back" if mid in state["sent_back"] else "first try"
            if "PASSED WITH EXCEPTION" in out:
                how += ", with exception: " + out.rsplit("PASSED WITH EXCEPTION: ", 1)[1]
            log("check_gates", "gate_passed", agent, mid, how)
            continue
        (give_up if mid in state["sent_back"] else failures).append((mid, out))

    for mid, out in give_up:
        log("check_gates", "stopped", agent, mid, out.splitlines()[-1] if out else "")
        record_stopped(study, mid, agent)
    for mid, out in failures:
        log("check_gates", "sent_back", agent, mid, out.splitlines()[-1] if out else "")
    if failures:
        state["sent_back"] += [mid for mid, _ in failures]
        snap.write_text(json.dumps(state))
        msg = ["You marked these stages Done in PROGRESS.md, but their gates fail:"]
        for mid, out in failures:
            msg += ["", "== %s gate ==" % mid, out[-3000:]]
            failing = failing_checks(out)
            if failing and failing <= set(overridable):
                msg.append("(%s are volume bars. If you believe the bar can't be met, say so in your "
                           "hand-back and ask Shikhar for a gate override. You may not write one.)"
                           % ", ".join(sorted(failing)))
        msg += ["", "Fix the problem and rerun the gate, or add a later PROGRESS.md row for the milestone "
                "with the true status (In progress, Blocked, ...). If the gate still fails when you "
                "finish, the stage is recorded as Stopped and Shikhar decides."]
        sys.stderr.write("\n".join(msg) + "\n")
        return 2
    snap.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
