"""Dec 31 2026: N1231_1 to N1231_9 (each behind its own APPLY_ switch). One hit and one near-miss per rule."""
import sys, json
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
if not (HERE / "cache" / "text_marked").is_dir():
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); sys.exit(0)
import extract_duties as ed
passed = failed = 0
def check(name, ok):
    global passed, failed
    if ok: passed += 1
    else: failed += 1; print("FAIL", name)

def rec(i, quote, kind="duty", agency="DOH", actor_raw="the department", **kw):
    r = {"obligation_id": i, "matter_id": "2025-S1", "quote": quote, "kind": kind, "kind_rule": kind, "agency": agency, "agency_unit": None,
         "actor_raw": actor_raw, "deadline_kind": "none", "deadline_date": None, "deadline_text": None, "recurrence": "one-time", "extends_existing": False}
    r.update(kw); return r

def real(key):
    p = HERE / "cache" / "text_marked" / (key + ".txt")
    sp = HERE.parent / "data" / "signed" / (key[:4] + ".json")
    if not (p.exists() and sp.exists()):
        return None, None
    return next((l for l in json.load(open(sp)) if l["key"] == key), None), p.read_text()

def run(law, d, p, text):
    ed.EFFECTIVE.setdefault(law["key"], {"effective_date": law.get("enactment_date")})
    ed.post_pass_20261231(law, d, p, text)

LAW = {"key": "2025-S1", "enactment_date": "2025-12-22"}
ed.EFFECTIVE["2025-S1"] = {"effective_date": "2025-12-22"}

# N1
a = rec("A-01", "d. one member appointed by the minority leader of the senate; and", actor_raw="The task force")
b = rec("A-02", "The task force shall report each year to the governor.", actor_raw="The task force")
run(LAW, [a, b], [], "")
check("N1 hit: appointer becomes actor_raw", a["actor_raw"] == "the minority leader of the senate" and a["agency"] == "DOH")
check("N1 near-miss: no appointer in the quote", b["actor_raw"] == "The task force")
c = rec("A-03", "d. one member appointed by the governor", actor_raw="the department of health")
run(LAW, [c], [], "")
check("N1 near-miss: actor_raw is not a body being filled", c["actor_raw"] == "the department of health")

# N2
law, t = real("2019-S2385")
if law:
    ed.EFFECTIVE.setdefault("2019-S2385", {"effective_date": "2020-01-01"})
    p1 = rec("2019-S2385-08", "conduct public hearings with respect to any matter within the scope of its functions, powers and duties", kind="power")
    p2 = rec("2019-S2385-98", "conduct public hearings with respect to any matter within the scope of its functions, powers and duties", kind="power")
    p2["quote"] = "adopt a model environmental justice policy applicable generally to state agencies that engage in activities or operations that may have a significant effect on the environment"
    d, p = [], [p1, p2]
    ed.post_pass_20261231(law, d, p, t)
    check("N2 hit: item with no modal under 'power and duty to:' is a duty", p1 in d and p1["kind"] == "duty")
    check("N2 hit: a relative 'may' does not count as own modal", p2 in d)
    p3 = rec("2019-S2385-99", "The advisory group may request and shall receive from any state agency such assistance and data", kind="power")
    d, p = [], [p3]
    ed.post_pass_20261231(law, d, p, t)
    check("N2 near-miss: an item with its own modal stays", p3 in p and not d)
    # N4 on the real law
    q = rec("2019-S2385-01", "adopt a model environmental justice policy applicable generally to state agencies that engage in activities or operations that may have a significant effect on the environment", deadline_kind="none")
    d, p = [], [q]
    ed.post_pass_20261231(law, d, p, t)
    check("N4 hit: 'Such policy shall be adopted not later than one year after the effective date'", q["deadline_kind"] == "days_after_effective" and q["deadline_date"] == "2021-01-01")
    q2 = rec("2019-S2385-04", "advise state agencies of their responsibilities under section 48-0109 of this article", deadline_kind="none")
    d, p = [q2], []
    ed.post_pass_20261231(law, d, p, t)
    check("N4 near-miss: a different noun (advise) keeps no deadline", q2["deadline_kind"] == "none")
    # N3 on real quotes
    for frag, nm in (("shall hold a public hearing thereon in each judicial department", "thereon"), ("Notice of such hearings and notice of the adoption of the model policy shall be published in the state register", "notice"), ("notify the advisory group of the appointment of an environmental justice coordinator", "notify")):
        r = rec("x", frag, deadline_kind="on_effective_date", deadline_date="2020-01-01")
        ed.post_pass_20261231(law, [r], [], t)
        check("N3 " + ("near-miss (blind judge Dec 19 2026): " if nm == "thereon" else "hit: ") + nm, (r["deadline_kind"] == "on_effective_date") if nm == "thereon" else (r["deadline_kind"] == "none" and r["deadline_date"] is None))
