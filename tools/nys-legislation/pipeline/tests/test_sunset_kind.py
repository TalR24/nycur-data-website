"""Plain script: an extended expiry date is a power (Dec 30 2026, from the blind audits of 100 never-read laws). Prints 'N passed, M failed'."""
import glob, json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
base = dict(obligation_id="x-01", kind="duty", extends_existing=True, actor_raw="the department", action_summary="Continue the program.", deadline_kind="none")
S = "This act shall take effect immediately and shall expire and be deemed repealed July 1, 2027."
check("an extended expiry date with no holder is a power", ed.sunset_is_power(dict(base, quote=S)))
check("so is one whose actor is a section", ed.sunset_is_power(dict(base, actor_raw="section five of this act", quote="section five of this act shall expire January 1, 2029")))
check("a new act's own clause is left alone", not ed.sunset_is_power(dict(base, extends_existing=False, quote=S)))
check("a moratorium stays a duty", not ed.sunset_is_power(dict(base, action_summary="Do not issue permits under the moratorium.", quote=S)))
check("a clause that keeps a section from expiring is left alone", not ed.sunset_is_power(dict(base, actor_raw="subdivision 5-a", quote="subdivision 5-a of section 2576 shall not expire therewith")))
d, p = [dict(base, quote=S)], []
ed.sunset_kind(d, p)
check("it moves to the powers", not d and p[0]["kind"] == "power")
SM = ed.sunset_summary
check("summary: the new date is written out", SM("This act shall take effect July 1, 1992, and shall be deemed repealed on June 30, 2014.") == "Continue the authority an earlier law granted until June 30, 2014.")
check("summary: a deleted end date", SM("This act shall take effect immediately [and shall expire December 31, 2026 when upon such date the provisions shall be deemed repealed].").endswith("with no end date."))
check("summary: the deleted date is never used", SM("This act shall expire December 31, [2019] 2024 when upon such date").endswith("until December 31, 2024."))
check("summary: a count of years", SM("the provisions of this act shall expire and be deemed repealed [12] 16 years after such effective date.").endswith("until 16 years after it took effect."))
check("summary: two dates give no date", "past the end date" in SM("section one shall expire March 31, 2027; provided that section two shall expire March 31, 2029"))
check("summary: years counted from the day it became law", SM("shall take effect on the one hundred eightieth day after it shall have become a law, and shall expire and be deemed repealed three years after it shall have become a law.").endswith("until three years after it became law."))
check("summary: an impossible date never stops the build", "past the end date" in SM("shall be deemed repealed February 30, 2027"))
R = [dict(base, action_summary="Continue the moratorium set by an earlier chapter, now running to the date in: x", quote="This act shall expire July 1, 2022")]
ed.sunset_summaries(R)
check("summary: the moratorium wording", R[0]["action_summary"] == "Continue the moratorium an earlier law set until July 1, 2022.")
D = HERE.parent.parent / "data"
duties = [r for f in glob.glob(str(D / "duties" / "20*.json")) for r in json.load(open(f))["obligations"]]
if duties:
    every = duties + [r for f in glob.glob(str(D / "powers" / "20*.json")) for r in json.load(open(f))["powers"]]
    check("stored: no summary copies the clause", not [r["obligation_id"] for r in every if "now running to the date in" in (r["action_summary"] or "")])
    check("stored: no duty is an expiry extension", not [r["obligation_id"] for r in duties if ed.sunset_is_power(r)])
# Dec 30 2026: the summary names the law that goes on, from the sentence before the clause
_L = "Section 1. Section 5 of chapter 396 of the laws of 2010 amending the alcoholic beverage control law relating to liquidator's permits and temporary retail permits, as amended by chapter 58 of the laws of 2020, is amended to read as follows: \u00a7 5. This act shall take effect immediately and shall expire and be deemed repealed October 12, [2021] {{2022}}. "
_M = "\u00a7 2. Section 9 of chapter 77 of the laws of 1998, amending the tax law relating to hotel taxes, as amended by chapter 3 of the laws of 2019, is amended to read as follows: \u00a7 9. This act shall take effect immediately and shall expire and be deemed repealed October 12, [2021] {{2022}}. "
_O = lambda **k: dict({"quote": "This act shall take effect immediately and shall expire and be deemed repealed October 12, 2022.", "citation": "x", "action_summary": "Continue the authority granted by an earlier chapter, now running to the date in: x"}, **k)
def _s(o, t):
    ed.sunset_summaries([o], t); return o["action_summary"]
check("the law is named", _s(_O(), _L) == "Continue until October 12, 2022 the 2010 law relating to liquidator's permits and temporary retail permits.")
check("the same clause under two laws stays general", _s(_O(), _L + _M) == "Continue the authority an earlier law granted until October 12, 2022.")
check("the citation settles which of two laws", _s(_O(citation="Section 9 of chapter 77 of the laws of 1998"), _L + _M) == "Continue until October 12, 2022 the 1998 law relating to hotel taxes.")
check("no law named stays general", _s(_O(), "\u00a7 5. This act shall take effect immediately and shall expire and be deemed repealed October 12, 2022.") == "Continue the authority an earlier law granted until October 12, 2022.")
ed.APPLY_SUNSET_SUBJECT = False; check("the switch matters", "earlier law" in _s(_O(), _L)); ed.APPLY_SUNSET_SUBJECT = True

print("%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
