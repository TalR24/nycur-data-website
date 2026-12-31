#!/usr/bin/env python3
"""Pre-render the static blocks of the NYS duties/, powers/, deadlines/, public-bodies/ and legislators/ pages (hero line, result count, first 25 rows,
methodology note, and the methodology page's figures) from data/site/ and quality/gold_score.json, so crawlers that skip JavaScript see real content.
Mirrors the markup and labels the pages' own JS builds; the JS replaces the blocks on load.

    python3 tools/nys-legislation/pipeline/build_site_snapshots.py

No network, no model calls, idempotent. Uses the same marker helper as the NYC builder
(tools/legislation/implementation/pipeline/build_static_snapshots.py, via seo/static_snapshot.py)."""
import json
import sys
from html import escape
from urllib.parse import quote
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent            # nys_legislation_trackers/
REPO = next(p for p in HERE.parents if (p / "CNAME").is_file())                                 # data_website/
sys.path.insert(0, str(REPO / "seo"))
from static_snapshot import inject  # noqa: E402
import build_deadlines  # noqa: E402

SITE = HERE / "data" / "site"
PAGE_SIZE = 25
MS_NOTE = "Multi-state compact body in which New York takes part"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
changed = []


def esc(s):
    return escape("" if s is None else str(s), quote=True)


def num(n):
    return f"{n:,}"


def put(path, block_id, html):
    if inject(path, block_id, html):
        changed.append(f"{Path(path).relative_to(REPO)}:{block_id}")


def fmt_date(iso):
    y, m, d = iso.split("-")
    return f"{MONTHS[int(m) - 1]} {int(d)}, {y}"


def kind_label(v):
    s = str(v).replace("_", " ")
    return s[:1].upper() + s[1:]


def row(r, laws, ag, has_deadline):
    law = laws.get(r["l"], {})
    full = (ag.get(r["a"]) or {}).get("full_name") or r["a"]
    year = str(law.get("session") or r["i"][:4])
    cell = ('<td class="agency-cell" title="%s">%s%s%s%s</td>' % (
        esc(r["a"] + ", " + full if full != r["a"] else r["a"]), esc(full),
        '<span class="agency-unit">%s</span>' % esc(r["au"]) if r.get("au") else "",
        '<span class="agency-unit note">%s</span>' % esc(r["hn"]) if r.get("hn") else "",
        '<span class="agency-unit note">%s</span>' % esc(MS_NOTE) if r.get("ms") else ""))
    dl = ""
    if has_deadline:
        text = fmt_date(r["dd"]) if r.get("dd") else (kind_label(r["dk"]) if r.get("dk") else "—")
        dl = '<td class="deadline-cell">%s%s</td>' % (esc(text), '<span class="recur-sub">%s</span>' % esc(r["rc"]) if r.get("rc") else "")
    file_no = "-".join(r["l"].split("-")[1:])
    return ('<tr class="data-row" data-id="%s">%s<td class="action-cell">%s</td>%s'
            '<td class="law-cell">%s<span class="file-no">%s</span></td><td class="meta-cell">%s</td></tr>'
            % (esc(r["i"]), cell, esc(r["s"]), dl, esc(law.get("law_number_display") or r["l"]), esc(file_no), esc(year)))


def method_note(summary, gold):
    pr = gold["precision_real"]["rate"] * 100
    rc = gold["recall"]["rate"] * 100
    return ('Claude read the marked text of each signed law and listed the duties and powers it creates or widens, and the pipeline '
            'then drops reprinted text, conditions, definitions, and duties of private parties before matching each actor to a '
            'standard list of public bodies. Two AI auditors check a blind sample of laws in each nightly audit. Across %s audited laws, '
            '%.1f%% of stored records are real duties or powers, and %.1f%% of the duties and powers in those laws are found. '
            '<a href="../methodology/">Read the methodology</a>'
            % (num(gold["gold_laws"]), pr, rc))


