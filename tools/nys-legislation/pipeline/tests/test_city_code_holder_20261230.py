"""Dec 30 2026: a State law that amends New York City's own code means the City's bodies, and another city's council is not a City of New York body."""
import json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import extract_duties as N

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL", name)


def rec(**k):
    return dict({"agency": "NYSDOT", "jurisdiction": "state", "actor_raw": "the department", "citation": "Administrative Code of the City of New York § 19-190"}, **k)


T = json.load(open(N.DATA / "agency_name_merge.json"))["merge"]
r = rec(); N.merge_agency_names([r])
check("the department of title 19 is the City's", (r["agency"], r["jurisdiction"]) == ("DOT", "nyc"))
r = rec(citation="Vehicle and Traffic Law § 1642"); N.merge_agency_names([r])
check("a State code keeps the State department", r["agency"] == "NYSDOT")
r = rec(citation="Nassau County Administrative Code § 6-41.0"); N.merge_agency_names([r])
check("another county's code is not the City's", r["agency"] == "NYSDOT")
r = rec(actor_raw="the state commissioner of transportation"); N.merge_agency_names([r])
check("a State officer named in the City's code stays", r["agency"] == "NYSDOT")
r = rec(agency="State agencies", actor_raw="agencies", citation="New York City Charter § 1063"); N.merge_agency_names([r])
check("agencies in the Charter are the City's", r["jurisdiction"] == "nyc")
r = rec(agency="State agencies", actor_raw="agencies", citation="State Administrative Procedure Act § 202"); N.merge_agency_names([r])
check("agencies in a State act stay", r["jurisdiction"] == "state")
r = rec(agency="Common Council of the City of Buffalo", jurisdiction="local", citation="Tax Law § 1210"); N.merge_agency_names([r])
check("another city's council", (r["agency"], r["agency_unit"]) == ("Cities", "City of Buffalo"))
rows = [o for y in N.PILOT_SESSIONS for d, n in (("duties", "obligations"), ("powers", "powers")) for o in json.load(open(N.DATA / d / ("%d.json" % y)))[n]]
bad = [o["obligation_id"] for o in rows if N.city_code_holder(dict(o), T)]
check("no stored record still has the wrong body %s" % bad[:5], not bad)
print("%d passed, %d failed" % (passed, failed)); sys.exit(1 if failed else 0)
