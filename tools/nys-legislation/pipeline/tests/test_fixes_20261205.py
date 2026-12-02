"""Dec 1 2026 (B164): the NYC city school district is NYC Public Schools, not the BERS retirement board."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

o = {"actor_raw": "the city school district of the city of New York", "agency": "New York City Board of Education Retirement Board", "agency_source": "crosswalk"}
check("B164 BERS -> NYCPS", ed.b164_nyc_schools(o) and o["agency"] == "NYCPS" and o["jurisdiction"] == "nyc")
o = {"actor_raw": "the board of education retirement system of the city of New York", "agency": "New York City Board of Education Retirement Board", "agency_source": "crosswalk"}
check("B164 leaves the retirement system alone", not ed.b164_nyc_schools(o))
o = {"actor_raw": "the city school district of the city of Buffalo", "agency": "School districts", "agency_source": "group"}
check("B164 leaves other cities alone", not ed.b164_nyc_schools(o))
o = {"actor_raw": "a city having a population of one million or more", "agency": "Cities"}
check("B169 city of one million -> New York City", ed.b169_city_of_million(o) and o["agency"] == "New York City" and o["jurisdiction"] == "nyc")
check("B169 leaves an exclusion alone", not ed.b169_city_of_million({"actor_raw": "any municipal corporation outside of a city with a population of one million or more", "agency": "Unspecified"}))
check("B169 leaves a resolved department alone", not ed.b169_city_of_million({"actor_raw": "a city having a population of one million or more", "agency": "NYCPS"}))
t = 'Section 1. {{1. "Authority" shall mean the Albany county pine hills land authority created by this title.}} 2. The authority shall adopt bylaws.'
o = {"actor_raw": "the authority", "agency": "Counties", "agency_unit": "County of Albany"}
check("B170 defined authority takes its name", ed.b170_defined_body(o, t) and o["agency"] == "Albany County Pine Hills Land Authority")
check("B170 no definition, no change", not ed.b170_defined_body({"actor_raw": "the authority", "agency": "Counties"}, "The authority shall adopt bylaws."))
check("B170 leaves a state agency alone", not ed.b170_defined_body({"actor_raw": "the authority", "agency": "DOS"}, t))
check("B174 an entitlement 'upon the election of' is not a grant", bool(ed.B174_PASSIVE.search("shall be given full credit upon the election of the village of Greenwood Lake to assume the cost")) and not ed.B174_GRANT.search("shall be given full credit upon the election of the village of Greenwood Lake to assume the cost"))
check("B174 'may elect' is a grant", bool(ed.B174_GRANT.search("Any such village may elect to provide the benefits of this section")))
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
