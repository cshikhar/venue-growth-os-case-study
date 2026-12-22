#!/usr/bin/env python3
"""Build the public case study into case-study/build/ and scan it for leaks.

  python3 scripts/export_case_study.py                  build + leak scan
  python3 scripts/export_case_study.py --mark-exported  record the export in health/export_state.json
                                                        (run only after the build was pushed)

Exit codes: 0 ready to publish · 1 leak found, do not publish · 3 built for review only
(the story is still marked draft in case-study/story.md).

Nothing here publishes. Pushing to the public repo is a separate step that Shikhar approves.
Story text lives in case-study/story.md; {{tokens}} in it are filled from repo files.
"""
import csv
import datetime as dt
import html
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import health  # noqa: E402  (scripts/health.py)

ROOT = health.ROOT
CS = ROOT / "case-study"
BUILD = CS / "build"
CFG = json.loads((CS / "config.json").read_text())
HCFG = json.loads(health.CONFIG.read_text())

REVIEWER_URL = re.compile(r"google\.[a-z.]+/maps/contrib|tripadvisor\.[a-z.]+/Profile/|yelp\.[a-z.]+/user_details", re.I)
SECRETS = [re.compile(p) for p in (
    r"apify_api_[A-Za-z0-9]{8,}", r"\bsk-[A-Za-z0-9_-]{16,}", r"\bghp_[A-Za-z0-9]{20,}",
    r"\b[A-Z][A-Z0-9_]{2,}_(?:TOKEN|KEY|SECRET)\s*=\s*[\"']?[A-Za-z0-9_\-]{12,}")]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")
DOLLAR = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?")


# ---------------------------------------------------------------- markdown (just what story.md needs)
def inline(text):
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    return t


def markdown(md, tokens):
    out, para, lst, pairs = [], [], None, []

    def flush():
        nonlocal para, lst, pairs
        if pairs:
            out.append('<dl class="pairs">%s</dl>' % "".join(
                "<dt>%s</dt><dd>%s</dd>" % (inline(k), inline(v)) for k, v in pairs))
            pairs = []
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para = []
        if lst:
            out.append("<%s>%s</%s>" % (lst[0], "".join("<li>%s</li>" % inline(i) for i in lst[1]), lst[0]))
            lst = None

    for line in md.splitlines():
        s = line.strip()
        token = re.fullmatch(r"\{\{(\w+)\}\}", s)
        pair = re.fullmatch(r"\*\*(.+?)\*\*\s*::\s*(.+)", s)
        if pair:
            if para or lst:
                flush()
            pairs.append((pair.group(1), pair.group(2)))
            continue
        if pairs:
            flush()
        if not s:
            flush()
        elif token:
            flush()
            out.append(tokens.get(token.group(1), s))
        elif s.startswith("## "):
            flush()
            title = s[3:].strip()
            out.append('<h2 id="%s">%s</h2>' % (re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-"), inline(title)))
        elif s.startswith("> "):
            flush()
            out.append("<blockquote><q>%s</q></blockquote>" % inline(s[2:]))
        elif re.match(r"(- |\d+\. )", s):
            kind = "ul" if s.startswith("- ") else "ol"
            if para:
                flush()
            if not lst or lst[0] != kind:
                flush()
                lst = (kind, [])
            lst[1].append(re.sub(r"^(- |\d+\. )", "", s))
        else:
            if lst:
                flush()
            para.append(s)
    flush()
    # fill inline tokens inside paragraphs
    return re.sub(r"\{\{(\w+)\}\}", lambda m: html.escape(str(tokens.get(m.group(1), m.group(0)))), "\n".join(out))


def front_matter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    meta = dict(re.findall(r"^(\w+):\s*(.+)$", m.group(1), re.M)) if m else {}
    return meta, text[m.end():] if m else text


# ---------------------------------------------------------------- data → html blocks
def table(headers, rows):
    head = "".join("<th>%s</th>" % h for h in headers)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r) for r in rows)
    return '<div class="table"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body)


