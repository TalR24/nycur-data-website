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
  scan_ui_patterns.py --selftest                          prove each pattern fires on an injected failure and stays quiet on allowed text
  scan_ui_patterns.py --tall [--site data|personal|sce]   render every live page at 1440 wide; fail any taller than 20,000 px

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


# One injected failure per pattern, and the lookalikes that must pass. Each blind spot an audit finds
# becomes a line here (the Dec 26 2026 review found the template-literal, escape, width and .tl- cases).
SELFTEST = [
    ("separator", "a.html", "<p>Budget · Finance</p>", True),
    ("separator", "a.html", "<p>Budget &middot; Finance</p>", True),
    ("separator", "a.html", "<p>Budget | Finance</p>", True),
    ("separator", "a.html", "<script>el.textContent = `${month} · ${label}`;</script>", True),
    ("separator", "a.html", "<script>el.textContent = a + ' \\u00b7 ends ' + b;</script>", True),
    ("separator", "a.html", "<script>parts.join(' · ');</script>", True),
    ("separator", "a.html", "<p>Café · Été</p>", True),
    ("separator", "a.html", "<head><title>Budget · NYCuriosity</title></head>", False),
    ("separator", "a.html", "<p>Budget, finance, 2002–2026</p>", False),
    ("left-border", "a.css", ".callout { border-left: 4px solid var(--b-tangerine); }", True),
    ("left-border", "a.css", ".callout { border-left-width: 4px; }", True),
    ("left-border", "a.css", ".tl-quote { border-left: 3px solid var(--blue); }", True),
    ("left-border", "a.css", ".tl { border-left: 2px solid var(--b-line); }", False),
    ("left-border", "a.css", ".card { border-left: 1px solid var(--b-line); }", False),
    ("uppercase", "a.css", ".label { text-transform: uppercase; }", True),
    ("uppercase", "a.css", ".label { text-transform: none; }", False),
    ("hero-pill", "a.html", "<style>.hero-tag { background: var(--blue-light); padding: 2px 8px; }</style>", True),
    ("hero-pill", "a.html", "<style>.hero-tag { font-weight: 700; color: var(--orange); }</style>", False),
    ("submit", "a.html", "<button type=\"submit\">Submit</button>", True),
    ("submit", "a.html", "<button type=\"submit\">Send the message</button>", False),
]


def selftest():
    import tempfile
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        for name, rel, content, want in SELFTEST:
            (root / rel).write_text(content + "\n", encoding="utf-8")
            got = any(h[0] == name for h in scan_file("data", root, rel))
            if got != want:
                bad += 1
                print("SELFTEST FAIL  %s should %s: %s" % (name, "fire" if want else "stay quiet", content))
    print("selftest: %d cases, %d failed" % (len(SELFTEST), bad))
    return 1 if bad else 0


TALL_LIMIT = 20000


def tall(site):
    """Render every live page from disk (no port opened) and report any over TALL_LIMIT px at 1440 wide."""
    import mimetypes
    import os
    from playwright.sync_api import sync_playwright
    root = SITES[site]
    pages = []
    for f in site_files(site):
        if not f.endswith("index.html"):
            continue
        head = (root / f).read_text(encoding="utf-8", errors="ignore")[:2500]
        if 'http-equiv="refresh"' not in head:
            pages.append(f)

    def handler(route):
        path = route.request.url.split("ds.local", 1)[1].split("?")[0]
        fp = os.path.join(str(root), path.lstrip("/"))
        if os.path.isdir(fp):
            fp = os.path.join(fp, "index.html")
        if not os.path.isfile(fp):
            return route.fulfill(status=404, body="")
        route.fulfill(body=open(fp, "rb").read(), content_type=mimetypes.guess_type(fp)[0] or "application/octet-stream")

    over, failed = [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.route("http://ds.local/**", handler)
        ctx.route(lambda u: not u.startswith("http://ds.local"), lambda r: r.abort())
        page = ctx.new_page()
        for f in pages:
            try:
                page.goto("http://ds.local/" + f[:-len("index.html")], wait_until="load", timeout=20000)
                page.wait_for_timeout(700)
                h = page.evaluate("document.documentElement.scrollHeight")
            except Exception:
                failed += 1
                continue
            if h > TALL_LIMIT:
                over.append((h, f))
        browser.close()
    print("%-8s %4d pages rendered at 1440 wide (%d did not load): %s" % (
        site, len(pages), failed, "none over %d px" % TALL_LIMIT if not over else "%d over %d px" % (len(over), TALL_LIMIT)))
    for h, f in sorted(over, reverse=True):
        print("  %d px  %s  (cap the list and add a Show more button, site-design 6b lesson 6)" % (h, f))
    return 1 if over else 0


def main():
    args = sys.argv[1:]
    show = "--list" in args
    if "--selftest" in args:
        return selftest()
    if "--tall" in args:
        return tall(args[args.index("--site") + 1] if "--site" in args else "data")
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
