#!/usr/bin/env python3
"""Gold set: 30 reviews Shikhar tags by hand, used to test the Tagger before it tags everything.

Usage (from the study folder):
  python3 scripts/gold.py sample            draw 30 reviews into data/gold/gold_tags.csv (once, fixed seed)
  python3 scripts/gold.py score             compare the Tagger's tags in data/reviews.csv with Shikhar's

Order matters:
  1. Researcher cleans data/reviews.csv (complaint_tags still empty) and runs `sample`.
  2. Shikhar fills in the `shikhar_tags` column: "none" or tags joined by ";" (e.g. "C1;C4").
     Use DONE.md's C1-C6 definitions. Tag from the text only.
  3. The Tagger tags data/reviews.csv. It never opens data/gold/.
  4. Anyone runs `score`. Bar: at least 27 of 30 exact matches (10% disagreement, same as A5).

`sample` draws 15 reviews that contain inquiry or booking words and 15 that don't, so the set
has enough likely complaints to test against. It refuses to overwrite an existing gold file.
"""
import argparse
import csv
import math
import random
import re
import sys
from pathlib import Path

STUDY = Path(__file__).resolve().parent.parent
GOLD_COLS = ["gold_id", "business", "segment", "source", "date", "text", "shikhar_tags", "shikhar_note"]
KEY = ("business", "source", "date", "text")
PASS_SHARE = 0.9  # at least 27 of 30

# The Tagger's keyword pass uses this same list (import it, do not copy it).
KEYWORDS = [
    "reply", "replied", "respond", "response", "email", "e-mail", "inquiry", "inquiries", "enquiry",
    "inquire", "enquire", "book", "booking", "reserve", "reservation", "call back", "called",
    "phone", "voicemail", "quote", "availability", "contact", "message", "hear back", "heard back",
    "follow up", "follow-up", "followed up", "get back to", "got back to", "never heard", "ghosted",
    "no answer", "unanswered", "website", "form", "dm",
]
KEYWORD_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in KEYWORDS) + r")\b", re.IGNORECASE)


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def tags(value):
    value = (value or "").strip()
    if value.lower() == "none":
        return frozenset()
    return frozenset(t.strip().upper() for t in re.split(r"[;,\s]+", value) if t.strip())


def sample(study, n, seed):
    out = study / "data/gold/gold_tags.csv"
    if out.exists():
        print("refusing to overwrite %s (the gold set is drawn once)" % out)
        return 1
    rows = read_csv(study / "data/reviews.csv")
    if any((r.get("complaint_tags") or "").strip() for r in rows):
        print("warning: some reviews already have complaint_tags. The gold set should be drawn before tagging.")
    hit = [r for r in rows if KEYWORD_RE.search(r.get("text") or "")]
    miss = [r for r in rows if not KEYWORD_RE.search(r.get("text") or "")]
    rng = random.Random(seed)
    half = n // 2
    picked = rng.sample(hit, min(half, len(hit)))
    picked += rng.sample(miss, min(n - len(picked), len(miss)))
    rng.shuffle(picked)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=GOLD_COLS)
        w.writeheader()
        for i, r in enumerate(picked, 1):
            w.writerow({"gold_id": i, **{k: r.get(k, "") for k in ("business", "segment", "source", "date", "text")},
                        "shikhar_tags": "", "shikhar_note": ""})
    print("wrote %d reviews to %s (%d with inquiry words, seed %d)" % (len(picked), out, min(half, len(hit)), seed))
    return 0


def score(study):
    gold = read_csv(study / "data/gold/gold_tags.csv")
    blank = [g["gold_id"] for g in gold if not (g.get("shikhar_tags") or "").strip()]
    if blank:
        print("NOT READY: Shikhar has not tagged gold_id %s" % ", ".join(blank))
        return 1
    reviews = {tuple(r.get(k, "") for k in KEY): r for r in read_csv(study / "data/reviews.csv")}
    agree, rows = 0, []
    for g in gold:
        r = reviews.get(tuple(g.get(k, "") for k in KEY))
        theirs = tags(r.get("complaint_tags")) if r else None
        mine = tags(g["shikhar_tags"])
        ok = theirs == mine
        agree += ok
        if not ok:
            rows.append((g["gold_id"], ";".join(sorted(mine)) or "none",
                         "MISSING ROW" if r is None else (";".join(sorted(theirs)) or "none"),
                         (g["text"] or "")[:90]))
    total = len(gold)
    for gid, mine, theirs, text in rows:
        print("  gold %-3s shikhar=%-8s tagger=%-12s %s" % (gid, mine, theirs, text))
    bar = math.ceil(total * PASS_SHARE - 1e-9)
    ok = total > 0 and agree >= bar
    print("%s: %d of %d agree (bar %d)" % ("PASS" if ok else "FAIL", agree, total, bar))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sample", "score"])
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--study")
    a = ap.parse_args()
    study = Path(a.study).resolve() if a.study else STUDY
    return sample(study, a.n, a.seed) if a.cmd == "sample" else score(study)


if __name__ == "__main__":
    sys.exit(main())
