"""Deadline rules, judged dates and the timeline's date arithmetic (Dec 30 2026)."""
import glob, json, os, shutil, subprocess, sys
T = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(T, "pipeline"))
import build_deadlines as b
import deadline_rules as d
passed = failed = 0


def check(name, ok, got=""):
    global passed, failed
    if ok: passed += 1
    else: failed += 1; print("FAIL", name, got)


def ruled(signed="2023-05-03", eff="2023-05-03", **o):
    o = {"deadline_kind": "fixed_date", "recurrence": "annual", "deadline_text": "", "quote": "", **o}
    d.apply_rules(o, signed, eff)
    return o["deadline_date"]


check("d1: no deadline carries no date", ruled(deadline_kind="none", deadline_date="2023-05-03", recurrence="ongoing") is None)
check("d2: a yearless date waits for its section", ruled(eff="2023-10-01", deadline_date="2023-07-01", deadline_text="by July first annually") == "2024-07-01")
check("d2: a date after the start stays", ruled(eff="2023-06-01", deadline_date="2023-07-01", deadline_text="by July first annually") == "2023-07-01")
check("d2: a stated first year stays", ruled(eff="2024-01-21", deadline_date="2023-12-31", deadline_text="by December 31, 2023, and every two years thereafter") == "2023-12-31")
check("d2: a one-time date stays", ruled(eff="2023-10-01", deadline_date="2023-07-01", recurrence="one-time", deadline_text="by July first") == "2023-07-01")
check("d3: a stated first year before signing gives the next one", ruled(signed="2017-12-18", eff="2017-12-18", deadline_date=None, deadline_text="by the first of October, two thousand seventeen and annually thereafter") == "2018-10-01")
check("added year of a list stays", ruled(signed="2025-05-09", eff="2025-05-09", deadline_date="2026-06-15", quote="June 15, 2024, June 15, 2025, and June 15, 2026") == "2026-06-15")
for text, want in (("June 15, 2025, and June 15, 2026", ["2025-06-15", "2026-06-15"]), ("the first day of January, two thousand ten", ["2010-01-01"]), ("the twenty-first of March, 2020", ["2020-03-21"]),
                   ("December thirty-first, two thousand twenty-one", ["2021-12-31"]), ("by June thirtieth of each year", [])):
    check("full dates: " + text, d.full_dates(text) == want, d.full_dates(text))
rec = {"obligation_id": "x-01", "quote": "The board shall {{report}}.", "actor_raw": "The Board", "citation": "§ 1", "action_summary": "A", "deadline_kind": "none", "deadline_date": None}
v = {"law": "x", "quote": "the board shall report", "actor_raw": "the board", "citation": "§ 1", "summary": "A", "kind": "fixed_date", "date": "2024-01-01"}
check("judged: matched on wording, actor and citation", d.apply_judged("x", [rec], {"x": [v]}) == [] and rec["deadline_date"] == "2024-01-01")
check("judged: another citation is not touched", len(d.apply_judged("x", [dict(rec, citation="§ 2")], {"x": [v]})) == 1)

# the clock
for rc, n in (("annual", 12), ("every 5 years", 60), ("biennial", 24), ("monthly", 1), ("ongoing", None), ("one-time", None), ("multiple schedules", None), ("three times a year", None), ("every 2 months", 2)):
    check("step " + rc, b.step(rc) == n, b.step(rc))
check("next: first date ahead stays", b.next_due("2027-02-01", 12, "2026-12-30") == "2027-02-01")
check("next: rolls to the coming year", b.next_due("2015-02-01", 12, "2026-12-30") == "2027-02-01")
check("next: due today counts as today", b.next_due("2015-12-30", 12, "2026-12-30") == "2026-12-30")
check("next: every 4 years keeps its cycle", b.next_due("2014-01-01", 48, "2026-12-30") == "2030-01-01")
check("next: month ends", b.next_due("2015-08-31", 6, "2026-01-01") == "2026-02-28" and b.next_due("2015-08-31", 6, "2026-03-01") == "2026-08-31")
check("next: quarter ends", b.next_due("2011-06-30", 3, "2026-12-30") == "2026-12-31" and b.next_due("2011-06-30", 3, "2027-01-01") == "2027-03-31")
check("next: a day before the month end stays", b.next_due("2011-05-30", 6, "2026-12-30") == "2027-05-30")
check("next: Feb 29", b.next_due("2024-02-29", 12, "2025-01-01") == "2025-02-28" and b.next_due("2024-02-29", 12, "2027-03-01") == "2028-02-29")
G = lambda **r: b.group({"dk": "fixed_date", **r}, "2026-12-30")
check("group: one time ahead, today included", G(dd="2026-12-30") == ("once", "2026-12-30"))
check("group: one time passed", G(dd="2026-12-29") == ("passed", "2026-12-29"))
check("group: effective-date duty leaves after its day", b.group({"dk": "on_effective_date", "dd": "2026-01-01"}, "2026-12-30") == (None, None))
check("group: a yearly duty with no date in its law gets no made-up anniversary", b.group({"dk": "on_effective_date", "dd": "2026-01-01", "n": 12}, "2026-12-30") == (None, None))
check("group: repeats", G(dd="2020-02-01", n=12) == ("repeats", "2027-02-01"))
check("group: ended", G(dd="2020-02-01", n=12, e="2027-01-31") == ("ended", None) and G(dd="2020-02-01", n=12, e="2027-02-01")[0] == "repeats")
X = lambda e, t: b.extended({"dk": "fixed_date", "dd": "2020-02-01", "n": 12, "e": e}, t, "2026-12-30")
check("extended: a passed end whose words still stand is set aside", X("2024-12-01", 1).get("x") == "2024-12-01" and "e" not in X("2024-12-01", 2))
check("extended: words gone, no label, or an end still ahead keep the end", all(X(e, t).get("e") == e for e, t in (("2024-12-01", 3), ("2024-12-01", None), ("2027-12-01", 1))))

