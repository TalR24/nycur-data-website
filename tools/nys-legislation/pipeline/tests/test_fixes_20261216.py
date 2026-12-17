"""Plain script: Dec 16 2026 fixes (B246 section-based deadlines). Prints 'N passed, M failed'."""
import sys, json, glob
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
o = {"deadline_text": "No later than one year after the effective date of this subdivision", "deadline_date": "2026-02-14"}
check("B246 counts from the section's date", ed.b246_rebase(o, ["2025-02-14"], "2025-06-19") == "2026-06-19")
o2 = {"deadline_text": "within ninety days after the effective date", "deadline_date": "2025-05-15"}
check("B246 days counted from the section's date", ed.b246_rebase(o2, ["2025-02-14"], "2025-06-19") == "2025-09-17")
o3 = {"deadline_text": "No later than one year after the effective date of this subdivision", "deadline_date": "2026-03-01"}
check("B246 leaves a date that is no offset of the old base", ed.b246_rebase(o3, ["2025-02-14"], "2025-06-19") is None)
recs = []
for f in glob.glob(str(HERE.parent.parent / "data" / "duties" / "2025.json")):
    recs = next(v for v in json.load(open(f)).values() if isinstance(v, list))
r = [x for x in recs if x["obligation_id"] == "2025-A914-07"]
if r:
    check("B246 2025-A914-07 stored 2026-06-19", r[0]["deadline_date"] == "2026-06-19")
check("X-10 members choosing a chair 'from their number' within 10 days is procedure", ed.x10_board_procedure("They shall within 10 days after their election and qualification, meet and choose from their number, by majority vote, a chairman and a clerk of such board."))
check("X-10 a vacancy with a deadline still stays a duty", not ed.x10_board_procedure("Any vacancy shall be filled within thirty days in the same manner as the original appointment."))
print(f"{P} passed, {F} failed")
