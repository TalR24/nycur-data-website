"""Plain script: Dec 18 2026 holder folds (B130, B147, B178, B79, B53, B78, B81, B211, B253, B189). Prints 'N passed, M failed'.
Skips the data-backed check when the text cache is absent."""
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
def rec(agency, raw, src=None, unit=None, quote="", **o):
    return dict({"agency": agency, "actor_raw": raw, "agency_source": src, "agency_unit": unit, "quote": quote, "jurisdiction": "local"}, **o)
# B130
r = rec("Unspecified", "the commissioner of the department responsible for the licensure or certification for each type of adult care facility", "unresolved")
check("B130 adult care licensing commissioner is DOH", ed.b130_adult_care(r, "adult care facilities shall allow visitors") and r["agency"] == "DOH")
r = rec("Unspecified", "the commissioner of the department responsible for the licensure or certification of tow trucks", "unresolved")
check("B130 near miss: no adult care in the law", not ed.b130_adult_care(r, "tow truck operators") and r["agency"] == "Unspecified")
# B147
r = rec("Towns", "x", unit="Town of Ballston on")
check("B147 trailing 'on' trimmed", not ed.APPLY_B147 or (ed.b147_unit_junk(r) and r["agency_unit"] == "Town of Ballston"))  # B147 is OFF since Dec 18 2026 (holder_verdicts_20261218.json)
r = rec("School districts", "x", unit="Same Manner Which School District")
check("B147 clause unit cleared", not ed.APPLY_B147 or (ed.b147_unit_junk(r) and r["agency_unit"] is None))  # B147 is OFF since Dec 18 2026 (holder_verdicts_20261218.json)
r = rec("Towns", "x", unit="Town of Ballston")
check("B147 near miss: clean unit untouched", not ed.b147_unit_junk(r))
check("B147 named_locality drops a trailing 'on'", not ed.APPLY_B147 or (ed.named_locality("the board of the town of ballston on") == ("Towns", "Town of Ballston")))  # B147 is OFF since Dec 18 2026 (holder_verdicts_20261218.json)
# B178
r = rec("Cities", "x", unit="City of Cortland Common Council")
check("B178 governing body cut from the unit", ed.b178_body_unit(r) and r["agency_unit"] == "City of Cortland")
r = rec("Towns", "x", unit="Town of Mohawk Fire District")
check("B178 fire district unit under Towns is Fire districts", ed.b178_body_unit(r) and r["agency"] == "Fire districts")
r = rec("Cities", "x", unit="City of Troy")
check("B178 near miss: plain locality unit", not ed.b178_body_unit(r))
r = rec("SUNY", "x", unit="Board of Trustees", jurisdiction="state")
check("B178 near miss: SUNY board of trustees untouched", not ed.b178_body_unit(r))
# B79 (off after the gold check)
check("B79 is off after the gold check", ed.APPLY_B79 is False)
r = rec("Governor", "the governor", unit="Commission on Judicial Compensation", quote="3 shall be appointed by the governor", jurisdiction="state")
check("B79 off leaves the unit", not ed.b79_unit(r) and r["agency_unit"] == "Commission on Judicial Compensation")
# B53
r = rec("Local Or County Office for the Aging", "the local or county office for the aging", "named_body")
check("B53 local office for the aging is Counties", ed.b53_b78_b253_named(r) and r["agency"] == "Counties")
r = rec("Director of the State Office for the Aging", "the director of the state office for the aging", "named_body")
check("B53 near miss: State office untouched", not ed.b53_b78_b253_named(r))
# B78
r = rec("School Personnel", "a teacher, school nurse", "named_body")
check("B78 school personnel is School districts", ed.b53_b78_b253_named(r) and r["agency"] == "School districts")
r = rec("Public schools (all)", "a superintendent of schools or, in a school other than a school district, the school administrator")
check("B78 superintendent of schools is School districts", ed.b53_b78_b253_named(r) and r["agency"] == "School districts")
r = rec("District Attorney", "the district attorney", "named_body")
check("B78 district attorney is Counties", ed.b53_b78_b253_named(r) and r["agency"] == "Counties" and r["agency_unit"] == "District attorney")
r = rec("District Attorney", "the district attorney of New York county", "named_body")
check("B78 near miss: a New York City district attorney is left", not ed.b53_b78_b253_named(r))
# B81
t = "the city of New York shall issue bonds. the city may refund them."
r = rec("Cities", "the city")
check("B81 bare 'the city' in a NYC-only law is New York City", ed.b81_nyc_bare(r, t) and r["agency"] == "New York City" and r["jurisdiction"] == "nyc")
r = rec("Cities", "the city")
check("B81 near miss: law also names the city of Buffalo", not ed.b81_nyc_bare(r, t + " sales by the city of Buffalo"))
r = rec("Cities", "the city of Albany")
check("B81 near miss: a named city is left", not ed.b81_nyc_bare(r, t))
# B211
t = "Adjudication shall be by a traffic violations bureau in the city of Syracuse, and the city of Syracuse may adopt a program."
r = rec("Traffic Violations Bureau", "a traffic violations bureau", "named_body")
check("B211 bureau in a one-city law is that city", not ed.APPLY_B211 or (ed.b211_bureau(r, t) and r["agency"] == "Cities" and r["agency_unit"] == "City of Syracuse"))  # B211 is OFF since Dec 18 2026 (holder_verdicts_20261218.json)
r = rec("Traffic Violations Bureau", "a traffic violations bureau", "named_body")
check("B211 near miss: law names two localities", not ed.b211_bureau(r, t + " the village of Pelham Manor"))
r = rec("Cities", "a traffic violations bureau", None, unit="City of Yonkers")
check("B211 near miss: already a city is left", not ed.b211_bureau(r, t))
# B253
r = rec("Unspecified", "A marshal of the city of New York", "unresolved")
check("B253 NYC marshal is New York City", ed.b53_b78_b253_named(r) and r["agency"] == "New York City" and r["agency_unit"] == "New York City marshals")
r = rec("Unspecified", "a public administrator", "unresolved")
check("B253 public administrator is Counties", ed.b53_b78_b253_named(r) and r["agency"] == "Counties")
r = rec("Unspecified", "the public administrator of the estate trustee", "unresolved")
check("B253 near miss: longer phrase left", not ed.b53_b78_b253_named(r))
# B189
r = rec("Administrator Designated By the Chancellor to Supervise District Seventy-Five Schools and Programs", "the administrator designated by the chancellor to supervise district seventy-five schools and programs", "named_body")
check("B189 D75 administrator is NYCPS", ed.b189_chancellor_admin(r) and r["agency"] == "NYCPS")
r = rec("Chancellor", "the chancellor", "named_body")
check("B189 near miss: the chancellor", not ed.b189_chancellor_admin(r))
# wrapper keeps a named specific body
r = rec("DOH", "the commissioner of health", None, jurisdiction="state")
check("wrapper leaves a State agency", not ed.agency_folds_20261218(r, "adult care facilities"))
# data-backed
p = HERE.parent / "cache" / "text_marked" / "2021-S614.txt"
if p.exists():
    t = p.read_text()
    r = rec("Unspecified", "the commissioner of the department responsible for the licensure or certification for each type of adult care facility", "unresolved")
    check("B130 2021-S614 text carries adult care", ed.agency_folds_20261218(r, t) and r["agency"] == "DOH")
else:
    print("skip: text cache absent")
print(f"{P} passed, {F} failed")