def study_data():
    data = []
    for rel in HCFG["studies"]:
        path = ROOT / rel
        rows, latest = health.progress(path)
        st = health.load_study(path).status({k: v["status"] for k, v in latest.items()})
        st["dir"] = path
        data.append(st)
    return data


def flow_html(st):
    """The internal stages folded into a few plain-language steps (case-study/config.json public_steps).
    A step is done when all its stages are done, paused when one is on hold, and the first
    unfinished step is marked as the current one."""
    steps, current_seen = [], False
    for n, step in enumerate(CFG["public_steps"], 1):
        states = [st["stages"][i]["state"] for i in step["stages"] if i < len(st["stages"])]
        if states and all(s == "done" for s in states):
            state, label = "done", "Done"
        elif not current_seen:
            current_seen = True
            state, label = ("current", "Ready to start, with a small test batch first") if "on hold" in states else ("current", "In progress")
        else:
            state, label = "", "Not started"
        steps.append('<li class="step %s"><span class="num">%d</span><div><div class="step-title">%s '
                     '<span class="pill">%s</span></div><div class="step-means">%s</div></div></li>'
                     % (state, n, inline(step["title"]), label, inline(step["means"])))
    return '<ol class="steps">%s</ol>' % "".join(steps)


INTERNAL_REF = re.compile(r"\s*\([^)]*\b(?:A\d|J\d|DONE\.md|AGENTS\.md|PROGRESS\.md|hook|Tagger|Verifier|Yelp actor|sources/)[^)]*\)")


def personal(text):
    """The logs say 'the project owner'; the public page is written as 'I'."""
    for old, new in CFG.get("public_replacements", []):
        text = text.replace(old, new)
    return text


def public_rows(path, min_cols):
    """Rows whose last column says yes: the curated, public subset of a log table.
    Internal references such as '(DONE.md A7)' are dropped from the public copy."""
    rows = [r for r in health.table_rows(path) if len(r) >= min_cols]
    shown = [[personal(INTERNAL_REF.sub("", c)) for c in r] for r in rows if r[-1].strip().lower() == "yes"]
    return rows, shown


def lessons_html():
    rows, shown = public_rows(ROOT / "research/LESSONS.md", 6)
    cards = "".join('<div class="lesson"><div class="lesson-problem">%s</div><div class="lesson-fix">%s '
                    '<span class="pill">%s</span></div></div>'
                    % (inline(r[2]), inline(r[3]), inline(CFG["layer_labels"].get(r[4].strip(), r[4]))) for r in shown)
    more = len(rows) - len(shown)
    tail = ""
    return '<div class="lessons">%s</div>%s' % (cards, tail)


def decisions_html(st):
    _, shown = public_rows(st["dir"] / "DECISIONS.md", 5)
    cards = "".join('<div class="lesson"><div class="lesson-problem">%s</div><div class="lesson-fix">%s</div></div>'
                    % (inline(r[1]), inline(r[2])) for r in shown)
    return '<div class="lessons">%s</div>' % cards


def numbers_html(st):
    labels = CFG.get("public_metrics") or {}  # internal metric name -> plain public label
    keep = [m for m in st["metrics"] if m[0] in labels]
    cells = "".join('<div class="num-cell"><div class="num-value">%s</div><div class="num-label">%s</div></div>'
                    % (inline(v.replace(" / ", " of ")), inline(labels[k])) for k, v, _ in keep)
    return '<div class="numbers">%s</div>' % cells


def ledger_spent():
    total = 0.0
    path = ROOT / "research/01-venue-complaints/ledger.csv"
    if path.exists():
        for row in csv.DictReader(path.open()):
            try:
                total += float(row.get("actual_usd") or 0)
            except ValueError:
                pass
    return total


