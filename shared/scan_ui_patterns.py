#!/usr/bin/env python3
"""Standing check for the delete pass (site-design §6b, brand §9c rules 14-17; Tal, Dec 26 2026).

Counts the banned interface habits in the visible part of a page or stylesheet:
  left-border   a coloured left border used as an accent (border-left: Npx solid, N >= 2)
  separator     words joined by a separator character in visible text (" · ", &middot;, " | ", " • ")
  uppercase     text-transform: uppercase
  hero-pill     .hero-tag drawn as a pill (background, border or padding)
  submit        a button labelled "Submit"

Usage:
  scan_ui_patterns.py --site data|premium|personal|sce    count every tracked page of one site
  scan_ui_patterns.py --all                               the four sites, one line each
  scan_ui_patterns.py --hook <file>                       one file; exit 1 and list the lines if any hit
  add --list to print every hit as path:line

Not checked on purpose: <title>, <meta>, JSON-LD, comments and alt text; the folders in SKIP
(Block Party map copies and slide decks, which are produced elsewhere,
third-party prototypes hosted on the SCE site, printable handouts); functional lines such as
timeline axes; and State Capacity Ecosystem's uppercase labels and homepage numbering, which
are Henry Grunzweig's recorded design. Line-level exceptions live in ui_patterns_allow.txt
beside this file, one "site<TAB>path<TAB>substring" per line.
"""
import pathlib
import re
import subprocess
import sys

NYCUR = pathlib.Path(__file__).resolve().parents[2]
SITES = {
    "data": NYCUR / "data_website",
    "premium": NYCUR / "nycur-data-premium",
    "personal": NYCUR / "personal_website",
    "sce": NYCUR / "statecapacityecosystem",
}
SKIP = {
    "data": ("tools/community-boards/block-party-maps/", "tools/community-boards/block_party_july2026/",
             "tools/community-boards/school-of-data-2026/", "tools/community-boards/harvard-rcn-2026/",
             "tools/community-boards/sogt-2026/", "tools/community-boards/member-guide/handout.html",
             "talks/", "/data/", "/pipeline/", "seo/", "shared/", "mention_monitor/",
             "opportunity_monitor/"),
    "premium": ("claude_context/", "planning/", "local_folders_backup/", "seo_reports/", "ops_digest/",
                "opportunities/", "mention_monitor_state/", "infra_map/", "worker/", "games_worker/",
                "sce_connect_worker/", "tests/"),
    "personal": ("resume_oti_business_analysis.html",),
    "sce": ("prototype", "housing-approval-pathway", "summons-navigator", "tideline", "hearts-and-minds",
            "budget-requests", "databases/", "data/"),
}
OFF = {"sce": {"uppercase"}}  # Henry's label style stays
FUNCTIONAL_LEFT = re.compile(r"\.(tl|timeline|sitenav-sub|weight-card)(?![-\w])|menu-group|::(after|before)")

PATTERNS = {
    "left-border": re.compile(r"border-left\s*:\s*(?:[2-9]|\d\d)(?:\.\d+)?px\s+solid(?!\s+transparent)|border-left-width\s*:\s*(?:[2-9]|\d\d)(?:\.\d+)?px", re.I),
    "uppercase": re.compile(r"text-transform\s*:\s*uppercase", re.I),
    "submit": re.compile(r"<button[^>]*>\s*Submit\s*</button>|<input[^>]*type=\"submit\"[^>]*value=\"Submit\"", re.I),
}
SEP = re.compile(r"[A-Za-z0-9)\"'>}%\u00c0-\u024f] (?:·|&middot;|&#183;|•|&bull;|\|) [A-Za-z0-9(\"'<${\u00c0-\u024f]|\\u00b7|\\u2022")
SEP_JS = re.compile(r"""['"`] (?:·|\\u00b7|•|\|) ['"`]""")
PILL = re.compile(r"\.hero-tag\b[^{}]*\{[^{}]*\b(?:background(?:-color)?|border(?:-radius)?|padding)\s*:", re.I)


def blank(m):
    """Replace a match with spaces, keeping newlines so line numbers survive."""
    return re.sub(r"[^\n]", " ", m.group(0))


