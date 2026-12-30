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
B0 = {"dk": "fixed_date", "dd": "2014-06-01", "n": 12, "e": "2014-12-01"}
S = lambda o=B0, **k: b.settled(dict(o), {"live": True, "checked": "2026-12-30", **k})
G = lambda o: b.group(o, "2026-12-30") if o else None
check("today: a later law moved the end, so it repeats", G(S(ends="2029-12-01")) == ("repeats", "2027-06-01"), S(ends="2029-12-01"))
check("today: the old end is kept for the note", S(ends="2029-12-01")["x"] == "2014-12-01")
check("today: no longer in force, so it is left out", S(live=False) is None)
check("today: a one-time date that had passed stays among the passed", G(b.settled({"dk": "fixed_date", "dd": "2015-01-01"}, {"live": False, "checked": "2026-12-30"}))[0] == "passed")
check("today: a one-time date ahead goes when the duty is dead", b.settled({"dk": "fixed_date", "dd": "2028-01-01"}, {"live": False, "checked": "2026-12-30"}) is None)
check("today: a later law moved the date and the schedule", G(S(date="2027-10-15", months=24)) == ("repeats", "2027-10-15"))
check("today: one time only now", G(S(date="2027-02-13", months=0))[0] == "once")
check("today: a next date after the last day is not upcoming", G(S(date="2027-12-15", ends="2027-06-30"))[0] == "ended")
check("today: the rule for old ends leaves a settled row alone", b.extended(S(ends="2026-12-01"), 1, "2026-12-30")["e"] == "2026-12-01")
two = [dict(S(ends="2029-12-01", restated_in="2025-X"), l="2009-A", a="DOH"), dict(S(ends="2029-12-01"), l="2025-X", a="DOH")]
check("a duty a later law restates is listed once", [r["l"] for r in b.once_each(two, "2026-12-30")] == ["2025-X"])
def P(i, c, q, n):
    return dict(S(ends="2029-12-01"), i=i + "-01", l=i, a="DOH", c=c, q=q, on=n)
W = "The commissioner shall make the application for program funds available by June first of each year"
ids = lambda xs: [r["i"] for r in b.once_each(xs, "2026-12-30")]
check("a duty printed again in the same paragraph is listed once, for the later law", ids([P("2019-B", "Social Services Law § 461-s(1)(b)", W, "2019-04-12"), P("2015-A", "Social Services Law § 461-s(1)", W, "2015-04-13")]) == ["2019-B-01"])
check("the same words in another paragraph are another duty", len(ids([P("2015-A", "State Finance Law § 54(10)(r)", W, "2015-04-13"), P("2019-B", "State Finance Law § 54(10)(t)", W, "2019-04-12")])) == 2)
check("the same section number for two named cities is two duties", len(ids([dict(P("2013-A", "Vehicle and Traffic Law § 1111-d(m)", W, "2014-01-01"), au="City of Albany"), P("2019-B", "Vehicle and Traffic Law § 1111-d(m)", W, "2019-04-12")])) == 2)
check("other words in the same paragraph are another duty", len(ids([P("2015-A", "Social Services Law § 461-s(1)", W, "2015-04-13"), P("2019-B", "Social Services Law § 461-s(1)", "Each facility shall post its spending plan on its own website for residents to read", "2019-04-12")])) == 2)
check("but stays when that law's record is not listed", len(b.once_each(two[:1], "2026-12-30")) == 1)
check("Section 1 of the act names no act, so it never matches another law's", len(ids([P("2013-A", "Section 1 of the act(b)", W, "2014-01-01"), P("2019-B", "Section 1 of the act, subd. b", W, "2019-07-01")])) == 2)
check("two sections of one act are two duties", len(ids([P("2013-A", "Part J of chapter 63 of the laws of 2001, \u00a7 5", W, "2014-01-01"), P("2019-B", "Part J of chapter 63 of the laws of 2001, \u00a7 6(e)", W, "2019-07-01")])) == 2)
FE = {"dk": "fixed_date", "dd": "2014-06-01", "n": 12, "e": "2032-07-01"}; YES = {"live": True, "checked": "2026-12-30"}
check("today: an end still ahead stays when the answer is silent on it", b.settled(dict(FE), YES)["e"] == "2032-07-01")
check("today: and goes when the answer says there is none", "e" not in b.settled(dict(FE), dict(YES, ends=None)))
MANY = b.settled({"dk": "fixed_date", "dd": "2025-06-15", "ds": ["2025-06-15", "2027-06-15"]}, {"live": False, "checked": "2026-12-30"})
check("today: a dead duty with several dates keeps only the passed ones", MANY["ds"] == ["2025-06-15"])
from current_text import mark
NR = {"obligation_id": "X", "matter_id": "2015-A1", "quote": "the board shall report by June 1 of each year", "deadline_kind": "fixed_date", "deadline_date": "2015-06-01", "recurrence": "annual"}
YR = dict(NR, quote="Beginning in the year two thousand fifteen, and every ten years thereafter, the legislature shall conduct a review", deadline_text="Beginning in the year two thousand fifteen", deadline_date="2015-01-01")
check("a law that names only a year gives no day", b.fields(YR) is None and b.fields(dict(YR, deadline_text="By January 1, 2015")) is not None)
note = lambda day, q=NR["quote"]: b.note_end(NR, ["same", "EDN", "5", mark(q), day], "2026-12-30")
check("note: the State's note ends the duty", G(b.fields(NR, note("2027-09-01"))) == ("repeats", "2027-06-01") and b.fields(NR, note("2027-09-01"))["e"] == "2027-09-01")
check("note: a next date after that day is not upcoming", G(b.fields(NR, note("2027-03-31")))[0] == "ended")
check("note: a day that has passed, or another sentence's note, is not used", note("2024-12-31") is None and note("2027-09-01", "other words") is None)
sys.path.insert(0, os.path.join(T, "quality"))
import deadline_check as dc
R1 = {"obligation_id": "2015-A1-01", "matter_id": "2015-A1", "chapter": 5, "chapter_year": 2015, "enactment_date": "2015-03-01", "effective_date": "2015-03-01", "citation": "Section 2 of the act", "quote": "the board shall report by June 1 of each year",
      "deadline_kind": "fixed_date", "deadline_date": "2015-06-01", "recurrence": "annual", "deadline_text": "by June 1 of each year"}
