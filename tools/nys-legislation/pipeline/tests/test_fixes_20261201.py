"""Dec 1 2026: pension rate-table rows are not records (B151); 'shall have appointments' is a duty (B152)."""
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

row = "NYCERS 1 1/4% July 1, 2011 to June 30, 2025 NYCTRS 1 1/4% July 1, 2011 to June 30, 2025"
check("B151 matches a rate row", bool(ed.B151_RATE_ROW.search(row)) and not ed.B151_VERB.search(row))
g = ed.gate_record({"quote": row, "quote_verified": True, "agency": "X", "actor_raw": "x"}, row, False)
check("B151 gate drops the row", bool(g) and g[0] == "rate_table_row")
bond = "bonds or renewal bond anticipation notes in the aggregate principal amount of $120,000 for the purpose of refinancing"
check("B151 leaves a bond list item alone", not ed.B151_RATE_ROW.search(bond))
check("B151 leaves a duty that cites a rate alone", bool(ed.B151_VERB.search("The actuary shall set the rate at 7% for July 1, 2011 to June 30, 2025.")))
check("B152 matches 'shall have appointments'", bool(ed.B152_APPOINTMENTS.search("Additionally, the following shall have appointments to the board: the county executive of Onondaga county, two")))
check("flags on", ed.APPLY_B151 and ed.APPLY_B152)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