else:
    print("skip N2/N4/N3 real-law checks (no cached 2019-S2385)")
r = rec("N-1", "the committee shall establish, before the plan joins the public group self-insurer, a method", deadline_kind="on_effective_date", deadline_date="2023-09-15")
run(LAW, [r], [], "")
check("N3 hit: 'before the plan joins'", r["deadline_kind"] == "none")
r = rec("N-2", "the department shall hold a public hearing each year", deadline_kind="on_effective_date", deadline_date="2025-12-22")
run(LAW, [r], [], "")
check("N3 near-miss: no trigger in the quote", r["deadline_kind"] == "on_effective_date")

# N5
check("N5 hit: group selects its chair", ed.x10_board_procedure("The advisory group shall select a chair from among the members."))
check("N5 near-miss: an appointing official picks the chair", not ed.x10_board_procedure("The governor shall select a chair from among the members."))

# N6
x1 = rec("S-01", "a municipality, school district or district corporation may require a deposit", kind="power", agency="Municipalities (all)", actor_raw="a municipality, school district or district corporation")
x2 = dict(x1, obligation_id="S-02", agency="School districts")
x3 = dict(x1, obligation_id="S-03")
ed.n1231_6_special_district([x1, x2, x3])
check("N6 hit: the repeated holder becomes Special districts", x3["agency"] == "Special districts" and x1["agency"] == "Municipalities (all)")
y1 = rec("S-11", "a county or city may require a deposit", kind="power", agency="Counties", actor_raw="a county or city")
y2 = dict(y1, obligation_id="S-12")
ed.n1231_6_special_district([y1, y2])
check("N6 near-miss: no district corporation, nothing changes", y2["agency"] == "Counties")

# N7
o = rec("D-1", "The task force shall report on or before December 1, 2021.", deadline_kind="on_effective_date", deadline_text="on or before December 1, 2021", deadline_date="2021-12-22")
run({"key": "2025-S1", "enactment_date": "2021-12-22"}, [o], [], "")
check("N7 hit: a date before signing is no deadline, text kept", o["deadline_kind"] == "none" and o["deadline_date"] is None and o["deadline_text"])
o = rec("D-2", "The task force shall report on or before December 1, 2030.", deadline_kind="fixed_date", deadline_text="on or before December 1, 2030", deadline_date="2030-12-01")
run(LAW, [o], [], "")
check("N7 near-miss: a future date stays", o["deadline_kind"] == "fixed_date")
o = rec("D-3", "The task force shall report on or before December 1, 2021.", deadline_kind="fixed_date", deadline_text="on or before December 1, 2021", deadline_date="2022-12-01", recurrence="annual")
run({"key": "2025-S1", "enactment_date": "2021-12-22"}, [o], [], "")
check("N7 near-miss: a recurring deadline is not touched", o["deadline_kind"] == "fixed_date")

# N8
o = rec("E-1", "All departments and agencies of the state or subdivisions thereof shall provide the task force data", agency="Unspecified", actor_raw="All departments and agencies of the state or subdivisions thereof")
run(LAW, [o], [], "")
check("N8 hit: all departments and agencies of the state", o["agency"] == "State agencies")
o = rec("E-2", "All departments of the county shall provide data", agency="Unspecified", actor_raw="All departments of the county")
run(LAW, [o], [], "")
check("N8 near-miss: county departments stay Unspecified", o["agency"] == "Unspecified")
o = rec("E-3", "each participant in the plan shall pay its respective share of the cost to the county treasurer", agency="Counties", actor_raw="each participant in the plan")
run(LAW, [o], [], "")
check("N8 hit: plan participant pays the county treasurer", o["agency"] == "Municipalities (all)")
o = rec("E-4", "the county treasurer shall pay the share to the county", agency="Counties", actor_raw="the county treasurer")
run(LAW, [o], [], "")
check("N8 near-miss: the treasurer stays Counties", o["agency"] == "Counties")

# N9
import effective_date as efd
law, t = real("2011-A8235")
if law:
    e = ed.b202_parse(t, law["enactment_date"])
    check("N9 hit: retroactive_to is the cited section's own date", e.get("retroactive_to") == "2011-04-01")
    efd.APPLY_N1231_9 = False
    e = ed.b202_parse(t, law["enactment_date"])
    efd.APPLY_N1231_9 = True
    check("N9 switch off: the chapter date returns", e.get("retroactive_to") == "2011-03-31")
    check("N9 near-miss: a clause with no section citation yields nothing", efd._n9_cited_section_date("This act shall take effect on the same date as chapter 58 of the laws of 2011.", {"bill": "2011-S2808", "rule": "immediately"}) is None)
else:
    print("skip N9 real-law checks (no cached 2011-A8235)")
print("%d passed, %d failed" % (passed, failed))