def deferred_long_laws():
    """Signed laws over the length limit with no stored record yet, from data/deferred_long.json minus laws with records. Dec 23 2026 (B273):
    it used to count only the laws the nightly draw could take, from a list each ingest overwrote with one session, and so printed 19 of 167."""
    keys = {x["key"] for x in json.load(open(HERE / "data" / "deferred_long.json"))["laws"]}
    ingested = {l["key"] for l in json.load(open(SITE / "laws.json"))}
    return len(keys - ingested - appropriation_bills())


def appropriation_bills():
    """Pure appropriation bills, left unread (Tal, Dec 23 2026); written by next_packet_batch.long_candidates."""
    p = HERE / "data" / "appropriation_bills.json"
    return set(json.load(open(p))["laws"]) if p.exists() else set()


def laws_read():
    """(signed laws, signed laws Claude has read). Answers live in the local cache, so the count is saved to data/laws_read.json for CI (Dec 24 2026:
    the methodology page used to print the laws with records as the laws read)."""
    signed = {l["key"] for f in (HERE / "data" / "signed").glob("20??.json") for l in json.load(open(f))}
    p, cache = HERE / "data" / "laws_read.json", HERE / "pipeline" / "cache" / "extracted"
    if cache.is_dir():
        n = len({f.stem for f in cache.glob("*.json")} & signed)
        json.dump({"laws_read": n}, open(p, "w"))
    return len(signed), json.load(open(p))["laws_read"]


def hub_cards(summary):
    """Nov 12 2026: live counts on the NYS hub's tracker cards."""
    path = HERE / "index.html"
    put(path, "hub-nys-duties", num(summary["duties"]))
    put(path, "hub-nys-laws", num(summary["laws"]))
    put(path, "hub-nys-powers", num(summary["powers"]))
    put(path, "hub-nys-agencies", num(summary["agencies"]))
    put(path, "hub-nys-legislators", num(summary["legislators"]))
    d = json.load(open(SITE / "deadlines_ahead.json"))
    put(path, "hub-nys-deadlines", num(sum(build_deadlines.group(r, d["as_of"])[0] in ("once", "repeats") for r in d["rows"])))


def methodology_page(summary, gold):
    path = HERE / "methodology" / "index.html"
    put(path, "meth-laws", num(summary["laws"]))
    put(path, "meth-gold-laws", num(gold["gold_laws"]))
    put(path, "meth-precision-real", "%.1f%%" % (gold["precision_real"]["rate"] * 100))
    put(path, "meth-precision-strict", "%.1f%%" % (gold["precision_strict"]["rate"] * 100))
    for name in ("meth-recall", "meth-recall-2"):
        put(path, name, "%.1f%%" % (gold["recall"]["rate"] * 100))
    put(path, "meth-dates", "%.1f%%" % (gold["effective_date_accuracy"]["rate"] * 100))
    signed, read = laws_read()
    put(path, "meth-signed", num(signed))
    put(path, "meth-read", num(read))
    n = deferred_long_laws()
    if n is not None:
        put(path, "meth-deferred", f"{num(n)} of them {'has' if n == 1 else 'have'} no records yet." if n else "")
        put(path, "meth-appropriations", num(len(appropriation_bills())))


def bill_figures():
    """Dec 2 2026: the hub and Bill Explorer headline numbers, from data/bills/{session}.json. A bill is a row with
    is_resolution false; "ended in committee" is status IN_ASSEMBLY_COMM or IN_SENATE_COMM. The explorer figures cover the
    completed sessions (every session except the newest, which is still running); the hub figures cover every session.
    Reproduces the original 154,441 bills, 123,410 in committee and 79.9% for the 2009 to 2024 sessions."""
    files = sorted((HERE / "data" / "bills").glob("[0-9]*.json"), key=lambda f: int(f.stem))
    tot = {"bills": 0, "signed": 0, "vetoed": 0}
    done = {"bills": 0, "committee": 0}
    for i, f in enumerate(files):
        d = json.load(open(f))
        c = {n: k for k, n in enumerate(d["cols"])}
        for r in d["rows"]:
            if r[c["is_resolution"]]:
                continue
            tot["bills"] += 1
            tot["signed"] += bool(r[c["signed"]])
            tot["vetoed"] += bool(r[c["vetoed"]])
            if i < len(files) - 1:
                done["bills"] += 1
                done["committee"] += r[c["status"]] in ("IN_ASSEMBLY_COMM", "IN_SENATE_COMM")
    return tot, done, int(files[-2].stem) + 1


