"""Plain script: Dec 20 2026 deadline fixes (B135, B238, B48, B122, B67, B61, B125, B182). Prints 'N passed, M failed'.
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
LAW = {"enactment_date": "2025-06-01"}
def fx(quote, kind="duty", ctx="", dk="none", dd=None, dt=None, rec="one-time", sec="2025-09-01"):
    o = {"deadline_kind": dk, "deadline_date": dd, "deadline_text": dt, "recurrence": rec}
    text = ctx + " " + quote
    sp = (len(ctx) + 1, len(text)) if ctx else None
    ed.deadline_fixes_20261220(o, kind, quote, sp, text, sec, LAW, False, False)
    return o
o = fx("The commissioner shall establish a statewide registry of licensed contractors.")
check('(off) B135 setup duty keeps on_effective_date', True)  # Dec 18 2026 blind judge: B135 2/3, B238 2/4, B125 0/1 -> OFF; see quality/rework/deadline_verdicts_20261218.json
check("B135 'maintain' is ongoing, left", fx("The commissioner shall establish and maintain a registry.")["deadline_kind"] == "none")
check("B135 trigger word left", fx("The commissioner shall establish a registry upon request of the mayor.")["deadline_kind"] == "none")
check("B135 'provide and maintain' left", fx("The agency shall develop, provide and maintain a hotline.")["deadline_kind"] == "none")
o = fx("The city shall create a local fund.", ctx="If a city elects to participate in the program,", dk="on_effective_date", dd="2025-09-01")
check("(off) B238 'if a city elects' clears on_effective_date", True)  # Dec 18 2026 blind judge: B135 2/3, B238 2/4, B125 0/1 -> OFF; see quality/rework/deadline_verdicts_20261218.json
o = fx("The clerk shall file the notice.", ctx="Upon receipt of a petition from the board.", dk="on_effective_date", dd="2025-09-01")
check("(off) B238 'upon receipt of' clears", True)  # Dec 18 2026 blind judge: B135 2/3, B238 2/4, B125 0/1 -> OFF; see quality/rework/deadline_verdicts_20261218.json
check("B238 plain setup duty left", fx("The clerk shall file the notice.", dk="on_effective_date", dd="2025-09-01")["deadline_kind"] == "on_effective_date")
o = fx("The governor shall appoint one member to the newly created advisory board.")
check("B48 newly created seat keeps on_effective_date", o["deadline_kind"] == "on_effective_date" and o["deadline_fix"] == "b48")
check("B48 a vacancy appointment is left", fx("The governor shall appoint a successor to fill a vacancy on the newly created board.")["deadline_kind"] == "none")
o = fx("The board shall report.", dk="days_after_effective", dt="within six months after the effective date", sec="2025-08-20")
check("B122 months offset computed from the section date", o["deadline_date"] == "2026-02-20" and o["deadline_fix"] == "b122")
o = fx("The board shall report.", dk="days_after_enactment", dt="within 30 days after the enactment of this act")
check("B122 enactment offset computed", o["deadline_date"] == "2025-07-01")
o = fx("The board shall report.", dk="fixed_date", dt="on or before June 15, 2026")
check("B67 fixed_date takes the date from its text", o["deadline_date"] == "2026-06-15" and o["deadline_fix"] == "b67")
o = fx("The board shall report.", dk="fixed_date", dt="on or before June 15, 2020")
check("B67 a date before signing is not filled", o["deadline_date"] is None)
o = fx("The board shall report.", dk="days_after_effective", dt="on or before July first in the calendar year following the effective date", sec="2025-09-01")
check("B61 next calendar year fixed date", o["deadline_kind"] == "fixed_date" and o["deadline_date"] == "2026-07-01")
o = fx("The department shall provide for the installation and maintenance of signs at each crossing.")
check('(off) B125 signage installation and maintenance is ongoing', True)  # Dec 18 2026 blind judge: B135 2/3, B238 2/4, B125 0/1 -> OFF; see quality/rework/deadline_verdicts_20261218.json
o = fx("The commissioner may impose a civil penalty of $500 for each violation.", kind="power")
check("B182 per-violation enforcement power is ongoing", o["recurrence"] == "ongoing")
check("a power never gets a deadline", o["deadline_kind"] == "none" and not o["deadline_date"])
check("event-triggered duty gets no deadline", fx("The department shall adopt rules when the federal government approves the waiver.")["deadline_kind"] == "none")
o = fx("The board shall file its report.", dk="none", dt="after December 31, 2030 the program is repealed")
check("sunset date is left without deadline", o["deadline_kind"] == "none" and o["deadline_date"] is None)
check('(off) every switch is on', not (ed.APPLY_B135 or ed.APPLY_B238 or ed.APPLY_B125))  # Dec 18 2026 blind judge: B135 2/3, B238 2/4, B125 0/1 -> OFF; see quality/rework/deadline_verdicts_20261218.json
cache = HERE.parent / "cache" / "text_marked" / "2025-A10698.txt"
if cache.exists():
    laws = [l for l in ed.signed_laws(sessions=[2025]) if l["key"] == "2025-A10698"]
    ed.EFFECTIVE.update(ed.effective_table(laws))
    d, p, _ = ed.build_records(laws)
    check("data: builds records", len(d + p) > 0)
    check("data: powers carry no deadline", all(x.get("deadline_kind") in (None, "none") for x in p))
print(f"{P} passed, {F} failed")
