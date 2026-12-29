"""Freshness test for the 20 NYC Council Legislation Tracker pages (Dec 3 2026 audit).

    python3 tools/legislation/pipeline/tests/test_site_freshness.py [repo_root]

Stdlib only, under 10 s, exit 1 on any failure, one line per failure with file:line. Model:
tools/nys-legislation/pipeline/tests/test_site_freshness.py. Checks:
  a  no data-derived number sits in reader prose outside a filled span / static marker (allowlist + MANUAL_FACTS below)
  b  every filled value equals a fresh build from the committed data (both snapshot builders re-run in a scratch
     tree), and each data-sum span is bound to its own data key (not just "some number that appears")
  c  the same quantity renders the same value on every page it appears
  d  every internal href / src and every JS-built internal path resolves to a file or directory in the repo
  e  no CSV or download data link (only "Download PNG")
  f  every page loads the same ?v= of tracker-switch.js and multiselect.js
  g  static markers are balanced and non-empty
  j  no semicolon, em dash or double hyphen in visible copy, descriptions or reader-facing JS strings
  k  every [X-nn] ruling in quality/criteria.md is either stated on the Duties methodology page or marked not reader-facing
  l  no "every" or "never" in descriptions or h1 unless the sentence is in ALLOWED_ABSOLUTES
Date-dependent blocks (past-due counts, lapsed counts, timeline rows) are rebuilt against today's date; a mismatch there
is printed as a WARN (rerun the builder) rather than a failure, because they drift daily without any data change.
Keys the pipeline has not yet written to summary.json are printed as PENDING and leave the page text as it is.
"""
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
T = REPO / "tools" / "legislation"
IMPL = T / "implementation"
failed = 0
warned = 0
passed = 0


def fail(page, line, msg):
    global failed
    failed += 1
    print("FAIL: %s:%s %s" % (Path(page).relative_to(REPO) if isinstance(page, Path) else page, line, msg))


def ok():
    global passed
    passed += 1


def warn(msg):
    global warned
    warned += 1
    print("WARN:", msg)


PAGES = sorted(T.rglob("index.html"))


def rel(p):
    return p.parent.relative_to(T).as_posix() or "."


def line_of(text, idx):
    return text.count("\n", 0, idx) + 1


# ---------------------------------------------------------------- manual facts
# Numbers that come from files the build does not produce. (page, exact text, source file, sha256[:12] of the
# source when the text was last checked against it, reviewed date). The test fails when the source file's content
# differs from the stored sha: recheck the text, then update sha and reviewed. A content hash, not a file date,
# because a CI checkout gives every file the same mtime.
# The DORIS law-by-law figures were manual until Dec 5 2026; they are now filled from report_filings.json
# (law_crosscheck, written monthly by build_report_filings.py), so this list is empty.
MANUAL_FACTS = []

# ------------------------------------------------------------------ allowlist
# (page or "*", regex matched against the number plus ~45 characters either side, reason). Anything else in reader
# prose that holds a digit run fails check a.
ALLOW = [
    ("*", r"\b(?:19|20)\d\d\b", "years"),
    ("*", r"\bFY ?\d\d\b", "fiscal-year labels"),
    ("*", r"\b(?:Local Laws?|Int|LL|Intro|section|Charter)s? ?\d[\d,]*(?:-\d+)?|§ ?\d+|/v1/", "law, bill and section numbers, API path"),
    ("*", r"\bSonnet 5\b|\bClaude \w+ 5\b", "model name"),
    ("*", r"\b51 (?:council )?districts", "the 51 council districts are fixed by the Charter"),
    ("*", r"\b(?:top|Top) \d+\b|\b\d+ (?:agencies|sponsors) shown", "chart row caps set in the page code"),
    ("*", r"\bnext 12 months\b|\b(?:30|180|365) days\b", "method constants and filter labels"),
    ("*", r"\b25 per page|\b50 per page", "page size set in the page code"),
    ("*", r"\b311\b|last 12 (?:full )?months", "the NYC 311 service and its 12-month window, set in the page code"),
    ("*", r"\$0\b", "zero dollars is not a data figure"),
    ("*", r"\b2,100\+", "floor claim in the description, checked against laws.json in check b"),
    ("implementation/methodology", r"found 92%|blind review of 37|against 69%", "pilot-2 blind A/B, a fixed experiment (audit_trend.md, 2026-09-26)"),
    ("implementation/methodology", r"check of 350 records|86 of the 90", "one-time blind label check, not recomputed"),
    ("implementation/methodology", r"30 days and years at 365", "method example"),
    ("implementation/methodology", r"from a list of 40|against 150 laws", "subject list size (test_law_subjects.py) and the one-time subject measurement set"),
    ("fiscal/methodology", r"roughly 300 matters", "a Legistar index behaviour"),
    ("fiscal/methodology", r"\b0\d\b", "section numbers 01 to 09"),
    ("fiscal/methodology", r"\bMN-6\b|~20\d\d|\b\d{4}[–-]\d{4}\b", "example title and year ranges"),
    ("fiscal/methodology", r"\$1\.6 million annually|\$750,000|\$6\.3 million to \$11\.6 million|\$8\.95 million|\$5M|\$204,000",
     "dollar amounts inside quoted fiscal-statement wording or worked examples"),
    ("fiscal/cost-revenue-breakdown", r"Top 5 / 10 / 15|Top 5|Top 10|Top 15|top 5 bills", "selector labels"),
    ("implementation/methodology", r"no later than May 1, 2025|repealed on December 31, 2024", "dates inside quoted law wording"),
    ("implementation/*", r"local law \$1", "regex replacement token in page code, not a number"),
    ("implementation/alerts", r"45,923|from 52 community boards", "belongs to the Block Party database, not these trackers"),
    ("implementation/alerts", r"last 90 days", "a window the alert emails offer"),
    ("council-members", r"bill with 10 sponsors counts toward all 10 members", "worked example"),
]
COMPILED = [(p, re.compile(r, re.S), why) for p, r, why in ALLOW]


