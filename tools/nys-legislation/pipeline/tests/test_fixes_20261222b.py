"""Plain script: night 20261222 rules N1222_1, _2, _3. Prints 'N passed, M failed'."""
import copy, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
def rec(i, actor, q, agency="Counties", unit="County of Schoharie"):
    return {"obligation_id": i, "matter_id": "2099-S1", "actor_raw": actor, "quote": q, "agency": agency, "agency_unit": unit, "agency_group": "Counties",
            "kind": "duty", "deadline_kind": "none", "deadline_date": None, "recurrence": "ongoing"}
law = {"key": "2013-S6181"}
_tp = HERE.parent / "cache" / "text_marked" / "2013-S6181.txt"
if not _tp.exists():          # CI has no law-text cache
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); sys.exit(0)
text = _tp.read_text()
# N1222_1
a = rec("2013-S6181-04", "The Authority", "The Authority shall convey, and the counties of Montgomery, Otsego and Schoharie, respectively, shall accept, all of the authority's right title and interest.")
b = rec("2013-S6181-02", "the board of directors of said Authority", "the date of dissolution shall not occur prior to the termination of the service Agreement")
c = rec("2013-S6181-30", "the county board", "the county board shall adopt a plan")
d, p = [a, b, c], []
ed.post_pass_n1222(law, d, p, text)
check("N1 hit: authority leaves the county group", a["agency"] == "Montgomery, Otsego, Schoharie Solid Waste Management Authority" and a["agency_unit"] is None)
check("N1 hit: board actor gets Board of Directors", b["agency"] == a["agency"] and b["agency_unit"] == "Board of Directors")
check("N1 near miss: a county board stays Counties", c["agency"] == "Counties")
two = text + "\nThe Hudson Valley Waste Authority shall report to the Capital Region Waste Authority.\n"
a2 = rec("2013-S6181-04", "The Authority", "The Authority shall convey the real property.")
ed.post_pass_n1222(law, [a2], [], two)
check("N1 near miss: two authorities named, record untouched", a2["agency"] == "Counties")
check("N1 name finder: one definition", ed.n1222_authority_name(text) == "montgomery, otsego, schoharie solid waste management authority" and ed.n1222_authority_name(two) is None)
# N1222_2
g = rec("2021-S4323-04", "the speaker of the assembly", "two members upon the recommendation of the speaker of the assembly", agency="Assembly", unit=None)
g["kind"] = "power"
h = rec("2013-A6357-57", "the Governor", "Based upon the recommendation of the commissioner of health, the Governor may immediately terminate all licenses.", agency="Governor", unit=None)
h["kind"] = "power"
dd, pp = [], [g, h]
ed.post_pass_n1222({"key": "2021-S4323"}, dd, pp, "")
check("N2 hit: recommender's record moves to duties", dd == [g] and g["kind"] == "duty")
check("N2 near miss: termination upon a recommendation stays a power", pp == [h] and h["kind"] == "power")
dr = rec("2099-S1-09", "the governor", "The governor shall appoint one member upon the recommendation of the speaker.", agency="Governor", unit=None)
dl, pl = [dr], []
ed.post_pass_n1222({"key": "2099-S1"}, dl, pl, "")
check("N2 near miss: a duty with a recommendation clause is unchanged", dl == [dr] and pl == [] and dr.get("dup_fix") is None)
# N1222_3
ed.DROPPED.clear()
m = rec("2013-S6181-34", "Said receiver", "Said receiver shall be authorized to pay, collect, settle or resolve all such accounts.", agency="Authorities Budget Office", unit="Receiver"); m["kind"] = "power"
n = rec("2013-S6181-13", "mediator or appraiser", "which mediator or appraiser shall be authorized to order a more equitable distribution", agency="Authorities Budget Office", unit="x"); n["kind"] = "power"
t = rec("2099-S1-02", "the receiver of taxes", "The receiver of taxes shall collect the levy.", agency="Towns", unit=None)
dl, pl = [t], [m, n]
ed.post_pass_n1222({"key": "2099-S1"}, dl, pl, "A receiver is appointed by the court.")
check("N3 hit: receiver and mediator dropped", pl == [] and {x["rule"] for x in ed.DROPPED} == {"private_appointee_actor"} and len(ed.DROPPED) == 2)
check("N3 near miss: the receiver of taxes stays", dl == [t])
ed.DROPPED.clear()
r3 = rec("2025-A5600-01", "a receiver", "a receiver shall not void a transfer of money.", agency="DFS", unit=None)
dl = [r3]
ed.post_pass_n1222({"key": "2025-A5600"}, dl, [], "Notwithstanding ... during the delinquency proceedings the superintendent as receiver may act.")
check("N3 near miss: the superintendent's insurance receiver stays", dl == [r3] and not ed.DROPPED)
# N1222_4
import json
ed.DROPPED.clear(); ed.DROPPED_ALL.clear()
ed.RESTORE_LOADED[0] = True
ed.RESTORE_BY_LAW.clear()
ed.RESTORE_BY_LAW["2099-S9"] = [{"law": "2099-S9", "gold_id": "g1", "quote": "Prescribing the requirements for publication of notices for the sale of bonds.", "dropped_by": "designation_no_actor", "expected_fields": {}}]
k1 = rec("2099-S9-01", "the comptroller", "Prescribing the requirements for publication of notices for the sale of bonds.", agency="State Comptroller", unit=None)
k2 = rec("2099-S9-02", "the comptroller", "Designating the office of the state treasurer as a depository of funds.", agency="State Comptroller", unit=None)
k1["matter_id"] = k2["matter_id"] = "2099-S9"
ed.drop(k1, "designation_no_actor", "x"); ed.drop(k2, "designation_no_actor", "x")
dl, pl = [], []
ed.n1222_4_restore({"key": "2099-S9"}, dl, pl, "")
check("N4 hit: the confirmed miss is kept with restored_by", dl == [k1] and k1["restored_by"] == "audit_confirmed_miss")
check("N4 near miss: another quote in the same law stays dropped", len(ed.DROPPED) == 1 and ed.DROPPED[0]["quote"].startswith("Designating"))
ed.RESTORE_BY_LAW.clear(); ed.DROPPED.clear(); ed.DROPPED_ALL.clear()
# switches off
ed.APPLY_N1222_1 = ed.APPLY_N1222_2 = ed.APPLY_N1222_3 = False
a3 = rec("2013-S6181-04", "The Authority", "The Authority shall convey.")
g3 = rec("2021-S4323-04", "the speaker of the assembly", "two members upon the recommendation of the speaker of the assembly"); g3["kind"] = "power"
dl, pl = [a3], [g3]
ed.post_pass_n1222(law, dl, pl, text)
check("switches off: nothing changes", a3["agency"] == "Counties" and pl == [g3])
print(f"{P} passed, {F} failed")