K = b.end_key("2015-A1", R1["quote"], R1["citation"]); N1 = {(5, 2015): {("2019-04-01", "2019-S2", None, frozenset({"2"}), True)}}
U = lambda label, table={}, names={}: dc.unsettled_today(R1, {R1["obligation_id"]: [label]}, table, names, "2026-12-30")
check("check: words gone from today's statute need a reader", bool(U("gone")))
check("check: a law signed last week waits for the State's copy", dc.unsettled_today(dict(R1, enactment_date="2026-12-23"), {R1["obligation_id"]: ["reworded"]}, {}, {}, "2026-12-30") is None)
check("check: words that still stand do not", U("same") is None)
check("check: a later law that names the act needs a reader", bool(U("none", names=N1)) and U("none") is None)
check("check: a settled answer closes it", U("gone", {K: {"live": True, "checked": "2026-12-30", "seen": ["2019-S2"]}}, N1) is None)
check("check: a law the reader had not seen reopens it, whatever day it was signed", bool(U("none", {K: {"live": True, "checked": "2026-12-30", "seen": []}}, N1)))
check("check: a law about another part of the act does not", not dc.touches(dict(R1, citation="Section 3 of Part B"), "U", frozenset({"3"}), True) and dc.touches(dict(R1, citation="Section 3 of Part B"), "B", frozenset(), False))
check("check: an answer under today closes the question about an end", not dc.may_end(R1, set(), "2026-12-30", {K: 1}))
check("check: a State note whose day has passed needs a reader", "ended on 2024-12-31" in (dc.unsettled_today(R1, {R1["obligation_id"]: ["same", "EDN", "5", mark(R1["quote"]), "2024-12-31"]}, {}, {}, "2026-12-30") or ""))
check("check: an end that has passed since reopens it", bool(U("none", {K: {"live": True, "checked": "2025-01-01", "ends": "2026-06-30"}})))
TWO = dict(R1, quote="the evaluation shall be provided by January first, two thousand sixteen, and annually on or before September thirtieth thereafter", deadline_date="2016-01-01", deadline_text="by January first, two thousand sixteen, and annually on or before September thirtieth thereafter")
check("check: a first date and another day after it needs a reader", "another day" in (dc.unsettled_today(TWO, {TWO["obligation_id"]: ["same"]}, {}, {}, "2026-12-30") or ""))
check("check: words that left the statute after an answer reopen it", "left the statute" in (U("gone", {K: {"live": True, "checked": "2026-12-30", "label": "same", "seen": []}}) or "") and U("gone", {K: {"live": True, "checked": "2026-12-30", "label": "gone", "seen": []}}) is None)
check("check: a row whose date words left the section needs a reader", "set the date" in (dc.unsettled_today(R1, {R1["obligation_id"]: ["same"]}, {}, {}, "2026-12-30", {R1["obligation_id"]}) or ""))
MO2 = dict(FE, own="2020-12-31", e="2020-12-31")
check("note: an end in the duty's own words outlives a later State note", G(b.extended({"dk": "fixed_date", "dd": "2016-06-01", "n": 12, "e": "2020-12-31", "own": "2020-12-31"}, 1, "2026-12-30"))[0] == "ended")
check("today: a day a reader found replaces the day the law took effect", G(b.settled({"dk": "on_effective_date", "dd": "2015-01-01"}, dict(YES, date="2027-10-01", months=12))) == ("repeats", "2027-10-01"))
Y1, Y2 = P("2017-A", "Economic Development Law \u00a7 212(3)", W, "2017-04-10"), dict(P("2019-B", "Economic Development Law \u00a7 212(3)", W, "2019-04-12"), n=24)
check("a later copy that has ended does not remove a duty that goes on", "2017-A-01" in [r["i"] for r in b.once_each([dict(Y1), dict(Y2, e="2023-04-01")], "2026-12-30")])
REC = {"matter_id": "ZZ", "quote": "the board shall report", "citation": "X Law \u00a7 1", "deadline_date": "2027-06-01", "deadline_kind": "fixed_date", "deadline_text": "June 1, 2027", "recurrence": None, "law_expires_date": "2028-01-01"}
old_standing = b.standing
b.standing = lambda: {b.end_key("ZZ", REC["quote"], REC["citation"]): dict(YES, months=12)}
check("a schedule a reader found keeps the last day", b.fields(REC, "2028-02-01").get("e") == "2028-02-01" and b.fields(dict(REC, law_expires_date=None), "2028-02-01").get("e") == "2028-02-01" and b.fields(REC).get("e") == "2028-01-01")
b.standing = old_standing
check("a second 'no' does not turn a duty that never came due into a passed one", b.settled({"dk": "fixed_date", "dd": "2027-03-01"}, {"live": False, "checked": "2027-04-30", "dead_since": "2026-12-30"}) is None and b.settled({"dk": "fixed_date", "dd": "2027-03-01"}, {"live": False, "checked": "2027-04-30"}))
JUN = dict(R1, quote="By June Second, Two thousand fourteen, and by June first annually thereafter", deadline_date="2014-06-02", deadline_text="By June Second, Two thousand fourteen, and by June first annually thereafter")
check("check: another day of the same month needs a reader", "another day" in (dc.unsettled_today(JUN, {JUN["obligation_id"]: ["same"]}, {}, {}, "2026-12-30") or "") and not dc.unsettled_today(dict(JUN, deadline_date="2014-06-01"), {JUN["obligation_id"]: ["same"]}, {}, {}, "2026-12-30"))
check("a yearly duty made biennial is listed once on any day", all([r["i"] for r in b.once_each([dict(Y1), dict(Y2)], x)] == ["2019-B-01"] for x in ("2026-12-30", "2027-07-15")))
site = {n: json.load(open(os.path.join(T, "data", "site", n + ".json"))) for n in ("deadlines_ahead", "deadlines_passed")}
t = site["deadlines_ahead"]["as_of"]
groups = [b.group(r, t)[0] for r in site["deadlines_ahead"]["rows"]]
check("site: the ahead file holds one-time, repeating and ended duties", set(groups) <= {"once", "repeats", "ended"}, set(groups))
check("site: the passed file holds passed dates", {b.group(r, t)[0] for r in site["deadlines_passed"]["rows"]} == {"passed"})
ids = [r["i"] for f in site.values() for r in f["rows"]]
from pathlib import Path
ag = json.load(open(os.path.join(T, "data", "site", "agencies.json"))); ahead = {r["i"]: b.group(r, t)[1] for r in json.load(open(os.path.join(T, "data", "site", "deadlines_ahead.json")))["rows"]}
off = [(a["name"], n["id"]) for a in ag for n in a["next_deadlines"] if ahead.get(n["id"]) != n["date"]]
check("bodies: every next deadline is on the timeline with the same date %s" % off[:3], not off)
want = {r["i"] for r in b.once_each(b.rows(Path(T) / "data", t), t) if b.group(r, t)[0]}
check("site: every dated duty is in exactly one file", len(ids) == len(set(ids)) and set(ids) == want, (len(ids), len(want)))
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
