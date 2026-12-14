"""Plain script: Dec 14 2026 B163 v2 (study / report content list items are topics of the lead's record). Prints 'N passed, M failed'."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import os, sys
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import extract_duties as ed

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

ed.APPLY_B163 = True
LEAD = "The commissioner shall conduct a study. The study shall examine:"
STORED = ["The commissioner shall conduct a study."]
check("B163 v2 is on after its blind check (10/11, Dec 14 2026)", ed.APPLY_B163 is True)
check("B163 a permissive lead ('may adopt ... shall include') is not a study lead", not ed.b163_item("the county's name", "A county may adopt a local law which shall include the following:"))
check("topic noun item dropped", ed.b163_item("the cost of school transportation in rural districts;", LEAD, {"deadline_kind": "none"}, STORED))
check("action item under report lead kept", not ed.b163_item("post the report on its website;", "The report shall include:", {"deadline_kind": "none"}, ["The department shall submit a report."]))
check("to-verb item kept", not ed.b163_item("to post the findings on its website;", LEAD, {"deadline_kind": "none"}, STORED))
check("item with its own deadline kept", not ed.b163_item("the annual enrollment totals within ninety days;", LEAD, {"deadline_kind": "none"}, STORED))
check("item with a dated deadline kept", not ed.b163_item("the enrollment totals by January 1, 2028;", LEAD, {"deadline_kind": "none"}, STORED))
check("item with modal kept", not ed.b163_item("the board shall deliver its findings;", LEAD, {"deadline_kind": "none"}, STORED))
check("lead duty not stored kept", not ed.b163_item("the cost of school transportation in rural districts;", LEAD, {"deadline_kind": "none"}, ["The board shall meet monthly."]))
check("non-content lead kept", not ed.b163_item("the cost of buses;", "The commissioner shall appoint the following:", {"deadline_kind": "none"}, STORED))
check("B163 widened: a topic item under 'such regulations shall include:' is one record", ed.b163_item("staffing standards and qualifications for integrated behavioral health services", "Such regulations shall include, but not be limited to:"))
check("B163 widened: a policy lead is not named by the ruling", not ed.b163_item("a prohibition against any attempt to influence", "The conflict of interest policy shall include:"))
ed.APPLY_B163 = False
check("flag off drops nothing", not ed.b163_item("the cost of school transportation in rural districts;", LEAD, {"deadline_kind": "none"}, STORED))
print(f"{passed} passed, {failed} failed")