def team_html(st):
    """Numbers on the AI team itself, counted from the hooks' harness_log.csv. Only subagent events
    count: blocks of the main session are the owner's own commands, not the team's."""
    path = st["dir"] / "harness_log.csv"
    rows = [r for r in csv.DictReader(path.open(newline="", encoding="utf-8"))] if path.exists() else []
    team = [r for r in rows if r.get("agent") and r["agent"] != "main session"]
    passes = [r for r in team if r["event"] == "gate_passed"]
    first = [r for r in passes if r["detail"].startswith("first try")]
    exceptions = [r for r in passes if "with exception" in r["detail"]]
    cells = [
        ("%d of %d" % (len(first), len(passes)) if passes else "none yet", "Stages that passed their checks the first time"),
        (str(sum(r["event"] == "sent_back" for r in team)), "Times an agent was sent back to fix its work"),
        (str(sum(r["event"] == "blocked" for r in team)), "Actions the safeguards blocked"),
        (str(len(exceptions)), "Exceptions I granted to proceed below a target"),
        ("$%.2f" % ledger_spent(), "Spent on data so far"),
    ]
    return '<div class="numbers">%s</div>' % "".join(
        '<div class="num-cell"><div class="num-value">%s</div><div class="num-label">%s</div></div>'
        % (inline(v), inline(k)) for v, k in cells)


def narrowing_html(st):
    """The staged path to a target market (config 'narrowing'). A stage is done when the study stage
    it waits on is done; the first unfinished one is current."""
    items, current_seen = [], False
    for n, step in enumerate(CFG["narrowing"], 1):
        idx = step.get("done_when_stage")
        done = idx is not None and idx < len(st["stages"]) and st["stages"][idx]["state"] == "done"
        if done:
            state, label = "done", "Done"
        elif not current_seen:
            current_seen, state, label = True, "current", "Now"
        else:
            state, label = "", "Later"
        items.append('<li class="step %s"><span class="num">%d</span><div><div class="step-title">%s '
                     '<span class="pill">%s</span></div><div class="step-means">%s</div></div></li>'
                     % (state, n, inline(step["title"]), label, inline(step["means"])))
    return '<ol class="steps">%s</ol>' % "".join(items)


def model_html():
    """The operating model: who does the work, what only I decide, and the safeguards between them."""
    m = CFG["operating_model"]
    arrow = '<div class="role-arrow" aria-hidden="true">→</div>'
    agents = arrow.join('<div class="role"><div class="role-name">%s</div><div class="role-job">%s</div></div>'
                        % (inline(a["name"]), inline(a["job"])) for a in m["agents"])
    band = lambda title, items, cls: '<div class="band %s"><div class="band-title">%s</div><ul>%s</ul></div>' % (
        cls, inline(title), "".join("<li>%s</li>" % inline(i) for i in items))
    return ('<figure class="model">%s<div class="roles">%s</div>%s<figcaption>%s</figcaption></figure>'
            % (band(m["human_title"], m["human"], "human"), agents,
               band(m["safeguards_title"], m["safeguards"], "guard"), inline(m["caption"])))


def phases_html():
    """One line: Research (now) -> Discovery -> Build -> Pilot, from config 'lifecycle'."""
    chips = []
    for p in CFG["lifecycle"]:
        running = p["status"].lower() == "running"
        chips.append('<span class="chip %s">%s%s</span>' % ("current" if running else "", inline(p["phase"]),
                                                           " · now" if running else ""))
    return '<div class="flow">%s</div>' % '<span class="arrow">→</span>'.join(chips)


def team_line(st):
    """Plain sentence form of team_html, for the closing section."""
    path = st["dir"] / "harness_log.csv"
    rows = [r for r in csv.DictReader(path.open(newline="", encoding="utf-8"))] if path.exists() else []
    team = [r for r in rows if r.get("agent") and r["agent"] != "main session"]
    n = lambda e: sum(r["event"] == e for r in team)
    exc = sum(r["event"] == "gate_passed" and "with exception" in r["detail"] for r in team)
    return "%d actions blocked, %d pieces of work sent back to fix, %d exceptions granted, $%.2f spent on data." % (
        n("blocked"), n("sent_back"), exc, ledger_spent())


