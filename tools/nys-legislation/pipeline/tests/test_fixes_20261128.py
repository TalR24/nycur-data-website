"""Nov 27 2026 (B127): a county clerk named as its own body resolves to Counties."""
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

for ag in ("County Clerk", "County Clerk's Office", "County Clerk Or the County Treasurer"):
    o = {"agency": ag, "agency_source": "named_body", "agency_unit": None}
    check("B127 folds " + ag, ed.b127_county_clerk(o) and o["agency"] == "Counties" and o["agency_unit"] == "County clerk")
o = {"agency": "County Clerk", "agency_source": "named_body", "agency_unit": "County of Erie"}
check("B127 keeps a named county", ed.b127_county_clerk(o) and o["agency_unit"] == "County of Erie")
check("B127 leaves the crosswalk alone", not ed.b127_county_clerk({"agency": "County Clerk", "agency_source": "crosswalk"}))
check("B127 leaves a city register alone", not ed.b127_county_clerk({"agency": "City Register", "agency_source": "named_body"}))
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