def allowed(page, text, m):
    """True when the number's own span sits inside a match of an allowlist pattern (a neighbour never excuses it)."""
    for pg, rx, _why in COMPILED:
        if page_matches(pg, page):
            for am in rx.finditer(text):
                if am.start() <= m.start() and m.end() <= am.end():
                    return True
    return False


def page_matches(pat, page):
    return pat == "*" or pat == page or (pat.endswith("/*") and page.startswith(pat[:-1]))


# --------------------------------------------------------------- html parsing
SKIP = {"script", "style", "noscript", "svg"}
VOID = {"br", "img", "input", "meta", "link", "hr", "path", "circle", "rect", "line", "polyline"}


class Prose(HTMLParser):
    """Visible prose outside static markers, plus title and meta descriptions, with line numbers."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.out, self.static, self.in_title = [], [], 0, False

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "meta" and (d.get("name") == "description" or d.get("property") in ("og:description", "og:title", "twitter:description")):
            self.out.append((self.getpos()[0], d.get("content", "")))
        if tag in VOID:
            return
        if tag == "title":
            self.in_title = True
        self.stack.append(tag in SKIP or "hidden" in d)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag not in VOID and self.stack:
            self.stack.pop()

    def handle_comment(self, data):
        d = data.strip()
        if re.fullmatch(r"static:[\w-]+:start|bp:[\w-]+", d):
            self.static += 1
        elif re.fullmatch(r"static:[\w-]+:end|/bp:[\w-]+", d):
            self.static -= 1

    def handle_data(self, data):
        if self.in_title or (not any(self.stack) and self.static <= 0):
            self.out.append((self.getpos()[0], data))


NUM = re.compile(r"\d(?:[\d,]*\d)?(?:\.\d+)?%?")


def prose_numbers(path):
    page = rel(path)
    p = Prose()
    text = path.read_text(encoding="utf-8")
    p.feed(text)
    joined = " ".join(re.sub(r"\s+", " ", d) for _, d in p.out)
    norm = re.sub(r"\s+", " ", joined)
    # manual facts are exempt where they appear (their own freshness is check "manual facts")
    for pg, fact, *_ in MANUAL_FACTS:
        if pg == page:
            norm = norm.replace(re.sub(r"\s+", " ", fact), " ")
    hits = []
    for m in NUM.finditer(norm):
        n = m.group(0)
        ctx = norm[max(0, m.start() - 45): m.end() + 45]
        if allowed(page, norm, m):
            continue
        hits.append((n, ctx))
    # locate a line number for each hit from the raw file
    out = []
    for n, ctx in hits:
        probe = ctx.strip()[:30]
        ln = 1
        for i, l in enumerate(text.splitlines(), 1):
            if n in l and (probe[:12] in re.sub(r"\s+", " ", l) or True):
                ln = i
                break
        out.append((ln, n, ctx))
    return out


def js_copy_numbers(path):
    """String literals in inline scripts that render as copy and carry a number (a frozen fallback or sentence)."""
    page = rel(path)
    text = path.read_text(encoding="utf-8")
    out = []
    for sm in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text, re.S):
        body = sm.group(1)
        if "{" not in body or 'type="application/ld+json"' in sm.group(0):
            continue
        for lm in re.finditer(r"'((?:[^'\\\n]|\\.){12,})'|\"((?:[^\"\\\n]|\\.){12,})\"|`((?:[^`\\]|\\.){12,})`", body):
            s = re.sub(r"\$\{[^}]*\}", " ", lm.group(1) or lm.group(2) or lm.group(3))   # template literals count too
            s = re.sub(r"\\u[0-9a-fA-F]{4}", " ", s)
            s = re.sub(r"<[^>]*>", " ", s)   # markup inside a string literal is not copy
            if not re.search(r"[A-Za-z]{3,} [A-Za-z]{3,}", s) or re.search(r"[#.{};=<>/$]\w+\s*[{:]|function|querySelector|rgba?\(|\.js|\.json|px\b|=>|\bconst |\.map\(", s):
                continue
            for m in NUM.finditer(s):
                n = m.group(0)
                ctx = s[max(0, m.start() - 45): m.end() + 45]
                if allowed(page, s, m):
                    continue
                out.append((line_of(text, sm.start(1) + lm.start()), n, ctx))
    return out


# ------------------------------------------------------------------- markers
BLOCK = re.compile(r"<!-- static:([\w-]+):start -->\n?(.*?)\n?<!-- static:\1:end -->", re.S)
EMPTY_OK = {"home-foot", "aw-lapsed", "ot-lapsed", "pw-foot", "aw-foot"}
DATE_DEPENDENT = re.compile(r"^(dt-|ot-rows$|ot-lapsed$|ot-recurring$|aw-recurring$|aw-lapsed$|aw-chart$|ot-count$)")


def check_markers():
    for path in PAGES:
        text = path.read_text(encoding="utf-8")
        starts = re.findall(r"<!-- static:([\w-]+):start -->", text)
        ends = re.findall(r"<!-- static:([\w-]+):end -->", text)
        if sorted(starts) != sorted(ends):
            for k in set(starts) ^ set(ends):
                fail(path, 1, "static marker %s unbalanced (start/end mismatch)" % k)
            continue
        if len(starts) != len(set(starts)):
            fail(path, 1, "duplicate static marker id %s" % [k for k in set(starts) if starts.count(k) > 1])
            continue
        for k in starts:
            m = re.search(r"<!-- static:%s:start -->(.*?)<!-- static:%s:end -->" % (re.escape(k), re.escape(k)), text, re.S)
            if m is None:
                fail(path, 1, "static marker %s: end comes before start" % k)
            elif not m.group(1).strip() and k not in EMPTY_OK:
                fail(path, line_of(text, m.start()), "static marker %s is empty" % k)
            else:
                ok()


# ------------------------------------------------------------ rebuild (check b)
def rebuild():
    """Copy the 20 pages into a scratch tree wired to the real data, run both snapshot builders, return the scratch root."""
    tmp = Path(tempfile.mkdtemp(prefix="freshness_"))
    (tmp / "seo").mkdir()
    for f in ("CNAME",):
        shutil.copy(REPO / f, tmp / f)
    shutil.copy(REPO / "seo" / "static_snapshot.py", tmp / "seo" / "static_snapshot.py")
    (tmp / "pipeline").mkdir()
    shutil.copy(REPO / "pipeline" / "build_fiscal_static_snapshots.py", tmp / "pipeline" / "build_fiscal_static_snapshots.py")
    for pg in PAGES:
        dest = tmp / pg.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(pg, dest)
    for d in ("data",):
        os.symlink(T / d, tmp / "tools/legislation" / d)
    os.symlink(IMPL / "data", tmp / "tools/legislation/implementation/data")
    os.symlink(T / "fiscal/data", tmp / "tools/legislation/fiscal/data")
    os.symlink(T / "quality", tmp / "tools/legislation/quality")   # gold_score.json feeds the methodology
    shutil.copy(T / "fiscal/agency-fiscal-impact/data.json", tmp / "tools/legislation/fiscal/agency-fiscal-impact/data.json")
    pipe = tmp / "tools/legislation/implementation/pipeline"
    pipe.mkdir(parents=True)
    shutil.copy(IMPL / "pipeline/build_static_snapshots.py", pipe / "build_static_snapshots.py")
    shutil.copy(IMPL / "pipeline/build_law_links.py", pipe / "build_law_links.py")  # imported for the Law Reader citation links
    for script in (pipe / "build_static_snapshots.py", tmp / "pipeline/build_fiscal_static_snapshots.py"):
        r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, cwd=str(tmp))
        if r.returncode:
            fail(script.name, 1, "builder crashed: " + r.stderr.strip().splitlines()[-1][:200])
    return tmp


def blocks(path):
    return {m.group(1): m.group(2).strip() for m in BLOCK.finditer(path.read_text(encoding="utf-8"))}


def check_rebuild(tmp):
    for pg in PAGES:
        have, want = blocks(pg), blocks(tmp / pg.relative_to(REPO))
        text = pg.read_text(encoding="utf-8")
        for k in sorted(set(have) | set(want)):
            if have.get(k) == want.get(k):
                ok()
                continue
            m = re.search(r"<!-- static:%s:start -->" % re.escape(k), text)
            ln = line_of(text, m.start()) if m else 1
            msg = "block %s holds %r, the data gives %r (run build_static_snapshots.py / build_fiscal_static_snapshots.py)" % (
                k, (have.get(k) or "")[:50], (want.get(k) or "")[:50])
            if DATE_DEPENDENT.match(k):
                warn("%s:%s date-dependent %s" % (pg.relative_to(REPO), ln, msg))
            else:
                fail(pg, ln, msg)


# ---------------------------------------------------- span-to-key bindings (b)
def fmt(n):
    return "{:,}".format(n)


def summary():
    return json.loads((IMPL / "data/summary.json").read_text(encoding="utf-8"))


def check_bindings():
    """Independent of the builders: bind every data-sum span on the methodology to its own summary key."""
    s = summary()
    st = s.get("doris_status_counts") or {}
    prot = sum(v for k, v in (s.get("model_counts") or {}).items() if "protected" in k)
    members = json.loads((T / "data/council_members.json").read_text(encoding="utf-8"))
    members = members.get("members", members)
    want = {
        "protected": fmt(prot), "duties": fmt(s["duties"]), "quote_n": fmt(s["duty_quotes_verified"]),
        "quote_pct": "%.1f%%" % (100 * s["duty_quotes_verified"] / s["duties"]),
        "agency_pct": "%.1f%%" % (100 * s["records_agency_matched"] / s["records_total"]),
        "reprinted": fmt(s["reprinted_existing_code"]),
        "matched": fmt(s["doris_matched"]) if "doris_matched" in s else None,
        "never": fmt(st.get("never filed", 0)), "overdue": fmt(st.get("overdue", 0)), "current": fmt(st.get("current", 0)),
        "unknown": fmt(st.get("unknown", 0)), "members": fmt(len(members)),
    }
    gen = s["generated_at"][:10]
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    want["as_of"] = "%s %d, %s" % (months[int(gen[5:7]) - 1], int(gen[8:10]), gen[:4])
    pending = []
    for k in ("crosswalk_variants", "sunset_laws", "sunset_laws_dated", "sunset_dates_passed", "reports_total", "reports_without_doris",
              "reports_amending_existing", "duty_distinct_sentences"):
        if k in s:
            want[k] = fmt(s[k])
        else:
            pending.append(k)
    if "reports_total" in s and "reports_without_doris" in s:
        want["reports_without_doris_pct"] = "%d%%" % round(100 * s["reports_without_doris"] / s["reports_total"])
    lc = json.loads((IMPL / "data/report_filings.json").read_text(encoding="utf-8")).get("law_crosscheck") or {}
    for src, k in (("mandates_traced", "doris_traced"), ("laws_in_both", "doris_laws"), ("relabelled_laws", "doris_relabelled")):
        if src in lc:
            want[k] = fmt(lc[src])
        else:
            pending.append(k)
    # the page says this tracker holds a record on every law DORIS names (Dec 22 2026: the one
    # gap, Local Law 152 of 2023, is an amending-only law read under the creating laws); any gap makes that sentence wrong
    if lc and lc.get("coverage_gaps") != []:
        fail(IMPL / "methodology/index.html", 1, "DORIS coverage gaps are now %r; the methodology sentence says there are none" % lc.get("coverage_gaps"))
    path = IMPL / "methodology/index.html"
    text = path.read_text(encoding="utf-8")
    for m in re.finditer(r'<span data-sum="(\w+)"><!-- static:([\w-]+):start -->\n?(.*?)\n?<!-- static:\2:end --></span>', text, re.S):
        key, mid, val = m.group(1), m.group(2), m.group(3).strip()
        ln = line_of(text, m.start())
        if not re.fullmatch(r"meth-" + key.replace("_", "-") + r"(-\d+)?", mid):
            fail(path, ln, "span data-sum=%s is bound to marker %s, not meth-%s" % (key, mid, key.replace("_", "-")))
            continue
        if key in ("type_lead", "type_rest"):
            if "type_counts" not in s:
                if "type_counts" not in pending:
                    pending.append("type_counts")
            continue
        if want.get(key) is None:
            if key not in pending:
                pending.append(key)
            continue
        if val == want[key]:
            ok()
        else:
            fail(path, ln, "span %s shows %r but summary.json/council_members.json give %r" % (key, val, want[key]))
    if pending:
        print("PENDING: summary.json has no %s yet; the page keeps its text for those spans" % ", ".join(sorted(pending)))
    # fiscal methodology
    fm = (T / "fiscal/methodology/index.html")
    ft = fm.read_text(encoding="utf-8")
    recs = json.loads((T / "fiscal/data/fiscal_impacts.json").read_text(encoding="utf-8"))["records"]
    laws = json.loads((IMPL / "data/laws.json").read_text(encoding="utf-8"))
    laws = laws["laws"] if isinstance(laws, dict) else laws
    ids = {str(l["matter_id"]) for l in laws}
    nz = {str(r["matter_id"]) for r in recs if str(r["matter_id"]) in ids and any(r.get(k) for k in ("total_expenditure", "total_revenue", "total_capital", "net_fiscal_impact"))}
    fwant = {"laws_with_statement": fmt(len(nz)), "laws_in_scope": fmt(len(ids)), "state_bills": fmt(sum(1 for r in recs if not r.get("legistar_url")))}
    enacted = [r for r in recs if r.get("status_bucket") == "enacted"]
    fwant["enacted_bills"] = fmt(len(enacted))
    fwant["rev_bills"] = fmt(sum(1 for r in enacted if (r.get("net_fiscal_impact") or 0) > 0))
    for m in re.finditer(r'<span data-sum="(\w+)"><!-- static:([\w-]+):start -->\n?(.*?)\n?<!-- static:\2:end --></span>', ft, re.S):
        key, val = m.group(1), m.group(3).strip()
        if val == fwant.get(key):
            ok()
        else:
            fail(fm, line_of(ft, m.start()), "span %s shows %r but fiscal_impacts.json/laws.json give %r" % (key, val, fwant.get(key)))
    # the "2,100+" floor in the description must stay true
    mt = path.read_text(encoding="utf-8")
    fl = re.search(r"([\d,]+)\+ enacted local laws", mt)
    if fl and int(fl.group(1).replace(",", "")) > len(laws):
        fail(path, line_of(mt, fl.start()), "description floor %s+ exceeds the %d laws in laws.json" % (fl.group(1), len(laws)))


# ------------------------------------------------------------ consistency (c)
CONSISTENT = {
    "duties": [("implementation", "home-obs"), ("implementation/agency-workload", "aw-obs"), (".", "hub-obl-duties"), ("implementation/methodology", "meth-duties")],
    "laws with duties": [("implementation/agency-workload", "aw-laws"), ("implementation/obligations-table", "ot-laws"), (".", "hub-obl-laws")],
    "agencies with duties": [("implementation", "home-agencies"), ("implementation/agency-workload", "aw-agencies"), ("implementation/obligations-table", "ot-agencies"), (".", "hub-obl-agencies")],
    "powers": [("implementation/powers", "pw-powers"), ("implementation/powers/agency-powers", "ap-powers"), (".", "hub-pow-powers")],
    "laws with powers": [("implementation/powers", "pw-laws"), ("implementation/powers/agency-powers", "ap-laws"), ("implementation/powers-table", "pt-laws"), (".", "hub-pow-laws")],
    "agencies with powers": [("implementation/powers", "pw-agencies"), ("implementation/powers/agency-powers", "ap-agencies"), ("implementation/powers-table", "pt-agencies"), (".", "hub-pow-agencies")],
    "fiscal records": [(".", "hub-fiscal-bills"), ("fiscal", "results-count")],
    "agencies and bodies": [(".", "hub-agencies"), ("agencies", "agencies-directory")],
    "council members": [(".", "hub-members"), ("implementation/methodology", "meth-members"), ("council-members", "members-browse")],
}


def first_number(k, v):
    if k == "results-count":
        return re.findall(r"<strong>([\d,]+)</strong>", v)[-1]
    if k == "agencies-directory":
        return re.search(r'sp-num">([\d,]+)<', v).group(1)
    if k == "members-browse":
        return re.search(r"of ([\d,]+) members", v).group(1)
    return re.sub(r"\D", "", v) and v.strip()


def check_consistency():
    for name, refs in CONSISTENT.items():
        vals = {}
        for page, k in refs:
            pg = T / page / "index.html" if page != "." else T / "index.html"
            b = blocks(pg)
            if k not in b:
                fail(pg, 1, "consistency group %r: marker %s not found" % (name, k))
                continue
            vals[(page, k)] = first_number(k, b[k])
        if len(set(vals.values())) > 1:
            fail("consistency", 0, "%s differs across pages: %s" % (name, vals))
        else:
            ok()


# ------------------------------------------------------------------ links (d)
EXTERNAL = ("/members/",)
HREF = re.compile(r"""(?:href|src)=["']([^"'#][^"']*)["']""")
JSPATH = re.compile(r"""['"]((?:\.\./|\./|/(?:tools|assets)/)[\w./-]*)(?:[?#][^'"]*)?['"]""")


