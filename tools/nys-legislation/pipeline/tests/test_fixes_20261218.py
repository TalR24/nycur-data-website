"""Plain script: Dec 17 2026 agency folds (B250 local bodies, B146 named actors, B100 narrower group, B217 assessors). Prints 'N passed, M failed'.
Skips the data-backed check when the data cache is absent."""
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
def rec(**k):
    return dict({"agency": "Unspecified", "agency_unit": None, "agency_source": "unresolved", "quote": "", "actor_raw": ""}, **k)
o = rec(actor_raw="public libraries")
check("B250 public libraries -> Public libraries", ed.agency_folds_20261217(o) and o["agency"] == "Public libraries" and o["agency_source"] == "local_body_b250" and o["jurisdiction"] == "local")
o = rec(actor_raw="the chancellor of the state university of New York")
check("B250 SUNY chancellor -> SUNY", ed.agency_folds_20261217(o) and o["agency"] == "SUNY" and o["agency_source"] == "local_body_b250")
o = rec(actor_raw="local commissioners of social services")
check("B250 local social services -> Social services districts", ed.agency_folds_20261217(o) and o["agency"] == "Social services districts")
o = rec(actor_raw="the administrative judge of rochester city court")
check("B146 court actor -> Unified Court System", ed.agency_folds_20261217(o) and o["agency"] == "Unified Court System" and o["agency_source"] == "named_actor_b146")
o = rec(actor_raw="police department of the city of Yonkers")
check("B146 city police -> Cities, unit the city", ed.agency_folds_20261217(o) and o["agency"] == "Cities" and o["agency_unit"] == "City of Yonkers")
o = rec(actor_raw="the actuary", quote="the actuary of the New York city employees' retirement system shall certify")
check("B146 NYC actuary -> NYCOA", ed.agency_folds_20261217(o) and o["agency"] == "NYCOA" and o["jurisdiction"] == "nyc")
o = rec(actor_raw="the actuary", quote="the actuary shall certify")
check("B146 an actuary with no NYC system is left", not ed.agency_folds_20261217(o) and o["agency"] == "Unspecified")
o = {"agency": "Municipalities (all)", "agency_unit": "County of Nassau", "actor_raw": "the legislative body of such approved assessing unit", "quote": "the legislative body of such approved assessing unit shall adopt a local law"}
check("B100 is off after its blind check (0/5, Dec 17 2026)", ed.APPLY_B100 is False)
o = {"agency": "Municipalities (all)", "agency_unit": None, "actor_raw": "a special assessing unit that is not a city", "quote": "x"}
check("B100 'not a city' is left", not ed.agency_folds_20261217(o) and o["agency"] == "Municipalities (all)")
o = {"agency": "Assessors (local)", "agency_unit": None, "actor_raw": "the assessor", "quote": "The assessor of the Town of Orangetown shall enter the exemption."}
check("B217 assessor of a named town -> Towns", ed.agency_folds_20261217(o) and o["agency"] == "Towns" and o["agency_unit"] == "Town of Orangetown" and o["agency_source"] == "assessor_locality_b217")
o = {"agency": "Assessors (local)", "agency_unit": None, "actor_raw": "the assessor", "quote": "The assessor shall approve the application."}
check("B217 no locality: 'Assessors (local)' is left as is", not ed.agency_folds_20261217(o) and o["agency"] == "Assessors (local)")
o = {"agency": "Department of Transportation", "jurisdiction": "state", "agency_source": "alias", "actor_raw": "the commissioner of transportation", "quote": "x"}
check("a state agency is untouched", not ed.agency_folds_20261217(o) and o["agency"] == "Department of Transportation")
o = {"agency": "Towns", "agency_unit": "Town of Orangetown", "agency_source": "group", "actor_raw": "the town board", "quote": "x"}
check("an already-resolved record is untouched", not ed.agency_folds_20261217(o) and o["agency"] == "Towns" and o["agency_source"] == "group")
data = HERE.parent.parent / "data" / "duties"
if data.exists():
    import json
    n = sum(1 for f in data.glob("*.json") for r in json.loads(f.read_text()).get("obligations", []) if r.get("agency_source") in ("local_body_b250", "named_actor_b146", "narrower_group_b100", "assessor_locality_b217"))
    check("data cache readable", n >= 0)
print(f"{P} passed, {F} failed")
