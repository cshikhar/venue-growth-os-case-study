#!/usr/bin/env python3
"""Deterministic checks for DONE.md A1, A2, A3, A4, A6 and A8.

Same input, same answer, every run. A5 and J1-J5 need judgement and stay with the Verifier.

Usage (from the study folder):
  python3 scripts/check.py                  run every check
  python3 scripts/check.py A1 A8            run some checks
  python3 scripts/check.py counts           print the counts block for complaints.md
  python3 scripts/check.py counts --as-of 2026-12-21

Exit code 0 only when every check that ran printed PASS.
A PASS here is evidence, not a verdict: only the Verifier marks DONE.md.

Conventions this script relies on (also in agents/researcher.md):
- data/reviews.csv: date is YYYY-MM-DD. complaint_tags is "none" or tags joined by ";" (e.g. "C1;C4").
- complaints.md carries the counts block between <!-- counts:start as_of=YYYY-MM-DD --> and
  <!-- counts:end -->, pasted unedited from `check.py counts`.
- data/businesses.csv: inquiry_channel is one of CHANNELS below, judged as the main way a customer
  is told to get in touch. inquiry_tool is a tool that captures or answers open inquiries
  (Tripleseat, Perfect Venue, OpenTable private dining, HoneyBook); booking_system takes bookings but
  doesn't handle open questions (FareHarbor, Peek, Bookeo). The inquiry_tool column names the tool for
  either, and is empty otherwise. "no inquiry tool" (H1) excludes booking_system, which is its own row. channel_evidence_url is the page the judgement came from. Reviews join to
  businesses on the business name. independent is yes or no (no for chains, franchises and hotel
  restaurants); the H1/H2 rates count independent businesses only.
- Review quotes in complaints.md sit inside double quotes ("..." or “...”), copied as one
  unbroken span: no ellipses, no edits.
"""
import argparse
import csv
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

STUDY = Path(__file__).resolve().parent.parent
SEGMENTS = ["private_dining", "event_venue", "tour_operator", "small_experience"]
SOURCES = ["google", "tripadvisor", "yelp"]
TAGS = ["C1", "C2", "C3", "C4", "C5", "C6"]
REVIEW_COLS = ["business", "segment", "source", "rating", "date", "text", "complaint_tags"]
BUSINESS_COLS = ["business", "segment", "city", "source_url"]
CHANNEL_COLS = ["inquiry_channel", "inquiry_tool", "channel_evidence_url", "independent"]
CHANNELS = ["inquiry_tool", "booking_system", "form_or_email", "instagram_first", "phone_only"]
NAMED = ("inquiry_tool", "booking_system")  # channels whose tool name goes in the inquiry_tool column
MIN_INSTAGRAM_FIRST = 30  # DONE.md A8
MIN_GROUP_BUSINESSES, MIN_GROUP_REVIEWS = 20, 300  # DONE.md H1/H2: below this, "not enough evidence"

# Reviewer data that must never appear anywhere in data/.
REVIEWER_KEY = re.compile(
    r"^(author\w*|reviewer\w*|user_?name|username|user_?url|profile\w*|contributor\w*|name_of_reviewer)$",
    re.IGNORECASE)
REVIEWER_URL = re.compile(
    r"google\.[a-z.]+/maps/contrib|tripadvisor\.[a-z.]+/Profile/|yelp\.[a-z.]+/user_details", re.IGNORECASE)
QUOTE = re.compile(r"“([^”]+)”|\"([^\"\n]+)\"")
BLOCK = re.compile(r"<!-- counts:start as_of=(\d{4}-\d{2}-\d{2}) -->(.*?)<!-- counts:end -->", re.DOTALL)

results = []


def report(check, ok, detail):
    status = "PASS" if ok is True else ("NOT READY" if ok is None else "FAIL")
    results.append(status)
    print("%-3s %-9s %s" % (check, status, detail))


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames or [], list(reader)


def parse_tags(value):
    value = (value or "").strip()
    if value.lower() == "none":
        return set()
    return {t.strip().upper() for t in re.split(r"[;,\s]+", value) if t.strip()}


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def minus_24_months(d):
    try:
        return d.replace(year=d.year - 2)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year - 2, day=28)