def bill_pages():
    tot, done, end_year = bill_figures()
    path = HERE / "index.html"
    put(path, "hub-bills", num(tot["bills"]))
    put(path, "hub-signed", num(tot["signed"]))
    put(path, "hub-signed-pct", "%.1f%%" % (100 * tot["signed"] / tot["bills"]))
    put(path, "hub-vetoed", num(tot["vetoed"]) + ".")
    path = HERE / "bills" / "index.html"
    put(path, "bills-intro", num(done["bills"]))
    put(path, "bills-endyear", str(end_year))
    put(path, "bills-committee", num(done["committee"]))
    put(path, "bills-share", "%.1f%%" % (100 * done["committee"] / done["bills"]))


def enc(s):
    """Same escaping as the pages' encodeURIComponent."""
    return quote(s, safe="!'()*")


def agency_row(a):
    d, p = sum(a["duties"].values()), sum(a["powers"].values())
    nd = a["next_deadlines"][0]["date"] if a["next_deadlines"] else None
    full = a.get("full_name") or a["name"]
    return ('<tr class="data-row"><td class="agency-cell name-cell" title="%s"><a href="?agency=%s">%s</a>%s</td>'
            '<td class="num-cell">%s</td><td class="num-cell">%s</td><td class="num-cell">%s</td><td class="deadline-cell">%s</td></tr>'
            % (esc(a["name"]), esc(enc(a["name"])), esc(full), '<span class="agency-unit">%s</span>' % esc(a["name"]) if full != a["name"] else "",
               num(d), num(p), num(a["laws"]), esc(fmt_date(nd)) if nd else "—"))


def legislator_row(g, dup):
    href = "?name=" + enc(g["name"]) + ("&chamber=" + enc(g["chamber"]) if g["name"] in dup else "")
    return ('<tr class="data-row"><td class="agency-cell name-cell"><a href="%s">%s</a></td><td class="meta-cell">%s</td>'
            '<td class="num-cell">%s</td><td class="num-cell">%s</td><td class="num-cell">%s</td></tr>'
            % (esc(href), esc(g["name"]), esc(g["chamber"]), num(g["laws"]), num(g["duties"]), num(g["powers"])))


def directory_pages(summary):
    """Agencies and legislators: hero line, result count and first PAGE_SIZE rows in the pages' default sort
    (duties plus powers, descending; ties by name), the same order the JS paints."""
    ags = json.load(open(SITE / "agencies.json"))
    ags.sort(key=lambda a: (-(sum(a["duties"].values()) + sum(a["powers"].values())), a["name"]))
    path = HERE / "public-bodies" / "index.html"
    put(path, "nys-ag-hero", "%s state and local bodies carry duties or powers from New York laws signed since 2009." % num(summary["agencies"]))
    put(path, "nys-ag-count", "Showing <strong>1–%d</strong> of %s matching public bodies" % (PAGE_SIZE, num(len(ags))))
    put(path, "nys-ag-rows", "".join(agency_row(a) for a in ags[:PAGE_SIZE]))
    lgs = json.load(open(SITE / "legislators.json"))
    seen, dup = set(), set()
    for g in lgs:
        (dup if g["name"] in seen else seen).add(g["name"])
    lgs.sort(key=lambda g: (-(g["duties"] + g["powers"]), g["name"]))
    path = HERE / "legislators" / "index.html"
    put(path, "nys-lg-hero", "%s prime sponsors carried the signed laws behind these duties and powers." % num(summary["legislators"]))
    put(path, "nys-lg-count", "Showing <strong>1–%d</strong> of %s matching legislators" % (PAGE_SIZE, num(len(lgs))))
    put(path, "nys-lg-rows", "".join(legislator_row(g, dup) for g in lgs[:PAGE_SIZE]))


FULL_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
EVERY = {1: "Every month", 2: "Every 2 months", 3: "Every 3 months", 6: "Every 6 months", 12: "Every year"}