def visible(text, is_html):
    if not is_html:
        return re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    text = re.sub(r"<!--.*?-->", blank, text, flags=re.S)
    text = re.sub(r"<title>.*?</title>", blank, text, flags=re.S | re.I)
    text = re.sub(r"<meta\b[^>]*>", blank, text, flags=re.I)
    text = re.sub(r"<script[^>]*type=\"application/(?:ld\+)?json\"[^>]*>.*?</script>", blank, text, flags=re.S | re.I)
    text = re.sub(r"\balt=\"[^\"]*\"", blank, text)
    text = re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    text = re.sub(r"(?m)^\s*//[^\n]*", blank, text)
    text = re.sub(r"(?m);\s+//\s[^\n]*$", blank, text)
    return text


def load_allow():
    p = pathlib.Path(__file__).with_name("ui_patterns_allow.txt")
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").split("\n"):
            parts = line.split("\t")
            if len(parts) == 3 and not line.startswith("#"):
                out.append(tuple(parts))
    return out


ALLOW = load_allow()


def scan_file(site, root, rel):
    p = root / rel
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    if rel.endswith(".html") and len(raw) < 4000 and re.search(r'http-equiv="refresh"', raw, re.I):
        return []
    text = visible(raw, rel.endswith(".html"))
    lines = text.split("\n")
    rawlines = raw.split("\n")
    hits = []
    off = OFF.get(site, set())
    for i, line in enumerate(lines):
        found = []
        for name, pat in PATTERNS.items():
            if name in off or not pat.search(line):
                continue
            if name == "left-border" and FUNCTIONAL_LEFT.search(line):
                continue
            found.append(name)
        if SEP.search(line) or SEP_JS.search(line):
            found.append("separator")
        for name in found:
            src = rawlines[i] if i < len(rawlines) else ""
            if any(a[0] == site and a[1] == rel and a[2] in src for a in ALLOW):
                continue
            hits.append((name, rel, i + 1, src.strip()[:140]))
    if rel.endswith(".html"):
        for m in PILL.finditer(text):
            hits.append(("hero-pill", rel, text.count("\n", 0, m.start()) + 1, m.group(0).strip()[:140]))
    return hits


def site_files(site):
    root = SITES[site]
    out = subprocess.check_output(["git", "-C", str(root), "ls-files", "*.html", "*.css", "*.js"], text=True)
    return [f for f in out.split("\n")
            if f and not f.endswith(".min.js") and not any(k in f for k in SKIP[site])]


def scan_site(site):
    root = SITES[site]
    hits = []
    files = site_files(site)
    for rel in files:
        hits += scan_file(site, root, rel)
    return files, hits


def summarise(site, files, hits):
    counts = {}
    for h in hits:
        counts[h[0]] = counts.get(h[0], 0) + 1
    body = ", ".join("%s %d" % (k, counts[k]) for k in sorted(counts)) or "clean"
    return "%-8s %4d files scanned (git ls-files, skips applied): %s" % (site, len(files), body)


def main():
    args = sys.argv[1:]
    show = "--list" in args
    if "--hook" in args:
        fp = pathlib.Path(args[args.index("--hook") + 1]).resolve()
        for site, root in SITES.items():
            try:
                rel = str(fp.relative_to(root))
            except ValueError:
                continue
            if not rel.endswith((".html", ".css", ".js")) or any(k in rel for k in SKIP[site]):
                return 0
            hits = scan_file(site, root, rel)
            for h in hits[:12]:
                print("%s line %d: %s  |  %s" % (h[0], h[2], h[1], h[3]))
            if len(hits) > 12:
                print("... and %d more" % (len(hits) - 12))
            return 1 if hits else 0
        return 0
    sites = list(SITES) if "--all" in args else [args[args.index("--site") + 1]] if "--site" in args else []
    if not sites:
        print(__doc__)
        return 2
    total = 0
    for site in sites:
        files, hits = scan_site(site)
        total += len(hits)
        print(summarise(site, files, hits))
        if show:
            for h in hits:
                print("  %s  %s:%d  %s" % h)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
