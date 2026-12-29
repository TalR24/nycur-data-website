"""Dec 29 2026 (audit 20261229): local bodies named by their class, a yearly date left out, an authority's own officer, wider quotes taken from another section."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


def holder(actor, model="", agency="Unspecified", source="unresolved"):
    return N.local_class_holder({"actor_raw": actor, "actor_resolved_model": model, "agency": agency, "agency_source": source})


check("a local government entity is a municipality", holder("the governing body of the Local government entity to be dissolved", "local government entities") == "Municipalities (all)")
check("county, city, town or village", holder("a county, city, town or village", "counties, cities, towns and villages") == "Municipalities (all)")
check("a police officer stays unspecified", holder("a police officer", "local government entities") is None)
check("a terminal operator stays unspecified", holder("the terminal operator of an airport", "local government units") is None)
check("a holder already found is left alone", holder("each local government unit", "local governmental units", agency="Counties", source="group") is None)
check("the made-up school board is the district", holder("", agency="Board of Education and the Trustees Or Sole Trustee of Every School District", source="named_body") == "School districts")
check("a village's governing board is the village", holder("", agency="Governing Board of a Village", source="named_body") == "Villages")
check("a list of localities is all of them", holder("", agency="Governing Board of a County, City, Town Or Village", source="named_body") == "Municipalities (all)")
check("a real board keeps its name", holder("", agency="Board of Trustees of the State University", source="named_body") is None and holder("", agency="Governing Board of a Water Improvement District", source="named_body") is None)


def yearly(q, base="2019-01-24", kind="none", d=None):
    return N.yearly_date_left_out({"quote": q, "deadline_kind": kind, "deadline_date": d}, base)


check("the first such day after signing", yearly("The state board shall, by February first in the year of each general election, transmit a certificate") == "2019-02-01")
check("next year when the day has passed", yearly("shall report by January thirty-first of each year", "2013-06-24") == "2014-01-31")
check("a first day tied to an event is no date", yearly("On or before November first of each year, beginning one year after the initial deposit, the commissioners shall report") is None)
check("a date for setting the hour is not the duty's", yearly("A convention shall be held at an hour and place set by the retirement board on or before May first of each year") is None)
check("a start is no deadline", yearly("on or after August fifteenth of each year the commissioner shall procure a report") is None)
check("a stored deadline is kept", yearly("shall report by January first of each year", kind="fixed_date", d="2020-01-01") is None)


def run(recs):
    N.post_pass_audit_1229({"key": "T", "enactment_date": "2021-11-03"}, recs, [])
    return recs


A = {"actor_raw": "the authority", "agency": "Troy Industrial Development Authority", "agency_full": "Troy Industrial Development Authority", "agency_org_type": "public authority", "jurisdiction": "local"}
CFO = {"actor_raw": "the authority's appointed chief financial officer", "agency": "Cities", "agency_unit": "City of Troy"}
r = run([dict(A), dict(CFO), {"actor_raw": "the mayor", "agency": "Cities", "agency_unit": "City of Troy"}])
check("an authority's officer is the authority %s" % r[1], r[1]["agency"] == A["agency"] and r[1]["agency_unit"] is None and r[1]["agency_org_type"] == "public authority")
check("the mayor is still the city", r[2]["agency_unit"] == "City of Troy")
check("two authorities in one law decide nothing", run([dict(A), dict(A, agency="Other Authority"), dict(CFO)])[2]["agency"] == "Cities")

TEXT = "§ 1. {{All records shall be open to the department of investigation for an inquiry.}} § 2. (vii) the subject; {{(viii) the department of investigation for an inquiry}}."
V = {"old": "the department of investigation for an inquiry", "new": "All records shall be open to the department of investigation for an inquiry."}
check("a wider sentence from another section is refused", N.widen_ambiguous(V, TEXT))
check("a checked section is allowed", not N.widen_ambiguous(dict(V, section_checked="x"), TEXT))
check("one place is never ambiguous", not N.widen_ambiguous(V, TEXT.split("§ 2.")[0]))

N.QUOTE_WIDEN.clear(); N.QUOTE_WIDEN[None] = None
N.QUOTE_WIDEN["2099-S1"] = {N._rc_key("post such guidelines", "the agency"): [{"old": "post such guidelines", "new": "the agency shall post such guidelines", "citation": "§ 1"}]}
two = [{"quote": "post such guidelines", "actor_raw": "the agency", "citation": c} for c in ("§ 1", "§ 2")]
N.widen_quotes({"key": "2099-S1"}, two, "The agency shall post such guidelines.")
check("a wider quote reaches its own section only", two[0]["quote"].startswith("the agency shall") and two[1]["quote"] == "post such guidelines")
N.QUOTE_WIDEN.clear()
amb = [w["obligation_id"] for w in json.load(open(N.DATA / "quote_widen.json"))["records"] if (HERE.parent / "cache/text_marked" / (w["law"] + ".txt")).exists() and N.widen_ambiguous(w, open(HERE.parent / "cache/text_marked" / (w["law"] + ".txt")).read())]
check("every wider quote that could fit two sections was read %s" % amb[:5], not amb)

D = [x for k, p in (("duties", "obligations"), ("powers", "powers")) for f in sorted((N.DATA / k).glob("20*.json")) for x in json.load(open(f))[p]]
check("no stored record left to its class name", not [x["obligation_id"] for x in D if N.local_class_holder(x)][:5])
left = [x["obligation_id"] for x in D if x["kind"] == "duty" and N.yearly_date_left_out(x, x.get("effective_date") or x.get("enactment_date"))]
check("no yearly date left out %s" % left[:5], not left)
S = {x["obligation_id"]: x for x in D}
check("yearly duties with a stated day have it", all(S[i]["deadline_date"] == d for i, d in {"2009-S4242-01": "2010-04-01", "2011-A7908-01": "2012-06-15", "2019-S6532-02": "2020-02-21", "2023-S1343-03": "2023-12-31"}.items() if i in S))
check("the Troy authority's officer reached the data", S["2021-S7082-10"]["agency"] == "Troy Industrial Development Authority" if "2021-S7082-10" in S else True)
print("%d passed, %d failed" % (ok, bad))