def lifecycle_html():
    rows = [[p["phase"], p["agents"], p["decides"], p["gate"], p["status"]] for p in CFG["lifecycle"]]
    return table(["Phase", "AI agents do", "I decide", "Ends when", "Status"], rows)


# ---------------------------------------------------------------- page
CSS = """
:root{--ink:#1c1b19;--muted:#6b6862;--line:#e4e0d8;--bg:#fbfaf7;--card:#ffffff;--accent:#1f5f5b;--hold:#9a6a12;--done:#1f5f5b}
@media (prefers-color-scheme:dark){:root{--ink:#ecebe7;--muted:#a19d95;--line:#34322e;--bg:#151513;--card:#1d1c1a;--accent:#7cc4bd;--hold:#e0b25a;--done:#7cc4bd}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:18px/1.65 "Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif}
main{max-width:46rem;margin:0 auto;padding:4.5rem 1.4rem 5rem}
header{border-bottom:1px solid var(--line);padding-bottom:2rem;margin-bottom:1rem}
.kicker,.byline,.meta,.pill,th,.num-label,.num-note,footer,nav{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}
.kicker{font-size:.8rem;letter-spacing:.12em;text-transform:uppercase;color:var(--accent);margin:0 0 .8rem}
h1{font-size:clamp(2.2rem,6vw,3.2rem);line-height:1.08;margin:0 0 1rem;letter-spacing:-.01em}
.subtitle{font-size:1.25rem;color:var(--muted);margin:0 0 1.4rem}
.byline{font-size:.9rem;color:var(--muted)}.byline a{color:var(--ink)}
nav{font-size:.85rem;margin:1.6rem 0 0;display:flex;flex-wrap:wrap;gap:.4rem 1rem}nav a{color:var(--muted);text-decoration:none}nav a:hover{color:var(--accent)}
h2{font-size:1.65rem;line-height:1.25;margin:3.6rem 0 1rem;scroll-margin-top:1rem}
a{color:var(--accent)}code{overflow-wrap:anywhere;font-size:.85em;background:var(--line);padding:.08em .35em;border-radius:4px}
blockquote{margin:1.5rem 0;padding:.2rem 0 .2rem 1.2rem;border-left:3px solid var(--accent);font-style:italic}
.steps{list-style:none;padding:0;margin:1.5rem 0;display:grid;gap:.5rem}
.step{display:flex;gap:.9rem;align-items:flex-start;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.8rem 1rem}
.step .num{flex:none;width:1.8rem;height:1.8rem;border-radius:50%;display:grid;place-items:center;font:600 .85rem/1 -apple-system,sans-serif;border:1.5px solid var(--line);color:var(--muted)}
.step.done .num{background:var(--done);border-color:var(--done);color:var(--bg)}.step.current .num{border-color:var(--hold);color:var(--hold)}
.step-title{font-weight:600;line-height:1.35}.step-means{font-size:.95rem;color:var(--muted);margin-top:.2rem;line-height:1.5}
.step.done .pill{color:var(--done);border-color:var(--done)}.step.current .pill{color:var(--hold);border-color:var(--hold)}
.flow{font:500 .85rem/2.3 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif;margin:1.4rem 0;color:var(--muted)}
.chip{display:inline-block;padding:0 .6rem;border:1px solid var(--line);border-radius:99px;background:var(--card);line-height:1.9;white-space:nowrap}
.chip.done{color:var(--done);border-color:var(--done)}.chip.current{color:var(--hold);border-color:var(--hold);font-weight:600}
.arrow{margin:0 .35rem;color:var(--line)}
.lessons{display:grid;gap:.6rem;margin:1.4rem 0}
.lesson{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.85rem 1rem}
.lesson-problem{font-weight:600;line-height:1.4}.lesson-fix{color:var(--muted);font-size:.95rem;margin-top:.3rem;line-height:1.5}
.more{font-size:.9rem;color:var(--muted);margin-top:.4rem}
.pipeline{list-style:none;padding:0;margin:1.6rem 0;display:grid;gap:.55rem}
.stage{display:flex;gap:.9rem;align-items:flex-start;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.75rem .95rem}
.num{flex:none;width:1.8rem;height:1.8rem;border-radius:50%;display:grid;place-items:center;font:600 .85rem/1 -apple-system,sans-serif;border:1.5px solid var(--line);color:var(--muted)}
.stage.done .num{background:var(--done);border-color:var(--done);color:var(--bg)}.stage.on-hold .num{border-color:var(--hold);color:var(--hold)}
.stage-name{font-weight:600;line-height:1.35}.meta{font-size:.82rem;color:var(--muted);margin-top:.2rem;line-height:1.45}
.pill{font-size:.7rem;font-weight:600;text-transform:uppercase;letter-spacing:.06em;padding:.12rem .45rem;border-radius:99px;border:1px solid var(--line);color:var(--muted);margin-left:.4rem;vertical-align:.12em}
.done .pill{color:var(--done);border-color:var(--done)}.on-hold .pill{color:var(--hold);border-color:var(--hold)}
.table{overflow-x:auto;margin:1.4rem 0;border:1px solid var(--line);border-radius:10px;background:var(--card)}
table{border-collapse:collapse;width:100%;font-size:.88rem;line-height:1.5}
th{text-align:left;font-size:.72rem;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);padding:.7rem .85rem;border-bottom:1px solid var(--line)}
td{padding:.7rem .85rem;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}
td:first-child{white-space:nowrap;color:var(--muted)}
.numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:.6rem;margin:1.4rem 0}
.num-cell{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.9rem 1rem}
.num-value{font-size:1.5rem;font-weight:600;line-height:1.2}.num-label{font-size:.85rem;margin-top:.25rem}.num-note{font-size:.75rem;color:var(--muted);margin-top:.15rem}
.model{margin:1.6rem 0;display:grid;gap:.7rem}
.roles{display:flex;align-items:stretch;gap:.4rem;flex-wrap:wrap}
.role{flex:1 1 10rem;background:var(--card);border:1px solid var(--accent);border-radius:10px;padding:.8rem .9rem}
.role-name{font:600 .95rem/1.3 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif;color:var(--accent)}
.role-job{font-size:.9rem;color:var(--muted);margin-top:.25rem;line-height:1.45}
.role-arrow{align-self:center;color:var(--muted);font-family:-apple-system,sans-serif}
.band{border:1px dashed var(--line);border-radius:10px;padding:.7rem .95rem;font-size:.92rem}
.band.human{border-color:var(--hold)}.band-title{font:600 .72rem/1.4 -apple-system,sans-serif;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);margin-bottom:.3rem}
.band.human .band-title{color:var(--hold)}.band ul{margin:0;padding-left:1.1rem}.band li{margin:.1rem 0;line-height:1.45}
figcaption{font-size:.85rem;color:var(--muted);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}
@media (max-width:40rem){.role-arrow{display:none}}
.pairs{display:grid;grid-template-columns:minmax(8rem,13rem) 1fr;gap:.7rem 1.2rem;margin:1.4rem 0;padding:1.1rem 1.2rem;background:var(--card);border:1px solid var(--line);border-radius:10px}
.pairs dt{font:600 .9rem/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}
.pairs dd{margin:0;line-height:1.5;font-size:.97rem}
@media (max-width:40rem){.pairs{grid-template-columns:1fr;gap:.2rem}.pairs dd{margin-bottom:.7rem}}
footer{margin-top:4rem;padding-top:1.4rem;border-top:1px solid var(--line);font-size:.82rem;color:var(--muted)}
"""


