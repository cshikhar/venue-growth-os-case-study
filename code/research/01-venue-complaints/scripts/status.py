#!/usr/bin/env python3
"""Study 01 status for HEALTH.md: pipeline stages, metrics and rule signals.

Called by scripts/health.py at the repo root. Reads files only, changes nothing.
Each study has its own status.py with the same status(study_dir) function, so the
project page can grow study by study without changing health.py.
"""
import csv
import re
import subprocess
import sys
from pathlib import Path

STUDY = Path(__file__).resolve().parent.parent
J1_BAR = 60  # DONE.md J1: on-topic complaint reviews needed for a strong read


def _rows(path):
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _run(script, *args):
    p = subprocess.run([sys.executable, str(STUDY / "scripts" / script), *args],
                       capture_output=True, text=True, cwd=str(STUDY), timeout=120)
    return p.stdout


def _checks():
    """{'A1': 'PASS', ...} from check.py."""
    out = _run("check.py")
    return dict(re.findall(r"^(A\d)\s+(PASS|FAIL|NOT READY)", out, re.MULTILINE))


def _gold():
    """(state, text): state is None, 'PASS', 'FAIL' or 'NOT READY'."""
    if not (STUDY / "data/gold/gold_tags.csv").exists():
        return None, "not drawn yet"
    out = _run("gold.py", "score")
    m = re.search(r"^(PASS|FAIL): (\d+) of (\d+)", out, re.MULTILINE)
    if m:
        return m.group(1), "%s of %s agree" % (m.group(2), m.group(3))
    return "NOT READY", "waiting for Shikhar's tags" if "NOT READY" in out else "not scored"


def _ceiling():
    """Approved spending ceiling in USD, or None if there is no sign-off file."""
    path = STUDY / "APPROVED"
    if not path.exists():
        return None
    m = re.search(r"ceiling_usd:\s*([\d.]+)", path.read_text())
    return float(m.group(1)) if m else None


def _exceptions():
    """['M1 A8 (2026-12-23): reason', ...] from DECISIONS.md rows starting 'Gate override:'."""
    path = STUDY / "DECISIONS.md"
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            m = re.match(r"Gate override:\s*(M\d+\s+(?:A\d+[\s,]*)+):?\s*(.*)", cells[1], re.IGNORECASE) if len(cells) > 1 else None
            if m:
                out.append("%s (%s): %s" % (m.group(1).strip(), cells[0], m.group(2)))
    return out


def _spent():
    total = 0.0
    for r in _rows(STUDY / "ledger.csv"):
        try:
            total += float(r.get("actual_usd") or 0)
        except ValueError:
            pass
    return total


def status(progress):
    """progress: {milestone_id: latest status string} from PROGRESS.md (parsed by health.py)."""
    checks = _checks()
    gold_state, gold_text = _gold()
    businesses = _rows(STUDY / "data/businesses.csv")
    reviews = _rows(STUDY / "data/reviews.csv")
    tagged = [r for r in reviews if (r.get("complaint_tags") or "").strip()]
    on_topic = [r for r in tagged if (r.get("complaint_tags") or "").strip().lower() != "none"]
    raw = [p for p in (STUDY / "data/raw").glob("*") if p.is_file()] if (STUDY / "data/raw").exists() else []
    ceiling, spent = _ceiling(), _spent()
    exceptions = _exceptions()
    plan_status = progress.get("M2", "")

    def stage(name, done, waiting=False, hold=False, detail=""):
        state = "done" if done else ("on hold" if hold else ("waiting" if waiting else "not started"))
        return {"name": name, "state": state, "detail": detail}

    stages = [
        stage("Business list", checks.get("A1") == "PASS" and (checks.get("A8") == "PASS" or any(e.startswith("M1") for e in exceptions)),
              waiting=checks.get("A1") == "PASS",
              detail="A1 %s · A8 %s%s" % (checks.get("A1", "?"), checks.get("A8", "?"),
                                          " (exception)" if any(e.startswith("M1") for e in exceptions) else "")),
        stage("Scraper plan", ceiling is not None, waiting=bool(plan_status), hold=plan_status.lower().startswith("on hold"),
              detail="signed off" if ceiling is not None else (plan_status or "not written")),
        stage("Scrape", bool(raw) and spent > 0, detail="%d raw files" % len(raw)),
        stage("Clean", bool(reviews), detail="%d reviews" % len(reviews)),
        stage("Gold set (you tag 30)", gold_state in ("PASS", "FAIL"), waiting=gold_state == "NOT READY", detail=gold_text),
        stage("Tag", bool(reviews) and len(tagged) == len(reviews) and gold_state == "PASS",
              detail="%d of %d tagged" % (len(tagged), len(reviews))),
        stage("Reddit", (STUDY / "data/reddit.md").exists()),
        stage("Write-up", (STUDY / "complaints.md").exists() and all(checks.get(c) == "PASS" for c in ("A1", "A2", "A3", "A4", "A6"))),
        stage("Verify", (STUDY / "VERIFICATION.md").exists()),
    ]

    metrics = [
        ("Businesses", str(len(businesses)), "need 100, at least 15 per segment"),
        ("Reviews collected", str(len(reviews)), ""),
        ("On-topic complaint reviews", "%d / %d" % (len(on_topic), J1_BAR), "below %d means a weak signal (J1)" % J1_BAR),
        ("Gold agreement", gold_text, "bar 27 of 30 (A7)"),
        ("Spend", "$%.2f" % spent + (" of $%.2f ceiling" % ceiling if ceiling is not None else ""),
         "no spending signed off" if ceiling is None else ""),
        ("Exceptions", "; ".join(exceptions) or "none", "stages that proceeded below a volume bar, by Shikhar's gate override"),
        ("Checks", " · ".join("%s %s" % (k, v) for k, v in sorted(checks.items())), "scripts/check.py"),
    ]

    red, yellow = [], []
    if checks.get("A1") == "FAIL":
        red.append("check A1 is failing")
    if gold_state == "FAIL":
        red.append("Tagger is below the gold bar (%s)" % gold_text)
    verification = STUDY / "VERIFICATION.md"
    if verification.exists() and re.search(r"\bFAIL\b", verification.read_text()):
        red.append("VERIFICATION.md has a FAIL")
    if ceiling is not None and spent >= ceiling:
        red.append("spend $%.2f has reached the $%.2f ceiling" % (spent, ceiling))
    elif ceiling is not None and spent > 0.8 * ceiling:
        yellow.append("spend is over 80%% of the ceiling ($%.2f of $%.2f)" % (spent, ceiling))

    return {"name": "Study 01: venue complaints", "path": "research/01-venue-complaints/",
            "stages": stages, "metrics": metrics, "red": red, "yellow": yellow}


if __name__ == "__main__":
    import json
    print(json.dumps(status({}), indent=2))
