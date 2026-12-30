"""Night 20261224: N1224_1 to N1224_4 and the validator checks taken from the Council tracker (L-06, L-11). Prints 'N passed, 0 failed'."""
import json, sys
from collections import defaultdict
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import extract_duties as ed
import validate_duties as vd

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)


def rec(i, quote, agency="DOH", **k):
    return dict({"obligation_id": "2023-S1-%02d" % i, "matter_id": "2023-S1", "agency": agency, "actor_raw": "the commissioner", "quote": quote, "kind": "duty", "deadline_kind": "none", "deadline_date": None}, **k)


def run(*rs, signed="2023-06-01"):
    ed.DROPPED[:] = []
    d = [dict(r) for r in rs]
    ed.post_pass_n1224({"key": rs[0]["matter_id"], "enactment_date": signed}, d, [], "{{" + " ".join(r["quote"] for r in rs) + "}}")
    return d


make = "The commissioner shall prepare and submit an annual report to the governor."
cont = "Such report shall include the number of inspections made."
check("contents beside the stored report duty are dropped", len(run(rec(1, make), rec(2, cont))) == 1 and ed.DROPPED[0]["rule"] == "contents_of_stored_duty")
check("contents with no stored parent stay", len(run(rec(2, cont))) == 1)
check("another body's report is no parent", len(run(rec(1, make, agency="DOS"), rec(2, cont))) == 2)
check("a mention that makes nothing is no parent", len(run(rec(1, "The commissioner shall be guided by past experience in each report."), rec(2, cont))) == 2)
check("new contents of an existing report stay (X-16)", len(run(rec(1, make), rec(2, cont, extends_existing=True))) == 2)
name = 'The bridge on state route nine in the town of Hancock shall be designated and known as the "Lt. Cameron N. Hall Memorial Bridge".'
check("a naming clause is no record", run(rec(1, name, agency="NYSDOT")) == [])
check("the sign duty stays", len(run(rec(1, "The commissioner of transportation shall provide for the installation and maintenance of adequate signs.", agency="NYSDOT"))) == 1)
check("designating a lead agency is not a naming clause", len(run(rec(1, "The department shall be designated the lead agency."))) == 1)
r = run(rec(1, "The department shall adopt a plan.", deadline_kind="on_effective_date", deadline_date="2023-04-01"))[0]
check("a retroactive effective date is no deadline", r["deadline_date"] is None)
r = run(rec(1, "The department shall adopt a plan.", deadline_kind="on_effective_date", deadline_date="2023-06-01"))[0]
check("the signing date stays", r["deadline_date"] == "2023-06-01")
check("any police officer has no municipal holder", run(rec(1, "arrest", agency="Municipalities (all)", actor_raw="any peace officer acting pursuant to their special duties or police officer"))[0]["agency"] == "Unspecified")
check("a city's police officer keeps it", run(rec(1, "arrest", agency="Municipalities (all)", actor_raw="police officer in the employ of a city"))[0]["agency"] == "Municipalities (all)")

one = lambda **k: run(rec(1, "To collect all license fees.", **k))[0]
check("a body the act mentions gives way to the one the reader named", one(agency="Niagara River Greenway Commission", agency_source="act_created", actor_resolved_model="new york state gaming commission")["agency"] == "Gaming Commission")
check("an act-created body the reader agrees with stays", one(agency="Norwood-Norfolk School District", agency_source="act_created", actor_resolved_model="the board of trustees")["agency"] == "Norwood-Norfolk School District")
check("the City Comptroller is not the State's", one(agency="State Comptroller", actor_resolved_model="New York City Comptroller")["agency"] == "Comptroller of the City of New York")
check("the State Comptroller stays", one(agency="State Comptroller", actor_resolved_model="state comptroller")["agency"] == "State Comptroller")
check("the New York City board of education is not a generic school district", one(agency="School districts", actor_resolved_model="New York city board of education")["agency"] == "NYCPS")
check("another city's board stays with school districts", one(agency="School districts", actor_resolved_model="board of education of the city of Yonkers")["agency"] == "School districts")
check("shall be responsible is continuing", run(rec(1, "The division shall be responsible for the supervision of games.", deadline_kind="on_effective_date", deadline_date="2023-07-01", recurrence="ongoing"))[0]["deadline_kind"] == "none")
check("a one-time selection keeps its date", run(rec(1, "The commission shall be responsible for selecting the design of the statue.", deadline_kind="on_effective_date", deadline_date="2023-07-01", recurrence="one-time"))[0]["deadline_kind"] == "on_effective_date")
check("a drafting notice is no duty", run(rec(1, "The legislative bill drafting commission is hereby directed to effectuate this provision, and shall be guided by a memorandum.", agency="Legislature")) == [])


def val(text, *rs):
    h, s = defaultdict(list), defaultdict(list)
    vd.transfer_checks([(r, "duty") for r in rs], lambda o: text, h, s)
    return h, s


h, _ = val("[The commissioner shall prepare a report.] {{The commissioner may prepare a report.}}", rec(1, "The commissioner shall prepare a report."))
check("a quote only in deleted text is a hard failure", h["quote_inside_deleted_text"])
h, _ = val("", rec(1, make), rec(2, make))
check("identical records are a hard failure", h["identical_duplicate_records"])
h, s = val("", rec(1, make, deadline_kind="days_after_effective", deadline_date="2023-07-01", deadline_text="within 30 days after receipt of the application", enactment_date="2023-06-01"))
check("an event-anchored date is listed", s["event_anchored_deadline_dated"] and not h)

S = [r for y in range(2009, 2027, 2) for k, kk in (("duties", "obligations"), ("powers", "powers")) for r in json.load(open(ed.DATA / k / ("%d.json" % y)))[kk]]
check("no deadline precedes signing", not [r["obligation_id"] for r in S if r.get("deadline_date") and str(r["deadline_date"])[:10] < str(r["enactment_date"])[:10]])
check("no naming clause is stored", not [r["obligation_id"] for r in S if r["kind"] == "duty" and ed.N1224_NAMED.search(r["quote"]) and not ed.N1224_ACTS.search(r["quote"])])
check("Sullivan County's community preservation power is stored", len([r for r in S if r["matter_id"] == "2025-S8938"]) == 2)
RF = json.load(open(ed.RECHECK_FIXES_FILE))["records"]
check("no stored holder overrides a body the reader named", not [r["obligation_id"] for r in S if ed.n1224_named_body(r) and "agency" not in ((RF.get(r.get("recheck_fix")) or {}).get("fixes") or {})])          # a holder two readers set by hand outranks the first reader (2017-S7509-79)
check("the privacy policy record gold calls real is stored", [r for r in S if r["matter_id"] == "2023-A2852" and "privacy policy" in r["quote"]])
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
