"""Night 20261228: provisos of a wholly new subdivision, New York City by population, the mayoral control extension, 'deemed timely filed'."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402

DATA = HERE.parents[1] / "data"
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


OLD = "Section 1. Section 460 of the real property tax law is amended to read as follows:\n\n1. Property owned by a clergyman shall be exempt from taxation to the extent of fifteen hundred dollars of its assessed value. "
P = "provided further, such local law may authorize such exemption to be granted concurrently with other benefits."
new_unit = OLD + "{{(4) (a) The governing board of a county may adopt a local law to provide the exemption authorized by this section; " + P + "}}"
bare = OLD + "2. The county may adopt a local law to provide the exemption{{; " + P + "}}"
item = OLD + "2. The county may exempt: (a) land; {{(b) any building, " + P + "}}"
check("a proviso of a wholly new subdivision is new", not N.proviso_widens_existing(P, new_unit))
check("a proviso added to an existing sentence widens it", N.proviso_widens_existing(P, bare))
check("a proviso on a new list item with no rule of its own widens the list", N.proviso_widens_existing(P, item))


def holder(actor, agency, unit=None):
    f = N.nyc_by_size({"actor_raw": actor, "agency": agency, "agency_unit": unit})
    return f and f["agency"]


check("city school district of a city of one million", holder("a city school district of a city having a population of one million or more", "City School District of a City Having a Population of One Million Or More") == "NYCPS")
check("more than one million", holder("any city school district in a city having a population of more than one million", "School districts") == "NYCPS")
check("governing body of a city of one million", holder("The governing body of any city having a population of one million or more, acting through its local legislative body", "Unspecified") == "New York City")
check("five million social services district", holder("such local social services district", "Local Social Services District With a Population of Five Million Or More") == "New York City")
for a in ("any municipal corporation outside of a city with a population of one million or more", "municipal corporation other than a city with a population of one million or more",
          "Each city with a population of less than one million", "a city with a population of one million or less", "the governing board of a city with such a population"):
    check("not New York City: " + a, holder(a, "Unspecified") is None)
check("the mayoral control extension", holder("New York city school construction authority, board of education, and community boards", "SCA") == "NYCPS")
check("the authority's own duty stays", holder("the New York city school construction authority", "SCA") is None)

d = [{"obligation_id": "2099-S1-01", "quote": "Such application if filed within one year shall be deemed as timely filed."},
     {"obligation_id": "2099-S1-02", "quote": "the comptroller shall accept such application if filed within one year"}]
N.post_pass_audit_1228({"key": "2099-S1"}, d, [])
check("deemed timely filed is no duty, accepting it is", [o["obligation_id"] for o in d] == ["2099-S1-02"])

D = [r for k, n in (("duties", "obligations"), ("powers", "powers")) for f in sorted((DATA / k).glob("20??.json")) for r in json.load(open(f))[n]]
left = [r["obligation_id"] for r in D if N.nyc_by_size(r)]
check("no stored record hides New York City behind its size %s" % left[:5], not left)
left = [r["obligation_id"] for r in D if r["kind"] == "duty" and N.DEEMED_TIMELY.search(r["quote"])]
check("no stored 'deemed timely filed' duty %s" % left[:5], not left)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
