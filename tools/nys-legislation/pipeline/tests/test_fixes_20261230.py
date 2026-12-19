"""Dec 30 2026: B176, B23, B60, B90, B107, B97, B254, B109, B141, B223 (each behind its own APPLY_ switch) and the score_gold B19 match.
One hit and one near-miss per rule. B20 and B74 were skipped (see the report)."""
import sys, os
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
if not (HERE / "cache" / "text_marked").is_dir():
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); sys.exit(0)
sys.path.insert(0, str(HERE.parent / "quality"))
import extract_duties as ed
passed = failed = 0
def check(name, ok):
    global passed, failed
    if ok: passed += 1
    else: failed += 1; print("FAIL", name)

def rec(i, quote, kind="duty", agency="DOH", actor_raw="the department", **kw):
    r = {"obligation_id": i, "matter_id": "2025-S1", "quote": quote, "kind": kind, "kind_rule": kind, "agency": agency, "agency_unit": None,
         "actor_raw": actor_raw, "deadline_kind": "none", "deadline_date": None, "deadline_text": None, "recurrence": "ongoing", "extends_existing": False}
    r.update(kw); return r

for _n in ('B176', 'B90', 'B107', 'B254', 'B23', 'B141'):
    setattr(ed, 'APPLY_' + _n, True)          # these ship OFF; the tests exercise the rules
# B176: two appointers of one sentence stay two records; the same actor twice still dedupes
q = "One ad hoc member shall be appointed by the president pro tem of the senate and one ad hoc member shall be appointed by the speaker of the assembly."
a, b = rec("L-01", q, agency="Legislature", actor_raw="the president pro tem of the senate"), rec("L-02", q, agency="Legislature", actor_raw="the speaker of the assembly")
check("B176 hit: distinct appointers", ed.b176_distinct_appointers(a, b))
check("B176 near-miss: same appointer twice", not ed.b176_distinct_appointers(a, dict(b, actor_raw="the president pro tem of the senate")))
check("B176 near-miss: a non-appointment sentence", not ed.b176_distinct_appointers(rec("x", "The board shall report to the governor each year.", actor_raw="the board"), rec("y", "The board shall report to the governor each year.", actor_raw="the governor")))
ed.APPLY_B176 = True
check("B176 dedupe keeps both", len(ed.dedupe_law([a, b])) == 2)
ed.APPLY_B176 = False
check("B176 off: dedupe drops one", len(ed.dedupe_law([dict(a), dict(b)])) == 1)
ed.APPLY_B176 = True

# B23: the longer quote wins over the shorter one that carries the deadline; the deadline moves over
short = rec("D-01", "The task force shall submit a report to the governor.", deadline_kind="fixed_date", deadline_date="2021-06-01", deadline_text="June 1, 2021")
long_ = rec("D-02", "Beginning June 1, 2021, the task force shall submit a report to the governor.")
long_["quote"] = "The task force shall submit a report to the governor. Beginning June 1, 2021 each year."
ed.APPLY_B23 = True
out = ed.dedupe_law([dict(short), dict(long_)])
check("B23 hit: the longer record stays with the deadline", len(out) == 1 and out[0]["obligation_id"] == "D-02" and out[0]["deadline_kind"] == "fixed_date")
unrelated = rec("D-03", "The task force shall submit a report to the governor on its findings and the cost of each program it reviews.", deadline_kind="fixed_date", deadline_date="2021-06-01")
out = ed.dedupe_law([dict(short), dict(unrelated)])
check("B23 near-miss: a quote that does not contain the shorter keeps the old choice", all(o["obligation_id"] != "D-02" for o in out))
ed.APPLY_B23 = False
out = ed.dedupe_law([dict(short), dict(long_)])
check("B23 off: the deadline record stays", len(out) == 1 and out[0]["obligation_id"] == "D-01")
ed.APPLY_B23 = True

# B60: the same sentence is braced at another occurrence
s = "A. The county of Albany shall file a map.\n\nB. {{The county of Essex shall file a map.}}\n\nC. The county of Essex shall file a map.\n"
sp = ed.locate_span("The county of Essex shall file a map", s)
_, rng = ed.context_sentence((s.rfind("The county of Essex"), s.rfind("The county of Essex") + 20), s)
check("B60 hit: braced at another occurrence", ed.b60_braced_elsewhere("The county of Essex shall file a map.", s, rng))
check("B60 near-miss: no braced occurrence", not ed.b60_braced_elsewhere("The county of Albany shall file a map.", s, (0, 10)))

# B90
check("B90 hit: only 'or successor agency' braced", ed.b90_successor_only("The department {{or successor agency}} shall file a map."))
check("B90 near-miss: other new matter braced", not ed.b90_successor_only("The department {{or successor agency}} shall file {{an annual}} map."))
check("B90 near-miss: a deletion in the sentence", not ed.b90_successor_only("The [office] department {{or successor agency}} shall file a map."))

ed.APPLY_B141 = True
# post pass: B107, B97, B254, B109, B141, B223
def run(dl, pl):
    ed.post_pass_20261230({"key": "t"}, dl, pl, "")
    return dl, pl
