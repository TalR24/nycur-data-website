"""Nov 30 2026 (B144): 'Actuary of <NYC pension system>' named bodies are the NYC Office of the Actuary."""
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

for ag in ("Actuary of the New York City Teachers' Retirement System", "Actuary of the Police Pension Fund, Subchapter Two", "Actuary of the Board of Education Retirement System of the City of New York"):
    o = {"agency": ag, "agency_source": "named_body", "jurisdiction": "state"}
    check("B144 folds " + ag, ed.b144_nyc_actuary(o) and o["agency"] == "NYCOA" and o["jurisdiction"] == "nyc" and o["agency_unit"])
check("B144 leaves a state actuary alone", not ed.b144_nyc_actuary({"agency": "Actuary of the New York State and Local Retirement System", "agency_source": "named_body"}))
check("B144 only touches named_body", not ed.b144_nyc_actuary({"agency": "Actuary of the New York City Teachers' Retirement System", "agency_source": "crosswalk"}))
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
