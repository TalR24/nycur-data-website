"""Plain script: night 20261220 fixes N0102_1 .. N0102_6 (one hit and one near-miss each). Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0


def check(name, ok):
    global P, F
    if ok:
        P += 1
    else:
        F += 1
        print("FAIL", name)


def text_of(law):
    f = HERE.parent / "cache" / "text_marked" / (law + ".txt")
    return f.read_text() if f.exists() else None


# N0102_1: appointer of the record's OWN list item
Q1 = "c. two members appointed by the speaker of the assembly; d. one member appointed by the minority leader of the senate; and"
o1 = {"actor_raw": "The task force", "actor_raw_before_rescue": "the minority leader of the senate", "rescued_imperative_item": True, "quote": Q1}
check("N1 hit: own item's appointer", ed.n0102_1_appointer(o1) == "the minority leader of the senate")
check("N1 near miss: before-name not in the quote", ed.n0102_1_appointer(dict(o1, actor_raw_before_rescue="the governor")) is None)
check("N1 near miss: one appointer is N1231_1's case", ed.n0102_1_appointer(dict(o1, quote="d. one member appointed by the minority leader of the senate.")) is None)

# N0102_2A: 'shall serve as / be the chair' is ongoing
c = {"deadline_kind": "on_effective_date", "quote": "The director of the office for the aging, or his or her designee, shall serve as chairperson of the task force."}
check("2A hit: serves as chairperson", ed.n0102_2a_chair(c))
check("2A hit: shall be the chair", ed.n0102_2a_chair(dict(c, quote="The commissioner, or his or her designee, shall be the chair of the board.")))
check("2A near miss: the director appoints the chair", not ed.n0102_2a_chair(dict(c, quote="The senior center council shall consist of ten members appointed by the director who shall serve as the chair.")))
check("2A near miss: already no deadline", not ed.n0102_2a_chair(dict(c, deadline_kind="none")))

# N0102_2B: undated event
check("2B regex hit: opens with the event", bool(ed.N0102_OPEN.search("Upon the insolvency of a public group self-insurer, each member shall assume responsibility")))
check("2B regex hit: clock runs from the event", bool(ed.N0102_CLOCK.search("Not later than one year from the assumption of the administration of the claims, each member shall resume")))
check("2B regex near miss: dated trigger", not ed.N0102_OPEN.search("Upon the effective date of this act, the board shall meet") and not ed.N0102_CLOCK.search("within sixty days of the effective date of this act"))
t = text_of("2023-S6410")
if t is None:
    print("skipped: cache absent (2B text checks)")
else:
    check("2B hit: -08 sentence opens 'Upon the insolvency'", ed.n0102_2b_event({"deadline_kind": "on_effective_date", "quote": "the chair shall assume the administration and cost of the claims of the public group self-insurer for a period not to exceed one year"}, t))
    check("2B hit: -11 clock from the assumption", ed.n0102_2b_event({"deadline_kind": "on_effective_date", "quote": "each member of the insolvent public group self-insurer shall resume administration of its own claims"}, t))
    check("2B near miss: a participant's payment duty", not ed.n0102_2b_event({"deadline_kind": "on_effective_date", "quote": "each participant in the plan shall pay its respective share of the cost to the county treasurer, who shall pay the public group self-insurer on behalf of all plan participants."}, t))

# N0102_3A: a body picking its own officers
b = {"actor_raw": "the coordinating council", "quote": "shall designate one of its members to serve as chairperson and one of its members to serve as secretary for the development and dissemination of minutes and reports"}
check("3A hit: body designates its own chair and secretary", ed.n0102_3a_own_officer(b))
check("3A near miss: an official outside the body", not ed.n0102_3a_own_officer(dict(b, actor_raw="the commissioner of health")))
check("3A near miss: compound sentence that also sets meetings", not ed.n0102_3a_own_officer(dict(b, quote="The coordinating council shall meet at least quarterly and shall designate one of its members to serve as chairperson and one of its members to serve as secretary")))

# N0102_3B: act-clause rulemaking
_B = "provided, however, that effective immediately, the addition, amendment or repeal of any rule or regulation necessary for the implementation of the foregoing sections of this act on their effective date is authorized and directed to be made and completed on or before such effective date and shall remain in full force and effect until the first day of September, 2015"
def _mk(i, q, kind="power"):
    return {"obligation_id": i, "matter_id": "2099-S1", "quote": q, "kind": kind, "actor_raw": "holder not named", "agency": "Unspecified", "extends_existing": True, "deadline_kind": "none", "recurrence": "as-needed"}
_p = [_mk("2099-S1-01", _B)]
ed.post_pass_n0102({"key": "2099-S1"}, [], _p, "")
check("3B: an extension in the sentence is kept on its own clause", len(_p) == 1 and _p[0]["quote"] == "shall remain in full force and effect until the first day of September, 2015")
_p = [_mk("2099-S1-01", _B), _mk("2099-S1-02", "shall remain in full force and effect until the first day of September, 2015 when upon such date the provisions of this act shall be deemed repealed.")]
ed.post_pass_n0102({"key": "2099-S1"}, [], _p, "")
check("3B: dropped when the extension is already stored", [r["obligation_id"] for r in _p] == ["2099-S1-02"])
_p = [_mk("2099-S1-03", "Such board shall meet at least quarterly. Special meetings may be called by the chair.")]
ed.post_pass_n0102({"key": "2099-S1"}, [], _p, "")
check("4 near miss: the chair's power keeps its recurrence (2015-A10558-23)", _p[0]["recurrence"] == "as-needed")
R = "provided, however, that effective immediately, the addition, amendment or repeal of any rule or regulation necessary for the implementation of the foregoing sections of this act on their effective date is authorized and directed to be made and completed on or before such effective date"
check("3B hit: act-clause rulemaking sentence", bool(ed.N0102_RULEMAKING.search(R)))
check("3B hit: 'any rules and regulations necessary to implement ... are authorized and directed to be completed'", bool(ed.N0102_RULEMAKING.search("provided that any rules and regulations necessary to implement the provisions of this act on its effective date are authorized and directed to be completed on or before")))
check("3B near miss: a real direction to adopt rules", not ed.N0102_RULEMAKING.search("The commissioner is authorized and directed to adopt rules and regulations to implement the program within ninety days."))

# N0102_4: stated minimum meetings
check("4 hit: three times per year", ed.n0102_4_recurrence("The advisory group shall meet as frequently as necessary, but not less than three times per year.") == "three times a year")
check("4 hit: quarterly", ed.n0102_4_recurrence("Such board shall meet at least quarterly.") == "quarterly")
check("4 near miss: a count with no period", ed.n0102_4_recurrence("The task force shall meet no less than four times and at other times at the call of the chairperson.") is None)
check("4 near miss: the frequency belongs to another duty", ed.n0102_4_recurrence("The board shall meet at the call of the chair and shall report annually to the governor.") is None)

# N0102_5A: item under 'is authorized and directed' lead-in
t = text_of("2025-S8823")
if t is None:
    print("skipped: cache absent (5A text checks)")
else:
    Q = "any quota limiting the taking of horseshoe crabs (Limulus sp.) pursuant to section 13-0331 of the environmental conservation law shall: (1) in 2026, not exceed seventy-five percent of the annual commercial horseshoe crab quota established by the department of environmental conservation in the 2025 Horseshoe Crab Quota Distribution Plan, developed pursuant to 6 NYCRR 44.3 (b)"
    check("5A hit: -03 sits under 'authorized and directed to take any actions'", ed.n0102_5a_authdir_item({"quote": Q, "kind": "power"}, t))
    check("5A near miss: the lead-in sentence alone has no list item", not ed.n0102_5a_authdir_item({"quote": "The department of environmental conservation is hereby authorized and directed to take any actions necessary to ensure that any quota limiting the taking of horseshoe crabs", "kind": "power"}, t))
check("5A near miss: act-clause rulemaking is excluded", not ed.n0102_5a_authdir_item({"quote": "(a) " + R}, "(a) " + R))

# N0102_5B: a second holder dropped as duplicate_provision
SENT = "each participant in the plan shall pay its respective share of the cost to the county treasurer, who shall pay the public group self-insurer on behalf of all plan participants."


def restore(dropped_agency, stored_agency):
    saved = (list(ed.DROPPED), dict(ed.DROPPED_OBJS))
    try:
        lost = {"obligation_id": "X-1-02", "matter_id": "X-1", "quote": SENT, "agency": dropped_agency, "kind": "duty", "kind_rule": "duty"}
        kept = {"obligation_id": "X-1-01", "matter_id": "X-1", "quote": SENT, "agency": stored_agency, "kind": "duty", "kind_rule": "duty"}
        ed.DROPPED[:] = [{"obligation_id": "X-1-02", "matter_id": "X-1", "rule": "duplicate_provision"}]
        ed.DROPPED_OBJS.clear(); ed.DROPPED_OBJS[("X-1", "X-1-02")] = lost
        ld, lp = [kept], []
        ed.n0102_5b_restore({"key": "X-1"}, ld, lp)
        return [r["obligation_id"] for r in ld], len(ed.DROPPED)
    finally:
        ed.DROPPED[:] = saved[0]; ed.DROPPED_OBJS.clear(); ed.DROPPED_OBJS.update(saved[1])


check("5B hit: holder differs, restored", restore("Counties", "Municipalities (all)") == (["X-1-01", "X-1-02"], 0))
check("5B near miss: same holder stays dropped", restore("Counties", "Counties") == (["X-1-01"], 1))

# N0102_6: the B245 pin's conflict guard compares whole sentences
G = "the state comptroller is hereby authorized and directed to transfer, upon the request of the chief administrator of the courts, sufficient monies to meet such vouchers, not exceeding $55,000,000 from the General Fund on or before March 31, "
nr = {"quote": G + "2015.", "status": "not_real"}
check("6 hit: same sentence labelled real is a conflict", ed._n0102_conflict(nr, [nr, {"quote": G + "2015", "status": "real"}]))
check("6 hit: a trimmed copy of the sentence is a conflict", ed._n0102_conflict(nr, [nr, {"quote": G[:150], "status": "real"}]))
check("6 near miss: same opening, different year is no conflict", not ed._n0102_conflict(nr, [nr, {"quote": G + "2016.", "status": "real"}]) and ed._b245_conflict(nr, [nr, {"quote": G + "2016.", "status": "real"}]))
print(f"{P} passed, {F} failed")
