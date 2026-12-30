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
D = HERE.parent.parent / "data"
duties = [r for f in glob.glob(str(D / "duties" / "20*.json")) for r in json.load(open(f))["obligations"]]
if duties:
    check("stored: no duty is an expiry extension", not [r["obligation_id"] for r in duties if ed.sunset_is_power(r)])
print("%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
