"""Plain script: Dec 28 2026 rulings Tal approved on Dec 17 2026 (B31 B71 B118 B138 B157 B166 B196 B244 B249), one hit and one near-miss each.
Prints 'N passed, M failed'."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import os, sys
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "quality"))
import extract_duties as ed

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

# every switch is new and on
check("switches on", all(getattr(ed, "APPLY_" + k) is True for k in ("B31", "B71", "B118", "B138", "B157", "B166", "B196", "B244", "B249")))

# B31: a designation with no modal
check("B31 hit", ed.b31_designation("any other person or entity designated or approved, or in a category designated or approved pursuant to regulations of the commissioner"))
check("B31 near-miss (own modal)", not ed.b31_designation("The commissioner shall issue a permit to any person or entity designated or approved by the board."))
check("B31 gate rule", (ed.fixes_20261228({}, "The agency is hereby designated to administer the program.", "x") or ("",))[0] == "designation_no_modal")

# B71: a composition sentence that names no appointer
check("B71 hit", ed.b71_composition("The members of the workgroup shall include, at a minimum, three members who represent RHIOs"))
check("B71 near-miss (appointer named)", not ed.b71_composition("The members appointed by the governor shall include three physicians."))
check("B71 near-miss (ex officio officials)", not ed.b71_composition("Such members shall include the commissioner of health and the director of veterans' services."))

# B118: a moratorium extension is a duty
T118 = ("Section 1. Section 6 of chapter 395 of the laws of 1978, relating to moratoriums on the issuance of certificates of environmental safety, is amended to read as follows:\n\n"
        "§ 6. The provisions of this act shall remain in full force and effect in cities with a population of one million or more until April 1, [2025] {{2027}}.\n")
Q118 = "the provisions of this act shall remain in full force and effect in cities with a population of one million or more until April 1, 2027"
check("B118 hit", ed.b118_moratorium(Q118, ed.locate_span(Q118, T118), T118))
T118b = T118.replace("moratoriums on the issuance of certificates", "the siting of facilities")
# data check (Dec 18 2026): the first build passed its unit test and dry run, yet two later rules (B43, B225) and the title path put all ten records back to power
import json as _json, pathlib as _pl
_data = _pl.Path(ed.__file__).resolve().parent.parent / "data"
def _ids(kind, y):
    f = _data / kind / (y + ".json")
    d = _json.loads(f.read_text()) if f.exists() else []
    rows = d if isinstance(d, list) else next(v for v in d.values() if isinstance(v, list))
    return {r.get("obligation_id") or r.get("id") for r in rows}
for _i in ("2011-A108-01", "2019-A4959-01", "2021-S6173-01", "2021-S1453-20", "2025-A6317-01"):
    check("B118 stored as a duty: " + _i, _i in _ids("duties", _i[:4]) and _i not in _ids("powers", _i[:4]))
check("B118 near-miss (amended chapter is no moratorium)", not ed.b118_moratorium(Q118, ed.locate_span(Q118, T118b), T118b))

# B138: a generic employer prohibition with no government actor
GEN = {"actor_raw": "an employer", "agency": "Unspecified"}
TXT138 = "Section 1. The labor law is amended by adding a section to read as follows:\n\n{{An employer may not:\n\n(a) request a password.}}\n"
Q138 = "An employer may not request a password."
check("B138 hit", ed.b138_employer(GEN, Q138, None, TXT138))
check("B138 near-miss (named government employer)", not ed.b138_employer({"actor_raw": "the state of New York", "agency": "State agencies"}, "it shall be unlawful for any employer to request a password", None, TXT138))
check("B138 near-miss (public employer in the quote)", not ed.b138_employer(GEN, "A public employer may not request a password.", None, TXT138))

# B157: a public group self-insurer is not a private actor
check("B157 hit", ed.b157_public_group({"actor_raw": "a public group self-insurer"}, "A public group self-insurer may offer a deductible in accordance with paragraph (h)."))
check("B157 near-miss (no modal)", not ed.b157_public_group({"actor_raw": "the public group self-insurer"}, "(6) the public group self-insurer pays all of the deductible amount, applicable to a compensable claim"))
check("B157 near-miss (cap on its own power)", not ed.b157_public_group({"actor_raw": "the public group self-insurer"}, "the public group self-insurer may add no more than seven new deductible members in any one contribution year;"))
check("B157 near-miss (private pool)", not ed.b157_public_group({"actor_raw": "an insurance pool"}, "A private insurance pool of insurers may offer a deductible."))

# B166: a Cornell college named as the actor is not DAM
check("B166 hit", ed.b166_college({"agency": "DAM", "actor_raw": "the New York state college of agriculture and life sciences"}) == "New York State College of Agriculture and Life Sciences")
check("B166 near-miss (DAM is the actor)", ed.b166_college({"agency": "DAM", "actor_raw": "the department of agriculture and markets"}) is None)
check("B166 near-miss (already another agency)", ed.b166_college({"agency": "SUNY", "actor_raw": "the college of agriculture and life sciences"}) is None)

# B196: the unchanged old holder next to a braced co-holder
T196 = ("§ 1. If scanning equipment is utilized in one or more state correctional facilities {{or facilities for youth placed with or committed to the office of children and family services}}, "
        "the department of corrections and community supervision {{or the office of children and family services, as applicable,}} shall submit an annual report to the speaker of the assembly.\n")
Q196 = "shall submit an annual report to the speaker of the assembly"
SP196 = ed.locate_span(Q196, T196)
check("B196 hit (old holder)", ed.b196_old_holder({"actor_raw": "the department of corrections and community supervision"}, SP196, T196))
check("B196 near-miss (the new co-holder keeps its record)", not ed.b196_old_holder({"actor_raw": "the office of children and family services"}, SP196, T196))
T196b = T196.replace("{{or the office of children and family services, as applicable,}}", "{{or her}}")
check("B196 near-miss (a pronoun swap is X-12, not B196)", not ed.b196_old_holder({"actor_raw": "the department of corrections and community supervision"}, ed.locate_span(Q196, T196b), T196b))

# B244: a passive bargaining-unit clause
check("B244 hit", ed.b244_assign("Employees of authorized entities serving in newly created titles shall be assigned to the appropriate bargaining unit."))
check("B244 near-miss (a named body assigns)", not ed.b244_assign("The board shall assign employees in newly created titles; they shall be assigned to the appropriate bargaining unit by the board."))
check("B244 gate rule", (ed.fixes_20261228({}, "Employees of the trust shall be assigned to the appropriate bargaining unit.", "x") or ("",))[0] == "passive_no_actor")

# B249: shall provide and maintain is ongoing
SETUP = {"deadline_kind": "on_effective_date", "recurrence": "one-time", "deadline_date": None}
check("B249 hit", ed.b249_standing(SETUP, "The school shall provide and maintain an opioid antagonist in each building."))
check("B249 near-miss (a stated deadline date)", not ed.b249_standing({"deadline_kind": "fixed_date", "recurrence": "one-time", "deadline_date": "2027-01-01"}, "The school shall provide and maintain an opioid antagonist."))
check("B249 near-miss (no maintain)", not ed.b249_standing(SETUP, "The school shall provide an opioid antagonist in each building."))

print("%d passed, %d failed" % (passed, failed))
