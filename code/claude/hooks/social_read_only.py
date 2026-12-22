#!/usr/bin/env python3
"""PreToolUse hook: the terminal can't reach Reddit or Instagram at all.

Reddit is read only, and Instagram is off-limits as an evidence source (its terms forbid
automated collection, and commenters are private people). Blocks (exit 2) any Bash command
that names one of their domains. Agents read Reddit through the built-in web search and web
fetch tools, which can only read, and look at a business's public Instagram profile only to
classify how it takes inquiries. A domain block is stricter than blocking "writes", because
a pattern for writes is easy to slip past.

A command that only mentions a domain in text (a commit message, a grep) is blocked too.
Reword it: write "Reddit" or "Instagram" instead of the domain. Every block is logged to the
active study's harness_log.csv.
"""
import json
import re
import sys

from harness_log import log

DOMAINS = {
    "Reddit": r"reddit\.com|redd\.it|redditmedia\.com|redditstatic\.com",
    "Instagram": r"instagram\.com|instagr\.am|cdninstagram\.com",
}
PATTERNS = {site: re.compile(r"(?<![A-Za-z0-9-])(?:[A-Za-z0-9-]+\.)*(?:%s)\b" % d, re.IGNORECASE)
            for site, d in DOMAINS.items()}


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if event.get("tool_name") != "Bash":
        return 0
    cmd = (event.get("tool_input") or {}).get("command", "")
    hit = next((site for site, p in PATTERNS.items() if p.search(cmd)), None)
    if not hit:
        return 0
    log("social_read_only", "blocked", agent=str(event.get("agent_type") or ""),
        detail="terminal command named a %s domain" % hit)
    sys.stderr.write(
        "BLOCKED by .claude/hooks/social_read_only.py: terminal commands may not name a domain of %s. "
        "Reddit is read only: use the web search or web fetch tool to read public posts. Instagram is "
        "not an evidence source: open a business's public profile with web fetch only to classify "
        "how it takes inquiries. If the domain is only in text (a commit message, a search), write "
        "the site's name instead.\n" % hit)
    return 2


if __name__ == "__main__":
    sys.exit(main())
