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
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
