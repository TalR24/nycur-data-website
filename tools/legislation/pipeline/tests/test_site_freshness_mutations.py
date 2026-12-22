"""Mutation test for test_site_freshness.py: the test must pass on a clean scratch copy and fail on each single change.

    python3 tools/legislation/pipeline/tests/test_site_freshness_mutations.py

Works on a scratch copy of the pages (data and scripts are symlinked read-only); the real files are never written.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REPO = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
T = REPO / "tools" / "legislation"
TEST = T / "pipeline/tests/test_site_freshness.py"


def scratch():
    s = Path(tempfile.mkdtemp(prefix="mut_"))
    (s / "seo").mkdir()
    shutil.copy(REPO / "CNAME", s / "CNAME")
    shutil.copy(REPO / "seo/static_snapshot.py", s / "seo/static_snapshot.py")
    (s / "pipeline").mkdir()
    shutil.copy(REPO / "pipeline/build_fiscal_static_snapshots.py", s / "pipeline/build_fiscal_static_snapshots.py")
    for pg in T.rglob("index.html"):
        d = s / pg.relative_to(REPO)
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(pg, d)
    (s / "tools/legislation/fiscal/agency-fiscal-impact").mkdir(parents=True, exist_ok=True)
    shutil.copy(T / "fiscal/agency-fiscal-impact/data.json", s / "tools/legislation/fiscal/agency-fiscal-impact/data.json")
    for entry in REPO.iterdir():   # root-level assets, so /assets and /favicon.svg links resolve
        if entry.name not in ("tools", "seo", "pipeline", "CNAME", ".git") and not (s / entry.name).exists():
            os.symlink(entry, s / entry.name)
    for entry in (REPO / "tools").iterdir():
        if entry.name != "legislation" and not (s / "tools" / entry.name).exists():
            os.symlink(entry, s / "tools" / entry.name)
    for rel in ("assets", "data", "quality", "fiscal/data", "implementation/data", "implementation/pipeline"):
        os.symlink(T / rel, s / "tools/legislation" / rel)
    return s


def run(s):
    r = subprocess.run([sys.executable, str(TEST), str(s)], capture_output=True, text=True)
    return r.returncode, r.stdout


def mutate(s, page, old, new, count=1):
    p = s / "tools/legislation" / page / "index.html" if page != "." else s / "tools/legislation/index.html"
    t = p.read_text(encoding="utf-8")
    assert old in t, (page, old[:50])
    p.write_text(t.replace(old, new, count), encoding="utf-8")


import json
_S = json.loads((T / "implementation/data/summary.json").read_text(encoding="utf-8"))
D, D1 = "{:,}".format(_S["duties"]), "{:,}".format(_S["duties"] + 1)
L, L_OTHER = "{:,}".format(_S["laws"]), "{:,}".format(_S["laws_with_duties"])
MUTATIONS = [
    ("filled number off by one (aw-obs +1)", "implementation/agency-workload", ">\n%s\n<!-- static:aw-obs:end" % D, ">\n%s\n<!-- static:aw-obs:end" % D1),
    ("frozen number added to prose", "council-members", "<main>", "<main><p>The tracker covers 1,234 laws.</p>"),
    ("number swapped to another real value (home-laws -> the laws-with-duties count)", "implementation", ">\n%s\n<!-- static:home-laws:end" % L, ">\n%s\n<!-- static:home-laws:end" % L_OTHER),
    ("dead internal link", "implementation/deadline-timeline", 'href="../law/?law=', 'href="../lawz/?law='),
    ("dead link built inside a JS string (row link)", "implementation/obligations-table", 'href="../law/?law=\' + encodeURIComponent(o.matter_id)', 'href="../lawz/?law=\' + encodeURIComponent(o.matter_id)'),
    ("dead JS-built data path (fetch)", "implementation/obligations-table", "loadFolded('../data/obligations.json'", "loadFolded('../datax/obligations.json'"),
    ("CSV link added", "fiscal", "<!-- TABLE -->", '<a href="/members/bills.csv">Download CSV</a><!-- TABLE -->'),
    ("download button added", "council-members", "<main>", '<main><button class="c-action-btn">Download data</button>'),
    ("mismatched ?v= of multiselect.js", "implementation/agency-workload", "multiselect.js?v=3", "multiselect.js?v=2"),
    ("emptied marker", "implementation", "<!-- static:home-agency:start -->", "<!-- static:home-agency:start --><!-- static:home-agency:end -->\n<!-- static:home-agency:start -->", ),
    ("unbalanced marker (end comment removed)", "implementation/powers", "<!-- static:pw-powers:end -->", ""),
    ("span bound to the wrong key", "implementation/methodology", 'data-sum="never"', 'data-sum="overdue"'),
    ("DORIS relabelled-laws fill edited (69 -> 70)", "implementation/methodology", "<!-- static:meth-doris-relabelled:start -->\n69\n", "<!-- static:meth-doris-relabelled:start -->\n70\n"),
    ("stale data number next to a year in prose", "implementation", "</body>", "<p>The tracker holds 8,303 duties from laws enacted since 2014.</p></body>"),
    ("stale number inside a backtick JS template literal", "implementation", "</body>", "<script>function f() { return `The tracker now lists 8,303 duties for every agency`; }</script></body>"),
    ("made-up dollar total in fiscal prose", "fiscal", "</body>", "<p>Council bills would cost the city $4.5 billion a year in total.</p></body>"),
    ("old tracker name back in prose", "implementation", "</body>", "<p>See the Obligations Tracker for the full list.</p></body>"),
    ("old tracker word in a JS-built label", "implementation/agency-workload", "</body>", "<script>function g(n) { return n + ' obligations due'; }</script></body>"),
    ("old tracker word in a meta description", "implementation/powers", "</head>", '<meta name="twitter:description" content="Every obligation a law places on an agency."></head>'),
    ("cross-page: hub duties differ from the workload page", ".", ">\n%s\n<!-- static:hub-obl-duties:end" % D, ">\n%s\n<!-- static:hub-obl-duties:end" % D1),
    # (name, page, old, new, text the new FAIL line must hold)
    ("semicolon in visible copy", "council-members", "<main>", "<main><p>Members are listed below; pick one.</p>", "semicolon, em dash"),
    ("em dash in a JS reader string", "implementation", "</body>", "<script>function h() { return 'Duties due \u2014 listed by agency'; }</script></body>", "semicolon, em dash"),
    ("required methodology phrase removed", "implementation/methodology", "is not a deadline", "is a deadline", "ruling X-06 is not stated"),
    ("new ruling tag in criteria.md", None, None, "\n- A new ruling [X-99].\n", "ruling X-99 is in neither"),
    ('"every" in a meta description', "implementation/agency-workload", "</head>", '<meta name="description" content="We check every clause."></head>', "We check every clause."),
]


def fails(out):
    """FAIL lines without line numbers, so an inserted line does not make an old failure look new."""
    return Counter(re.sub(r"^(FAIL: [^:]+):\d+", r"\1", l) for l in out.splitlines() if l.startswith("FAIL"))


def main():
    s = scratch()
    try:
        code, out = run(s)
        print("clean copy: exit %d (%s)" % (code, out.strip().splitlines()[-1]))
        clean_ok, base = code == 0, fails(out)
    finally:
        shutil.rmtree(s, ignore_errors=True)
    failures = 0
    for name, page, old, new, *expect in MUTATIONS:
        s = scratch()
        try:
            if name.startswith("emptied marker"):
                p = s / "tools/legislation/implementation/index.html"
                t = p.read_text(encoding="utf-8")
                t = re.sub(r"(<!-- static:home-agency:start -->).*?(<!-- static:home-agency:end -->)", r"\1\n\n\2", t, flags=re.S)
                p.write_text(t, encoding="utf-8")
            elif page is None:   # criteria.md: swap the scratch tree's quality symlink for a real copy first
                q = s / "tools/legislation/quality"
                q.unlink()
                shutil.copytree(T / "quality", q)
                with open(q / "criteria.md", "a", encoding="utf-8") as f:
                    f.write(new)
            else:
                mutate(s, page, old, new)
            code, out = run(s)
            added = list((fails(out) - base).elements())   # only failures the clean copy does not already have
            caught = code == 1 and any(not expect or expect[0] in l for l in added)
            print("%-62s -> %s %s" % (name, "caught" if caught else "MISSED", (added or [""])[0][:110]))
            failures += caught
        finally:
            shutil.rmtree(s, ignore_errors=True)
    print("%d of %d mutations failed the test; clean copy %s" % (failures, len(MUTATIONS), "passed" if clean_ok else "FAILED"))
    sys.exit(0 if clean_ok and failures == len(MUTATIONS) else 1)


if __name__ == "__main__":
    main()