# ---------------------------------------------------------------- A1
def check_a1(study):
    path = study / "data/businesses.csv"
    if not path.exists():
        return report("A1", None, "data/businesses.csv does not exist")
    cols, rows = read_csv(path)
    problems = ["missing column " + c for c in BUSINESS_COLS if c not in cols]
    for i, r in enumerate(rows, start=2):
        for c in BUSINESS_COLS:
            if c in cols and not (r.get(c) or "").strip():
                problems.append("row %d: empty %s" % (i, c))
        if "province" in cols and (r.get("province") or "").strip() != "BC":
            problems.append("row %d: province is %r, not BC" % (i, r.get("province")))
        if (r.get("segment") or "") not in SEGMENTS:
            problems.append("row %d: unknown segment %r" % (i, r.get("segment")))
    seg = Counter(r.get("segment") for r in rows)
    if len(rows) < 100:
        problems.append("only %d businesses, need 100" % len(rows))
    for s in SEGMENTS:
        if seg[s] < 15:
            problems.append("segment %s has %d, need 15" % (s, seg[s]))
    detail = "%d businesses; %s" % (len(rows), ", ".join("%s %d" % (s, seg[s]) for s in SEGMENTS))
    report("A1", not problems, detail + ("" if not problems else " | " + "; ".join(problems[:10])))


# ---------------------------------------------------------------- A8
def check_a8(study):
    path = study / "data/businesses.csv"
    if not path.exists():
        return report("A8", None, "data/businesses.csv does not exist")
    cols, rows = read_csv(path)
    problems = ["missing column " + c for c in CHANNEL_COLS if c not in cols]
    if problems:
        return report("A8", False, "inquiry channels not recorded | " + "; ".join(problems))
    for i, r in enumerate(rows, start=2):
        ch = (r.get("inquiry_channel") or "").strip()
        tool = (r.get("inquiry_tool") or "").strip()
        if ch not in CHANNELS:
            problems.append("row %d: inquiry_channel %r is not one of %s" % (i, ch, "/".join(CHANNELS)))
        if ch in NAMED and not tool:
            problems.append("row %d: inquiry_tool is empty" % i)
        if ch not in NAMED and tool:
            problems.append("row %d: inquiry_tool set but channel is %s" % (i, ch))
        if not re.match(r"https?://", (r.get("channel_evidence_url") or "").strip()):
            problems.append("row %d: no channel_evidence_url" % i)
        if (r.get("independent") or "").strip().lower() not in ("yes", "no"):
            problems.append("row %d: independent is not yes or no" % i)
    by = Counter((r.get("inquiry_channel") or "").strip() for r in rows)
    if by["instagram_first"] < MIN_INSTAGRAM_FIRST:
        problems.append("only %d instagram_first businesses, need %d" % (by["instagram_first"], MIN_INSTAGRAM_FIRST))
    detail = "%d businesses; %s" % (len(rows), ", ".join("%s %d" % (c, by[c]) for c in CHANNELS))
    report("A8", not problems, detail + ("" if not problems else " | " + "; ".join(problems[:10])))


# ---------------------------------------------------------------- A2
def scan_reviewer_data(data_dir):
    hits = []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in (".csv", ".json", ".jsonl", ".md", ".txt"):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(data_dir.parent)
        if REVIEWER_URL.search(text):
            hits.append("%s: reviewer profile URL" % rel)
        if path.suffix.lower() == ".csv":
            header = next(csv.reader([text.splitlines()[0]])) if text.strip() else []
            bad = [h for h in header if REVIEWER_KEY.match(h.strip())]
            if bad:
                hits.append("%s: reviewer columns %s" % (rel, bad))
        elif path.suffix.lower() in (".json", ".jsonl"):
            keys = set(re.findall(r'"([A-Za-z_]+)"\s*:', text))
            bad = sorted(k for k in keys if REVIEWER_KEY.match(k))
            if bad:
                hits.append("%s: reviewer keys %s" % (rel, bad))
    return hits