def page(meta, body, nav, updated):
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}: case study</title><meta name="description" content="{sub}">
<style>{css}</style></head>
<body><main>
<header><p class="kicker">Case study · product management with AI agents</p>
<h1>{title}</h1><p class="subtitle">{sub}</p>
<div class="byline">By {author} · <a href="{linkedin}">LinkedIn</a> · Updated {updated}</div>
<nav aria-label="Sections">{nav}</nav></header>
{body}
<footer>Numbers on this page update automatically from the project's data. The project's scripts are in <a href="https://github.com/{repo}">this page's repository</a> under the MIT license; the written case study is © {year} {author}, all rights reserved.</footer>
</main></body></html>
""".format(title=html.escape(meta.get("title", "Case study")), sub=html.escape(meta.get("subtitle", "")), css=CSS,
           author=html.escape(CFG["author"]), linkedin=html.escape(CFG["linkedin"]), updated=updated,
           nav=nav, body=body, year=updated[:4], repo=html.escape(CFG["public_repo"]))


# ---------------------------------------------------------------- leak scan
def visible_text(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".html":
        text = re.sub(r"<style.*?</style>", " ", text, flags=re.S)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return text


def shingles(words, n=8):
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}


def words_of(text):
    return re.findall(r"[a-z0-9']+", text.lower())


def leak_scan():
    leaks = []
    files = [p for p in BUILD.rglob("*") if p.is_file()]
    names = [r["business"].strip() for r in csv.DictReader((ROOT / "research/01-venue-complaints/data/businesses.csv").open())
             if len(r["business"].strip()) >= 4]
    name_res = [(n, re.compile(r"(?<![\w])" + re.escape(n) + r"(?![\w])", re.I)) for n in names]
    allowed = set(CFG["allowed_dollar_figures"]) | {"$%.2f" % ledger_spent()}
    for row in csv.DictReader((ROOT / "research/01-venue-complaints/ledger.csv").open()):
        for k in ("estimated_usd", "actual_usd"):
            try:
                allowed.add("$%.2f" % float(row.get(k) or ""))
            except ValueError:
                pass

    outside_quotes = []
    for p in files:
        rel = p.relative_to(BUILD)
        text = visible_text(p)
        raw = p.read_text(encoding="utf-8", errors="replace")
        for n, rx in name_res:
            if rx.search(text):
                leaks.append("%s: business name '%s'" % (rel, n))
        if REVIEWER_URL.search(raw):
            leaks.append("%s: reviewer profile URL" % rel)
        for rx in SECRETS:
            if rx.search(raw):
                leaks.append("%s: looks like a secret (%s)" % (rel, rx.pattern[:24]))
        for e in set(EMAIL.findall(raw)):
            leaks.append("%s: email address %s" % (rel, e))
        for d in set(DOLLAR.findall(text)):
            norm = "$%.2f" % float(d.replace("$", "").replace(",", "").strip())
            if norm not in allowed:
                leaks.append("%s: dollar figure %s not in the allowed list" % (rel, d))
        if p.parent == BUILD and re.search(r"\{\{\w+\}\}|PLACEHOLDER|\bTODO\b", text):
            leaks.append("%s: unfilled placeholder" % rel)
        if p.suffix == ".html":
            for q in re.findall(r"<q>(.*?)</q>", raw, re.S):
                if len(words_of(q)) > CFG["max_quote_words"]:
                    leaks.append("%s: quote longer than %d words" % (rel, CFG["max_quote_words"]))
            outside_quotes += words_of(visible_text_without_quotes(raw))
        else:
            outside_quotes += words_of(text)

    reviews = ROOT / "research/01-venue-complaints/data/reviews.csv"
    if reviews.exists():
        page_sh = shingles(outside_quotes)
        with reviews.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                hit = page_sh & shingles(words_of(r.get("text") or ""))
                if hit:
                    leaks.append("review text outside a quote: '%s...'" % sorted(hit)[0])
                    break
    return leaks


def visible_text_without_quotes(raw):
    raw = re.sub(r"<q>.*?</q>", " ", raw, flags=re.S)
    raw = re.sub(r"<style.*?</style>", " ", raw, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw))


# ---------------------------------------------------------------- main
def build():
    today = dt.date.today().isoformat()
    meta, md = front_matter((CS / "story.md").read_text(encoding="utf-8"))
    st = study_data()[0]
    metrics = {k: v for k, v, _ in st["metrics"]}
    tokens = {
        "pipeline": flow_html(st), "lessons": lessons_html(), "decisions": decisions_html(st),
        "numbers": numbers_html(st), "gold": metrics.get("Gold agreement", "not measured yet"),
        "businesses": metrics.get("Businesses", ""), "reviews": metrics.get("Reviews collected", ""),
        "on_topic": metrics.get("On-topic complaint reviews", ""), "spend": metrics.get("Spend", ""), "updated": today,
        "phases": phases_html(), "team_line": team_line(st),
        "team": team_html(st), "narrowing": narrowing_html(st), "model": model_html(), "lifecycle": lifecycle_html(),
    }
    body = markdown(md, tokens)
    nav = " ".join('<a href="#%s">%s</a>' % (i, t) for i, t in re.findall(r'<h2 id="([^"]+)">(.*?)</h2>', body))

    if BUILD.exists():
        shutil.rmtree(BUILD)
    (BUILD / "code").mkdir(parents=True)
    (BUILD / "index.html").write_text(page(meta, body, nav, today), encoding="utf-8")
    (BUILD / ".nojekyll").write_text("")
    for rel in CFG["code_files"]:
        dest = BUILD / "code" / rel.lstrip(".")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dest)
    (BUILD / "README.md").write_text(
        "# %s: case study\n\n%s\n\nRead it here: %s\n\n`code/` holds the harness scripts the project runs on: "
        "approval, notes, gate and read-only hooks, the safeguard log, the DONE.md checks, the gold-set eval, and the scripts that build the health page "
        "and this site.\n\nBy %s · %s\n" % (meta.get("title", ""), meta.get("subtitle", ""), CFG["site_url"],
                                            CFG["author"], CFG["linkedin"]), encoding="utf-8")
    (BUILD / "LICENSE").write_text(
        "Code in the code/ folder: MIT License\n\nCopyright (c) %s %s\n\n"
        "Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated "
        "documentation files (the \"Software\"), to deal in the Software without restriction, including without limitation "
        "the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to "
        "permit persons to whom the Software is furnished to do so, subject to the following conditions:\n\n"
        "The above copyright notice and this permission notice shall be included in all copies or substantial portions of "
        "the Software.\n\nTHE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT "
        "NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT "
        "SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF "
        "CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN "
        "THE SOFTWARE.\n\nEverything else (the written case study, index.html and README.md): Copyright (c) %s %s. "
        "All rights reserved.\n" % (today[:4], CFG["author"], today[:4], CFG["author"]), encoding="utf-8")
    return meta, st


def main():
    if "--mark-exported" in sys.argv:
        st = study_data()[0]
        state = {"last_export": dt.date.today().isoformat(),
                 "stages_done": sum(s["state"] == "done" for s in st["stages"])}
        health.EXPORT_STATE.write_text(json.dumps(state, indent=2) + "\n")
        print("recorded export:", state)
        return 0
    meta, _ = build()
    leaks = leak_scan()
    print("built %s (%d files)" % (BUILD.relative_to(ROOT), sum(1 for p in BUILD.rglob("*") if p.is_file())))
    for leak in leaks:
        print("  LEAK:", leak)
    if leaks:
        print("NOT SAFE TO PUBLISH: %d leak(s)" % len(leaks))
        return 1
    print("leak scan: clean")
    if meta.get("status", "").lower() != "approved":
        print("REVIEW ONLY: case-study/story.md is marked '%s'. Shikhar sets status: approved to publish." % meta.get("status"))
        return 3
    print("READY TO PUBLISH")
    return 0


if __name__ == "__main__":
    sys.exit(main())
