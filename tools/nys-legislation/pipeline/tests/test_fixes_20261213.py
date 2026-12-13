"""Plain script: Dec 13 2026 fixes (B232 years-and-months offsets on the calendar). Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import effective_date as e  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
r = e.parse_effective("This act shall take effect one year and six months after it shall have become a law.", "2025-02-14")
check("B232 one year and six months is 18 calendar months", r["effective_date"] == "2026-08-14" and r["rule"] == "n_months_after_law")
check("B232 the stored clause keeps the law's words", "one year and six months" in r["raw_clause"])
r = e.parse_effective("This act shall take effect 2 years and 3 months after it shall have become a law.", "2025-02-14")
check("B232 digits work too", r["effective_date"] == "2027-05-14")
check("B232 plain clauses unchanged", e.parse_effective("This act shall take effect immediately.", "2025-02-14")["effective_date"] == "2025-02-14")
import extract_duties as ed  # noqa: E402
o = {"agency": "Westchester County Department of Public Works", "jurisdiction": "local"}
check("B233 county department resolves to Counties", ed.b233_county_body(o) and o["agency"] == "Counties" and o["agency_unit"] == "County of Westchester")
check("B233 a state agency is untouched", not ed.b233_county_body({"agency": "Department of Transportation", "jurisdiction": "state"}))
check("B233 'Local Or County Office' is untouched", not ed.b233_county_body({"agency": "Local Or County Office for the Aging", "jurisdiction": "local"}))
o = {"deadline_kind": "days_after_effective", "deadline_text": "Within one year and six months of the effective date of this section", "deadline_date": "2026-08-08"}
check("B232 deadline: one year and six months on the calendar", ed.calendar_deadline(o, ["2025-02-14"]) == "2026-08-14")
print(f"{P} passed, {F} failed")