def check_a2(study):
    path = study / "data/reviews.csv"
    if not path.exists():
        return report("A2", None, "data/reviews.csv does not exist")
    cols, rows = read_csv(path)
    problems = ["missing column " + c for c in REVIEW_COLS if c not in cols]
    bad_date = bad_seg = bad_src = bad_tag = 0
    for r in rows:
        try:
            dt.date.fromisoformat((r.get("date") or "").strip())
        except ValueError:
            bad_date += 1
        bad_seg += (r.get("segment") or "") not in SEGMENTS
        bad_src += (r.get("source") or "").lower() not in SOURCES
        tags = parse_tags(r.get("complaint_tags"))
        bad_tag += bool(tags - set(TAGS)) or not (r.get("complaint_tags") or "").strip()
    for n, what in ((bad_date, "dates not YYYY-MM-DD"), (bad_seg, "unknown segments"),
                    (bad_src, "unknown sources"), (bad_tag, "empty or invalid complaint_tags")):
        if n:
            problems.append("%d rows with %s" % (n, what))
    problems += scan_reviewer_data(study / "data")
    detail = "%d reviews, columns %s" % (len(rows), "ok" if not any("column" in p for p in problems) else "wrong")
    report("A2", not problems, detail + ("" if not problems else " | " + "; ".join(problems[:10])))


# ---------------------------------------------------------------- A3
def check_a3(study):
    md, csvp = study / "complaints.md", study / "data/reviews.csv"
    if not md.exists() or not csvp.exists():
        return report("A3", None, "complaints.md or data/reviews.csv does not exist")
    _, rows = read_csv(csvp)
    texts = [norm(r.get("text") or "") for r in rows]
    body = BLOCK.sub("", md.read_text(encoding="utf-8"))
    quotes = [norm(a or b) for a, b in QUOTE.findall(body)]
    quotes = [q for q in quotes if len(q.split()) >= 3]  # shorter strings are labels, not review quotes
    missing = [q for q in quotes if not any(q in t for t in texts)]
    for q in missing:
        print("    MISMATCH: \"%s\"" % q)
    report("A3", (not missing) if quotes else False,
           "%d quotes checked, %d mismatches%s" % (len(quotes), len(missing), "" if quotes else " (no quotes found)"))


# ---------------------------------------------------------------- counts (A4, A6)
def counts_block(study, as_of):
    _, rows = read_csv(study / "data/reviews.csv")
    since = minus_24_months(as_of)
    cols = ["total", "last_24m"] + SEGMENTS + SOURCES
    table = {}
    for label in TAGS + ["any"]:
        table[label] = Counter()
    table["all reviews"] = Counter()
    for r in rows:
        tags = parse_tags(r.get("complaint_tags"))
        try:
            recent = dt.date.fromisoformat(r["date"].strip()) >= since
        except (ValueError, KeyError):
            recent = False
        keys = ["total", r.get("segment", ""), (r.get("source") or "").lower()] + (["last_24m"] if recent else [])
        labels = ["all reviews"] + sorted(tags) + (["any"] if tags else [])
        for label in labels:
            for k in keys:
                table[label][k] += 1
    lines = ["<!-- counts:start as_of=%s -->" % as_of.isoformat(),
             "Generated by scripts/check.py counts. Do not edit by hand. last_24m = on or after %s." % since,
             "",
             "| type | " + " | ".join(cols) + " |",
             "|---" * (len(cols) + 1) + "|"]
    for label in TAGS + ["any", "all reviews"]:
        lines.append("| %s | " % label + " | ".join(str(table[label][c]) for c in cols) + " |")
    lines += [""] + channel_table(study, rows)
    lines.append("<!-- counts:end -->")
    return "\n".join(lines)