def resolves(page_dir, ref):
    ref = ref.split("?")[0].split("#")[0]
    if not ref or ref.startswith(("http:", "https:", "mailto:", "tel:", "javascript:", "data:", "//")) or "{" in ref or "${" in ref:
        return True
    if ref.startswith(EXTERNAL):
        return True
    base = REPO / ref.lstrip("/") if ref.startswith("/") else (page_dir / ref)
    base = Path(os.path.normpath(base))
    if ref.endswith("/") or base.is_dir():
        return (base / "index.html").is_file() or base.is_dir() and not ref.endswith("/")
    return base.is_file()


def check_links():
    for pg in PAGES:
        text = pg.read_text(encoding="utf-8")
        # drop the visible-HTML parts that are static snapshots? they are real links too, keep them
        for m in HREF.finditer(text):
            if not resolves(pg.parent, m.group(1)):
                fail(pg, line_of(text, m.start()), "dead internal link %s" % m.group(1))
            else:
                ok()
        for sm in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", text, re.S):
            for m in JSPATH.finditer(sm.group(1)):
                ref = m.group(1)
                if not resolves(pg.parent, ref):
                    fail(pg, line_of(text, sm.start(1) + m.start()), "dead JS-built path %s" % ref)
                else:
                    ok()


# ------------------------------------------------------------- csv, ?v= (e, f)
def check_downloads():
    for pg in PAGES:
        text = pg.read_text(encoding="utf-8")
        for m in re.finditer(r"<(a|button)\b([^>]*)>(.*?)</\1>", text, re.S):
            label = re.sub(r"<[^>]+>|\s+", " ", m.group(3)).strip()
            attrs = m.group(2)
            bad = (re.search(r"\.csv\b", attrs) or re.search(r"\bdownload\b", attrs) or "CSV" in label
                   or (re.search(r"download", label, re.I) and label.strip() != "Download PNG"))
            if bad:
                fail(pg, line_of(text, m.start()), "data download or CSV link %r" % (label or attrs)[:60])
            else:
                ok()