cap = rec("C-01", "in an aggregate principal amount exceeding twenty-one billion dollars, excluding bonds and notes issued to refund outstanding bonds.", extends_existing=True, agency="HFA")
dl, pl = run([cap], [])
check("B107 hit: a raised bond cap becomes a power", not dl and pl and pl[0]["kind"] == "power")
hear = rec("C-02", "such bond acts in excess of ten million dollars shall not be adopted until a public hearing is held.", extends_existing=True)
dl, pl = run([hear], [])
check("B107 near-miss: a hearing precondition stays a duty", len(dl) == 1 and not pl)

ed.APPLY_B97 = True          # off in production since the Dec 18 2026 blind judge; tested on
mn = rec("M-01", "The commissioner may not issue a license to an applicant who owes a fine.", kind="power", actor_raw="the commissioner")
dl, pl = run([], [mn])
check("B97 hit: 'may not' is a duty", len(dl) == 1 and dl[0]["kind"] == "duty" and not pl)
mx = rec("M-02", "The board may not exceed forty positions in any year.", kind="power")
dl, pl = run([], [mx])
check("B97 near-miss: a numeric cap stays a power", len(pl) == 1 and not dl)
sp_ = rec("M-03", "The rules shall not prohibit a school from offering a program to students.", actor_raw="the department")
dl, pl = run([sp_], [])
check("B97 hit: 'shall not prohibit X from' is a power", len(pl) == 1 and not dl)
ed.APPLY_B97 = False

ap = rec("A-01", "two members appointed by the governor, one of whom shall be a representative of labor;", kind="power", agency="Governor", actor_raw="the governor")
dl, pl = run([], [ap])
check("B254 hit: appointed by the actor in a shall sentence is a duty", len(dl) == 1 and not pl)
ap2 = rec("A-02", "The governor may appoint two members designated by the commissioner.", kind="power", agency="Governor", actor_raw="the governor")
dl, pl = run([], [ap2])
check("B254 near-miss: a 'may' sentence stays a power", len(pl) == 1 and not dl)

an = rec("R-01", "The board shall meet not less than three times each calendar year.", recurrence="annual")
dl, pl = run([an], [])
check("B109 hit: three times each year", dl[0]["recurrence"] == "three times a year")
an2 = rec("R-02", "The board shall meet not less than twice each calendar year.", recurrence="annual")
dl, pl = run([an2], [])
check("B109 near-miss: other counts stay", dl[0]["recurrence"] == "annual")

qd = "The commissioner shall issue a permit to each qualified applicant within thirty days."
dd, pp = rec("K-01", qd, actor_raw="the commissioner"), rec("K-02", qd, kind="power", actor_raw="the commissioner")
dl, pl = run([dd], [pp])
check("B141 hit: duty modal keeps the duty", len(dl) == 1 and not pl)
q2 = "The commissioner may issue a permit to each qualified applicant who shall file a form."
dd, pp = rec("K-03", q2, actor_raw="the commissioner"), rec("K-04", q2, kind="power", actor_raw="the commissioner")
dl, pl = run([dd], [pp])
check("B141 hit: a may sentence keeps the power", not dl and len(pl) == 1)
dl, pl = run([rec("K-05", qd, agency="DOH")], [rec("K-06", qd, kind="power", agency="DOT")])
check("B141 near-miss: different actors keep both", len(dl) == 1 and len(pl) == 1)

ed.APPLY_B223 = True          # off in production since the Dec 18 2026 blind judge; tested on
lead = "The director shall issue policies and standards for: (a) protection against breaches of the security of the information systems;"
l1, l2 = rec("Z-01", lead), rec("Z-02", lead + " (b) data backup;")
dl, pl = run([l1, l2], [])
check("B223 hit: the cumulative re-quote goes", [o["obligation_id"] for o in dl] == ["Z-01"])
l3 = rec("Z-03", lead + " The director shall also publish an annual summary of each policy."); l1b = rec("Z-01", lead)
dl, pl = run([l1b, l3], [])
check("B223 near-miss: a longer quote that adds a sentence, not an item, stays", len(dl) == 2)
ed.APPLY_B223 = False

# B19: score_gold matches on quote and agency first
import score_gold as sg
def gi(gid, oid, agency, status):
    return {"gold_id": gid, "quote": "The Attorney general or a district Attorney shall, upon a conviction, report the case to the office.", "status": status,
            "source": {"obligation_id": oid}, "expected_fields": {"agency": agency, "kind": "duty"}, "disputed": False}
items = [gi("g4", "R-04", "Attorney General", "not_real"), gi("g5", "R-05", "District Attorneys", "real")]
r = {"obligation_id": "R-04", "agency": "District Attorneys", "agency_full": None, "kind": "duty", "quote": items[0]["quote"]}
sg.APPLY_B19 = True
check("B19 hit: the record whose agency matches the sibling takes that gold item", sg.best_match(r, items)["gold_id"] == "g5")
sg.APPLY_B19 = False
check("B19 off: the same-id item is taken", sg.best_match(r, items)["gold_id"] == "g4")
sg.APPLY_B19 = True
r2 = dict(r, obligation_id="R-04", agency="Attorney General")
check("B19 near-miss: an agency that fits its own id keeps it", sg.best_match(r2, items)["gold_id"] == "g4")
print("%d passed, %d failed" % (passed, failed))