O = b.extended({"dk": "fixed_date", "dd": "2016-02-01", "n": 12, "e": "2019-10-15", "own": "2019-10-15"}, 1, "2026-12-30")
check("extended: an end in the duty's own words holds even when the words still stand", b.group(O, "2026-12-30")[0] == "ended" and "own" not in O)
O = b.extended({"dk": "fixed_date", "dd": "2016-02-01", "n": 12, "e": "2019-06-30", "own": "2028-01-01"}, 1, "2026-12-30")
check("extended: only the law's own clause is set aside when both exist", (O["x"], O["e"]) == ("2019-06-30", "2028-01-01"))
check("group: several stated dates show the next one, then pass", [b.group({"dk": "fixed_date", "dd": "2027-03-15", "ds": ["2027-03-15", "2030-03-15"]}, t) for t in ("2026-12-30", "2028-01-01", "2031-01-01")]
      == [("once", "2027-03-15"), ("once", "2030-03-15"), ("passed", "2030-03-15")])
F = lambda **r: b.fields({"matter_id": "x", "quote": "q", "deadline_kind": "fixed_date", "deadline_date": "2022-01-01", "effective_date": "2021-01-01", "recurrence": "annual", **r})
check("fields: an irregular schedule with one date is left out", F(recurrence="multiple schedules", deadline_text="Beginning January first, two thousand twenty-two") is None)
check("fields: a section that waits for an event has no date", F(effective_date=None, effective_rule="on_other_state") is None and F() is not None)
check("ends: the same sentence in two provisions has two answers", b.end_key("l", "q", "§ 1(a)") != b.end_key("l", "q", "§ 1(b)"))
# the page works out the same dates and groups in the browser
if shutil.which("node") and os.path.exists(os.path.join(T, "deadlines", "index.html")):
    page = open(os.path.join(T, "deadlines", "index.html"), encoding="utf-8").read()
    src = page[page.index("  function addMonths"):page.index("    r._ag = ")] + "return r; }"
    rows = [r for r in json.load(open(os.path.join(T, "data", "site", "deadlines_ahead.json")))["rows"]]
    rows = [{k: r[k] for k in ("dk", "dd", "n", "e") if k in r} for r in rows]
    days = ["2026-12-30", "2027-01-01", "2027-02-28", "2027-03-01", "2027-06-30", "2028-02-29", "2029-12-31"]
    out = subprocess.run(["node", "-e", src + ";const c=JSON.parse(require('fs').readFileSync(0));console.log(JSON.stringify(c.days.map(t=>c.rows.map(r=>{const x=place({...r},t);return [x._g,x._d]}))))"],
                         input=json.dumps({"days": days, "rows": rows}), capture_output=True, text=True)
    js = json.loads(out.stdout) if out.returncode == 0 else []
    off = [(r, t, g) for t, got in zip(days, js) for r, g in zip(rows, got) if b.group(r, t)[0] != g[0] or (g[0] in ("once", "repeats") and b.group(r, t)[1] != g[1])]
    check("page: same groups and dates as the builder", len(js) == len(days) and not off, out.stderr[-300:] or off[:3])

# the stored data
D = [r for p in sorted(glob.glob(os.path.join(T, "data", "duties", "*.json"))) for r in json.load(open(p))["obligations"]]
bad = [r["obligation_id"] for r in D if r["deadline_kind"] in (None, "none") and r["deadline_date"]]
check("real: no date without a deadline kind", not bad, bad[:5])
bad = [r["obligation_id"] for r in D if r["deadline_date"] and r["deadline_kind"] != "none" and ruled(signed=r["enactment_date"][:10], eff=r["effective_date"], **{k: r[k] for k in ("deadline_kind", "deadline_date", "recurrence", "deadline_text", "quote")}) != r["deadline_date"] and r.get("deadline_fix") != "judged"]
check("real: the rules change nothing more", not bad, bad[:5])
by = {}
for r in D: by.setdefault(r["matter_id"], []).append(r)
J = d.load_judged()
miss = [v["obligation_id"] for k, vs in J.items() for v in vs if not any(d.norm(r["quote"]) == d.norm(v["quote"]) and (r["deadline_kind"], r["deadline_date"]) == (v["kind"], v["date"]) for r in by.get(k, []))]
check("real: every judged date is stored", len(miss) <= 2, miss[:8])          # a re-read of a law may reword a quote; night_close reports the count
site = {n: json.load(open(os.path.join(T, "data", "site", n + ".json"))) for n in ("deadlines_ahead", "deadlines_passed")}
t = site["deadlines_ahead"]["as_of"]
groups = [b.group(r, t)[0] for r in site["deadlines_ahead"]["rows"]]
check("site: the ahead file holds one-time, repeating and ended duties", set(groups) <= {"once", "repeats", "ended"}, set(groups))
check("site: the passed file holds passed dates", {b.group(r, t)[0] for r in site["deadlines_passed"]["rows"]} == {"passed"})
ids = [r["i"] for f in site.values() for r in f["rows"]]
want = {r["obligation_id"] for r in D if b.fields(r) and b.group(b.fields(r), t)[0]}
check("site: every dated duty is in exactly one file", len(ids) == len(set(ids)) and set(ids) == want, (len(ids), len(want)))
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