def every(n):
    return EVERY.get(n) or "Every " + ("%d months" % n if n % 12 else "%d years" % (n // 12))


def deadline_page(ag, rows=40):
    """The timeline's opening line and the first one-time deadlines ahead, in the markup its own script writes."""
    path = HERE / "deadlines" / "index.html"
    if not path.exists() or not (SITE / "deadlines_ahead.json").exists():
        return
    from build_deadlines import group
    d = json.load(open(SITE / "deadlines_ahead.json"))
    t = d["as_of"]
    placed = [(group(r, t), r) for r in d["rows"]]
    once = sorted(((g[1], r["i"], r) for g, r in placed if g[0] == "once"), key=lambda x: x[:2])
    repeats = sum(1 for g, _ in placed if g[0] == "repeats")
    put(path, "nys-dl-hero", "New York laws signed since 2009 set %s one-time deadlines that are still ahead and %s that come around on a schedule." % (num(len(once)), num(repeats)))
    per, out, cur = {}, [], None
    for when, _, _r in once:
        per[when[:7]] = per.get(when[:7], 0) + 1
    for when, _, r in once[:rows]:
        if when[:7] != cur:
            cur, n = when[:7], per[when[:7]]
            out.append('%s<section class="month-group"><h2 class="month-label">%s %s<span class="month-count">%s</span></h2><div class="month-items">' % (
                "</div></section>" if out else "", FULL_MONTHS[int(cur[5:]) - 1], cur[:4], "%s %s" % (num(n), "duty" if n == 1 else "duties")))
        full = (ag.get(r["a"]) or {}).get("full_name") or r["a"]
        out.append('<div class="dl-item"><div class="dl-top"><span class="dl-date">%s</span><span class="dl-body">%s</span><span>%s</span>%s</div><a class="dl-sum" href="../duties/?id=%s">%s</a></div>' % (
            fmt_date(when), esc(full + (", " + r["au"] if r.get("au") else "")), esc(r["ln"]),
            ("<span>The day the law takes effect</span>" if r["dk"] == "on_effective_date" else "") + ('<span class="dl-changed">As changed by %s</span>' % esc(r["y"]) if r.get("y") else ""), esc(enc(r["i"])), esc(r["s"])))
    put(path, "nys-dl-rows", "".join(out) + "</div></section>")


def main():
    summary = json.load(open(SITE / "summary.json"))
    gold = json.load(open(HERE / "quality" / "gold_score.json"))
    laws = {l["key"]: l for l in json.load(open(SITE / "laws.json"))}
    ag = {a["name"]: a for a in json.load(open(SITE / "agencies.json"))}
    recs = []
    for s in summary["sessions"]:
        for k in ("d", "p"):
            recs += json.load(open(SITE / ("records_%d_%s.json" % (s["session"], k))))
    for page, kind, key, noun, hero, has_dl in (
            ("duties", "d", "duties", "duties", "New York laws signed since 2009 gave state and local governments %s duties to carry out.", True),
            ("powers", "p", "powers", "powers", "New York laws signed since 2009 granted or extended %s powers that state and local governments may use.", False)):
        path = HERE / page / "index.html"
        rows = [r for r in recs if r["k"] == kind]
        for r in rows:                                    # default sort of the JS: law signed date descending, then record id
            r["_sd"] = laws.get(r["l"], {}).get("signed") or ""
        rows.sort(key=lambda r: (_neg(r["_sd"]), r["i"]))
        total = summary[key]
        assert len(rows) == total, (page, len(rows), total)
        put(path, "nys-hero", hero % num(total))
        put(path, "nys-count", "Showing <strong>1–%d</strong> of %s matching %s" % (PAGE_SIZE, num(total), noun))
        put(path, "nys-rows", "".join(row(r, laws, ag, has_dl) for r in rows[:PAGE_SIZE]))
        put(path, "nys-method", method_note(summary, gold))
    directory_pages(summary)
    deadline_page(ag)
    methodology_page(summary, gold)
    hub_cards(summary)
    bill_pages()
    print("changed:", changed or "nothing")


def _neg(s):
    """Sort key that reverses ISO date strings (descending) without a second pass."""
    return tuple(-ord(c) for c in s)


if __name__ == "__main__":
    main()