def check_versions():
    seen = {"tracker-switch.js": {}, "multiselect.js": {}}
    for pg in PAGES:
        text = pg.read_text(encoding="utf-8")
        for name in seen:
            for m in re.finditer(re.escape(name) + r"\?v=(\w+)", text):
                seen[name].setdefault(m.group(1), []).append((pg, line_of(text, m.start())))
    for name, vs in seen.items():
        if len(vs) > 1:
            top = max(vs, key=lambda v: len(vs[v]))
            for v, locs in vs.items():
                if v != top:
                    for pg, ln in locs:
                        fail(pg, ln, "%s?v=%s but most pages load ?v=%s" % (name, v, top))
        else:
            ok()


# ------------------------------------------------------ prose, manual (a)
def check_prose():
    for pg in PAGES:
        for ln, n, ctx in prose_numbers(pg) + js_copy_numbers(pg):
            fail(pg, ln, "frozen number %s in prose (%r); fill it from the data or allowlist it with a reason" % (n, ctx))
        ok()


def sha12(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def check_manual():
    for page, fact, src, sha, reviewed in MANUAL_FACTS:
        pg = T / page / "index.html"
        norm = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", pg.read_text(encoding="utf-8")))
        norm = re.sub(r"\s+", " ", norm).replace(" ,", ",").replace(" .", ".").replace(" )", ")")
        want = re.sub(r"\s+", " ", fact)
        if want not in norm:
            fail(pg, 1, "manual fact text not found on the page: %r" % fact[:60])
            continue
        cur = sha12(REPO / src)
        if cur != sha:
            fail(pg, 1, "manual fact %r: %s changed since %s (sha %s, now %s); recheck the text, then update sha and reviewed" % (fact[:40], src, reviewed, sha, cur))
        else:
            ok()
    print("manual facts, recheck when the source changes: %d" % len(MANUAL_FACTS))
    for page, fact, src, sha, reviewed in MANUAL_FACTS:
        print("  %s | %s | %s (reviewed %s)" % (page, fact[:48], src.split("/")[-1], reviewed))


def blank(m):
    return " " * len(m.group(0))   # same length, so offsets still give line numbers


# one JS token: comment, string, template opener, regex candidate, brace, word, or any other character
JS_TOKEN = re.compile(r"""(?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))|(?P<str>'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
                      r"""|(?P<tick>`)|(?P<word>[\w$]+)|(?P<space>\s+)|(?P<other>.)""", re.S)
JS_REGEX = re.compile(r"/(?:[^/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*")
BEFORE_REGEX = set("(,=:[!&|?{};+-*%<>^~}") | {"", "return", "typeof", "case", "in", "of", "else", "do", "void", "delete", "new"}


def js_scan(js, i, out, nested):
    """Walk code from i, appending (offset, literal) to out; inside a ${...} (nested) stop after its closing brace."""
    last, depth = "", 0
    while i < len(js):
        if js[i] == "/" and js[i + 1: i + 2] not in ("/", "*") and last in BEFORE_REGEX:
            rx = JS_REGEX.match(js, i)
            if rx:
                i, last = rx.end(), ")"
                continue
        m = JS_TOKEN.match(js, i)
        kind, tok, i = m.lastgroup, m.group(0), m.end()
        if kind in ("comment", "space"):
            continue
        if kind == "str":
            out.append((m.start(), tok[1:-1]))
        elif kind == "tick":
            i = js_template(js, i, out)
        elif tok == "{":
            depth += 1
        elif tok == "}":
            if nested and not depth:
                return i
            depth -= 1
        last = ")" if kind in ("str", "tick") else tok
    return i


def js_template(js, i, out):
    """A template literal from just after its backtick: its own text (each ${...} becomes a space), then what is nested."""
    start, parts = i - 1, []
    while i < len(js) and js[i] != "`":
        if js[i] == "\\":
            parts.append(js[i: i + 2])
            i += 2
        elif js.startswith("${", i):
            parts.append(" ")
            i = js_scan(js, i + 2, out, True)
        else:
            parts.append(js[i])
            i += 1
    out.append((start, "".join(parts)))
    return i + 1


def js_literals(js):
    """(offset, literal) for every string literal in a script; comments and regex literals are skipped."""
    out = []
    js_scan(js, 0, out, False)
    return sorted(out)


PLAIN = re.compile(r"[\w./#?=&:%+-]*")   # identifiers, paths, keys: not reader-facing


def check_tracker_name():
    """The tracker is the Duties Tracker (renamed Dec 5 2026). URLs and data keys keep the old word
    (obligations-table, obligations.json, obligation_id); nothing a reader sees may."""
    word = re.compile(r"obligation", re.I)
    for pg in PAGES + [T / "assets/tracker-switch.js", REPO / "assets/site.js"]:
        text = pg.read_text(encoding="utf-8")
        hits = []
        if pg.suffix == ".html":
            body = re.sub(r"<!--.*?-->", blank, text, flags=re.S)
            body = re.sub(r"<(script|style)\b.*?</\1>", blank, body, flags=re.S)
            for m in re.finditer(r'\b(content|title|placeholder|aria-label|alt)="([^"]*)"', body):
                if word.search(m.group(2)) and not m.group(2).startswith(("http", "/")):
                    hits.append((m.start(), m.group(2)))
            vis = re.sub(r"<[^>]*>", blank, body)
            hits += [(m.start(), vis[max(0, m.start() - 30):m.end() + 20]) for m in word.finditer(vis)]
            scripts = [(m.start(2), m.group(2)) for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", text, re.S)]
        else:
            scripts = [(0, text)]
        for off, js in scripts:
            for pos, lit in js_literals(js):
                shown = re.sub(r"\$\{[^}]*\}|<[^>]*>", " ", lit)
                if word.search(shown) and not PLAIN.fullmatch(lit.strip()):
                    hits.append((off + pos, lit))
        if hits:
            for pos, s in hits[:5]:
                fail(pg, line_of(text, pos), "old tracker word in reader-facing text: %r" % re.sub(r"\s+", " ", s)[:70])
        else:
            ok()


def check_profiles_in_step():
    """h  the agency and member profiles were rebuilt from the same tracker data the pages show (rebuild_profiles.sh);
    stale profiles make the Agencies page disagree with the tracker bars."""
    s = json.loads((IMPL / "data/summary.json").read_text())
    cov = json.loads((T / "data/agencies.json").read_text()).get("coverage") or {}
    for label, got, want in (("duties", cov.get("obligation_total"), s.get("duties")),
                             ("powers", cov.get("power_total"), s.get("powers"))):
        if got != want:
            fail("data/agencies.json", 1, "profiles built from %s %s, trackers hold %s: run pipeline/rebuild_profiles.sh" % (got, label, want))
        else:
            ok()


def check_sponsor_names():
    """i  the fiscal pages group prime sponsors by member: data/prime_sponsors.json and agency-fiscal-impact/data.json
    equal a fresh run of pipeline/fiscal_sponsor_names.py, and no display name still carries a "(Speaker)" suffix."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "pipeline"))  # the resolver and roster of this checkout
    import fiscal_sponsor_names
    recs = json.loads((T / "fiscal" / "data/fiscal_impacts.json").read_text())["records"]
    want, _ = fiscal_sponsor_names.sponsor_display_map(recs)
    stored_path = T / "fiscal" / "data/prime_sponsors.json"
    stored = json.loads(stored_path.read_text()).get("names", {}) if stored_path.exists() else {}
    if stored != want:
        fail("fiscal/data/prime_sponsors.json", 1, "sponsor names differ from a fresh build on %d bills: run pipeline/regenerate_agency_data.py"
             % sum(1 for k in set(want) | set(stored) if want.get(k) != stored.get(k)))
    else:
        ok()
    chart = json.loads((T / "fiscal" / "agency-fiscal-impact/data.json").read_text())["records"]
    bad = [r.get("matter_id") for r in chart if r.get("prime_sponsor") and r["prime_sponsor"] != want.get(str(r.get("matter_id")))]
    if bad:
        fail("fiscal/agency-fiscal-impact/data.json", 1, "%d chart records carry a sponsor name that differs from the resolved one (first: %s)" % (len(bad), bad[0]))
    else:
        ok()
    left = sorted({v for v in want.values() if "(speaker" in v.lower()})
    if left:
        fail("fiscal/data/prime_sponsors.json", 1, "display names still split a member: %s" % ", ".join(left))
    else:
        ok()


# ------------------------------------------------------------ copy checks (j, k, l)
PUNCT = re.compile("[;\u2014]|--")
DESCRIPTIONS = ("description", "og:description", "twitter:description")


ATTR = r"""\b(?:%s)=(?:"([^"]*)"|'([^']*)')"""
COPY_ATTR = re.compile(ATTR % "title|placeholder|aria-label|alt")


def meta_descriptions(body):
    """(offset, decoded content) of every description meta tag."""
    for m in re.finditer(r"<meta\b[^>]*>", body):
        key = re.search(ATTR % "name|property", m.group(0))
        val = re.search(ATTR % "content", m.group(0))
        if key and val and (key.group(1) or key.group(2)) in DESCRIPTIONS:
            yield m.start(), html.unescape(val.group(1) or val.group(2) or "")


def punctuated(s):
    """True when a piece of copy (entities decoded) holds banned punctuation; URLs are not copy."""
    return bool(PUNCT.search(re.sub(r"https?://\S+", " ", s)))


def placeholder(before, part, after):
    """True for a "\u2014" that is the only content of its element or string (an empty value). before and after are the
    tags on either side, None at an end of the string."""
    if part.strip() != "\u2014":
        return False
    if before is None and after is None:
        return part == "\u2014"   # " \u2014 " is a separator between two values
    opened = re.match(r"<([\w-]+)", before or "")
    return bool(opened and after and re.match(r"</%s\s*>" % opened.group(1), after))


def markup_hits(s):
    """(offset, text) for each run of text between tags that holds banned punctuation."""
    tags = list(re.finditer(r"<[^>]*>", s))
    before, start = None, 0
    for tag in tags + [None]:
        seg = s[start: tag.start() if tag else len(s)]
        part = html.unescape(seg)
        if punctuated(part) and not placeholder(before, part, tag.group(0) if tag else None):
            yield start + len(seg) - len(seg.lstrip()), seg.strip()
        if tag:
            before, start = tag.group(0), tag.end()


CSS_PROP = (r"(?:--[\w-]+|(?:align|animation|background|border|bottom|box|color|cursor|display|fill|flex|float|font|gap|grid|"
            r"height|justify|left|letter|line|list|margin|max|min|opacity|outline|overflow|padding|pointer|position|right|"
            r"stroke|text|top|transform|transition|vertical|visibility|white|width|word|z)(?:-[a-z]+)*)")
# whole declarations, or the fragment a concatenation leaves: a value's tail ("%;background:", ";color:", 'px;">')
CSS = re.compile(r"""\s*(?:(?:[\d.]*(?:%%|px|em|rem|vh|vw|s|deg)?|\))\s*;)?(?:\s*%s\s*:[^;:<>"]*(?:;|$|(?=")))*\s*(?:["']\s*/?>(?:</?[\w-]+>)*)?\s*""" % CSS_PROP)
CSS_TAIL = re.compile(r"\s*(?:%|px|\))\s*;")
# the same fragment when it closes its tag and reader text follows (';font-weight:600">Overdue</span>')
CSS_LEAD = re.compile(r"""\s*(?:(?:[\d.]*(?:%%|px|em|rem|vh|vw|s|deg)?|\))\s*;)?(?:\s*%s\s*:[^;:<>"]*(?:;|(?=")))*\s*["']\s*/?>""" % CSS_PROP)


def js_copy_hit(lit):
    """True when a JS string literal shows a reader banned punctuation."""
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), lit)
    s = re.sub(r"""\\(['"`\\])""", r"\1", s)
    s = re.sub(r"""<code\b.*?</code>|style=(?:"[^"]*"?|'[^']*'?)|var\(--[\w-]+\)""", " ", s)
    if any(punctuated(v) and v != "\u2014" for v in (html.unescape(m.group(1) or m.group(2) or "") for m in COPY_ATTR.finditer(s))):
        return True
    if CSS.fullmatch(s) and (":" in s or CSS_TAIL.match(s)):
        return False
    lead = CSS_LEAD.match(s)
    if lead and (":" in lead.group(0) or CSS_TAIL.match(s)):
        s = s[lead.end():]
    return next(markup_hits(s), None) is not None


def check_copy_punctuation():
    for pg in PAGES:
        text = pg.read_text(encoding="utf-8")
        # a law's own words, printed by a snapshot builder in a quote element, are not our copy
        body = BLOCK.sub(lambda b: re.sub(r'<div class="(?:tl|ob|detail)-quote">[^<]*</div>', blank, b.group(0)), text)
        body = re.sub(r"<!--.*?-->", blank, body, flags=re.S)
        body = re.sub(r"<(script|style|title|code)\b.*?</\1>", blank, body, flags=re.S)
        hits = [(pos, s) for pos, s in meta_descriptions(body) if punctuated(s) and s != "\u2014"]
        for m in COPY_ATTR.finditer(body):
            v = html.unescape(m.group(1) or m.group(2) or "")
            if punctuated(v) and v != "\u2014":
                hits.append((m.start(), v))
        hits += markup_hits(body)
        for sm in re.finditer(r"<script\b([^>]*)>(.*?)</script>", text, re.S):
            if "ld+json" in sm.group(1):
                continue
            js = sm.group(2)
            for pos, lit in js_literals(js):
                at = sm.start(2) + pos
                if PLAIN.fullmatch(lit.strip()):
                    continue
                if text[text.rfind("\n", 0, at) + 1: at].lstrip().startswith("document.title"):
                    continue   # a title separator
                # a bare dash string glued between two values ("a + '\u2014' + b") is not an empty-value placeholder
                joined = (lit in ("\u2014", "\\u2014") and js[:pos].rstrip().endswith("+")
                          and js[pos + len(lit) + 2:].lstrip().startswith("+"))
                if joined or js_copy_hit(lit):
                    hits.append((at, lit))
        if hits:
            for pos, s in hits:
                fail(pg, line_of(text, pos), "semicolon, em dash or double hyphen in copy: %r" % re.sub(r"\s+", " ", s)[:90])
        else:
            ok()


# criteria.md ruling tag -> the sentence fragment that states it on the Duties methodology page
REQUIRED_METHODOLOGY_PHRASES = {
    "X-01": "seats on a board",
    "X-02": "contents are one record",
    "X-05": "Appointing a board's members is a duty",
    "X-06": "is not a deadline",
    "X-08": "Naming a street creates no record",
    "X-09": "the city contracting agency",
    "X-10": "How a board runs itself creates no record",
    "X-11": "follow the calendar",
    "X-20": "is the applicant's own act",
    "X-21": "lets a City body do something it could not do before",
    "X-22": "is part of the reporting duty",
}
NOT_READER_FACING = {"X-03", "X-04", "X-07", "X-12", "X-13", "X-14", "X-15", "X-16", "X-17"}


def check_methodology_covers_rulings():
    path = IMPL / "methodology/index.html"
    body = re.sub(r"<!--.*?-->|<(script|style)\b.*?</\1>", " ", path.read_text(encoding="utf-8"), flags=re.S)
    norm = " ".join(html.unescape(re.sub(r"<[^>]+>", "", body)).split()).lower()
    for tag, phrase in REQUIRED_METHODOLOGY_PHRASES.items():
        if phrase.lower() in norm:
            ok()
        else:
            fail(path, 1, "ruling %s is not stated: phrase %r missing" % (tag, phrase))
    crit = (T / "quality/criteria.md").read_text(encoding="utf-8")
    tags = {}   # tag -> offset; one bracket may hold several ("[X-17, X-18]")
    for group in re.finditer(r"\[[^\[\]\n]*X-\d+[^\[\]\n]*\]", crit):
        for tag in re.findall(r"X-\d+[a-z]?", group.group(0)):
            tags.setdefault(tag, group.start())
    new = sorted(set(tags) - set(REQUIRED_METHODOLOGY_PHRASES) - NOT_READER_FACING)
    for tag in new:
        fail("tools/legislation/quality/criteria.md", line_of(crit, tags[tag]),
             "ruling %s is in neither REQUIRED_METHODOLOGY_PHRASES nor NOT_READER_FACING" % tag)
    if not new:
        ok()


# exact sentence -> why the absolute is true
ALLOWED_ABSOLUTES = {
    "Every council member, measured by their legislation":
        "council_members.json covers all 51 districts in every year 2014 to 2026 (earlier terms and district moves are in its notes)",
    "A legislation profile for every NYC Council member since 2014: sponsored bills, fiscal impacts, agency duties created, "
    "searchable by name and filterable by session, party, borough, and district, with a district map view.":
        "same roster coverage as the council-members h1",
    "A legislation profile for every NYC Council member since 2014: sponsored bills, fiscal impacts, and agency duties created.":
        "same roster coverage as the council-members h1",
    "Members get four tools built on the NYC Council Legislation Trackers: answers to questions from the tracker records, "
    "monthly email alerts, a brief for every council district, and a watchlist of changes.":
        "the district brief page lists districts 1 to 51 and member_context.json holds all 51",
    "Answers from the tracker records, monthly email alerts, a brief for every council district, and a watchlist of what changed.":
        "the district brief page lists districts 1 to 51 and member_context.json holds all 51",
}


def ld_descriptions(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "description" and isinstance(v, str):
                yield v
            else:
                yield from ld_descriptions(v)
    elif isinstance(node, list):
        for v in node:
            yield from ld_descriptions(v)


def check_absolute_claims():
    for pg in PAGES:
        text = pg.read_text(encoding="utf-8")
        body = re.sub(r"<!--.*?-->", blank, text, flags=re.S)
        copy = list(meta_descriptions(body))
        for m in re.finditer(r"<h1\b[^>]*>(.*?)</h1>", body, re.S):
            copy.append((m.start(), html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\b[^>]*>", " ", m.group(1))))))
        for sm in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', body, re.S):
            copy += [(sm.start(), d) for d in ld_descriptions(json.loads(sm.group(1)))]
        bad = False
        for pos, s in copy:
            for sentence in re.split(r"(?<=[.!?])\s+", " ".join(s.split())):
                if re.search(r"\b(every|never)\b", sentence, re.I) and sentence not in ALLOWED_ABSOLUTES:
                    bad = True
                    fail(pg, line_of(text, pos), "unproven absolute in description or h1: %r" % sentence)
        if not bad:
            ok()


def main():
    check_markers()
    tmp = rebuild()
    try:
        check_rebuild(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    check_bindings()
    check_consistency()
    check_links()
    check_downloads()
    check_versions()
    check_prose()
    check_manual()
    check_profiles_in_step()
    check_sponsor_names()
    check_tracker_name()
    check_copy_punctuation()
    check_methodology_covers_rulings()
    check_absolute_claims()
    print("%d passed, %d failed, %d warnings" % (passed, failed, warned))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