def channel_table(study, rows):
    """H1/H2: complaint rate per 100 reviews by inquiry channel. Reviews join to businesses by name."""
    path = study / "data/businesses.csv"
    biz = {}
    if path.exists():
        for b in read_csv(path)[1]:
            indep = (b.get("independent") or "yes").strip().lower() != "no"
            biz[norm(b.get("business") or "").lower()] = (
                (b.get("inquiry_channel") or "").strip() or "unclassified", b.get("segment") or "", indep)
    groups = [(c, lambda ch, seg, ind, c=c: ind and ch == c) for c in CHANNELS] + [
        ("no inquiry tool", lambda ch, seg, ind: ind and ch in ("form_or_email", "instagram_first", "phone_only")),
        ("instagram_first small_experience", lambda ch, seg, ind: ind and ch == "instagram_first" and seg == "small_experience"),
        ("chains and hotel restaurants (comparison)", lambda ch, seg, ind: not ind and ch in CHANNELS),
        ("unclassified", lambda ch, seg, ind: ch not in CHANNELS)]
    stats = {g: {"biz": set(), "reviews": 0, "complaints": 0} for g, _ in groups}
    for r in rows:
        name = norm(r.get("business") or "").lower()
        ch, seg, ind = biz.get(name, ("unclassified", r.get("segment") or "", True))
        on_topic = bool(parse_tags(r.get("complaint_tags")))
        for g, test in groups:
            if test(ch, seg, ind):
                stats[g]["biz"].add(name)
                stats[g]["reviews"] += 1
                stats[g]["complaints"] += on_topic
    out = ["Complaint rate by inquiry channel (H1, H2), independent businesses only. A group needs %d "
           "businesses and %d reviews for a conclusion." % (MIN_GROUP_BUSINESSES, MIN_GROUP_REVIEWS), "",
           "| group | businesses | reviews | complaint reviews | per 100 reviews | enough evidence |",
           "|---|---|---|---|---|---|"]
    for g, _ in groups:
        st = stats[g]
        rate = "%.1f" % (100.0 * st["complaints"] / st["reviews"]) if st["reviews"] else "-"
        enough = "yes" if len(st["biz"]) >= MIN_GROUP_BUSINESSES and st["reviews"] >= MIN_GROUP_REVIEWS else "no"
        out.append("| %s | %d | %d | %d | %s | %s |" % (g, len(st["biz"]), st["reviews"], st["complaints"], rate, enough))
    adoption = Counter(ch for ch, seg, ind in biz.values() if ind)
    total = sum(adoption.values())
    out += ["", "Independent businesses on the list by inquiry channel (all %d, with or without reviews): %s." % (
        total, ", ".join("%s %d" % (c, adoption[c]) for c in CHANNELS + ["unclassified"] if adoption[c]))]
    return out


def check_a4_a6(study, which):
    md, csvp = study / "complaints.md", study / "data/reviews.csv"
    if not md.exists() or not csvp.exists():
        for c in which:
            report(c, None, "complaints.md or data/reviews.csv does not exist")
        return
    m = BLOCK.search(md.read_text(encoding="utf-8"))
    if not m:
        for c in which:
            report(c, False, "no counts block in complaints.md (paste the output of `check.py counts`)")
        return
    as_of = dt.date.fromisoformat(m.group(1))
    fresh = counts_block(study, as_of)
    if "A4" in which:
        same = norm(m.group(0)) == norm(fresh)
        if not same:
            print("    complaints.md block differs from a recount. Recount:\n" + fresh)
        report("A4", same, "counts block %s a recount as of %s" % ("matches" if same else "DIFFERS FROM", as_of))
    if "A6" in which:
        header = re.search(r"\| type \|(.*)\|", m.group(2))
        got = [h.strip() for h in header.group(1).split("|")] if header else []
        need = ["total", "last_24m"] + SEGMENTS + SOURCES
        rows_ok = all(re.search(r"^\| %s \|" % t, m.group(2), re.MULTILINE) for t in TAGS)
        report("A6", got == need and rows_ok,
               "every type C1-C6 shows total, last 24 months, by segment, by source" if got == need and rows_ok
               else "block is missing columns or C1-C6 rows")
    report_narrative_note()


def report_narrative_note():
    print("    note: A4 here covers the counts block only. Numbers written in sentences are checked by the Verifier by eye.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", help="A1 A2 A3 A4 A6 A8, or 'counts'")
    ap.add_argument("--as-of", help="YYYY-MM-DD for the last-24-months cut (counts only). Default today.")
    ap.add_argument("--study", help="study folder (default: the folder above scripts/)")
    args = ap.parse_args()
    study = Path(args.study).resolve() if args.study else STUDY

    if args.what == ["counts"]:
        as_of = dt.date.fromisoformat(args.as_of) if args.as_of else dt.date.today()
        print(counts_block(study, as_of))
        return 0

    which = [w.upper() for w in args.what] or ["A1", "A2", "A3", "A4", "A6", "A8"]
    print("study: %s" % study)
    if "A1" in which:
        check_a1(study)
    if "A8" in which:
        check_a8(study)
    if "A2" in which:
        check_a2(study)
    if "A3" in which:
        check_a3(study)
    if "A4" in which or "A6" in which:
        check_a4_a6(study, [c for c in ("A4", "A6") if c in which])
    print("summary: %s" % json.dumps(dict(Counter(results))))
    return 0 if results and all(r == "PASS" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
