"""Plain script: Dec 11 2026 fixes (B225 sunset extensions are powers). Prints 'N passed, M failed'."""
import json, glob, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
check("B225 a pure sunset clause is sunset-only",
      ed.b225_sunset_only("This act shall take effect immediately and shall remain in full force and effect until and including June 30, 2014 after which date it shall expire and be deemed repealed."))
check("B225 a sunset clause carrying a report duty is not", not ed.b225_sunset_only("shall remain in full force and effect until September 1, 2027, and provided further that the commissioner shall report to the governor"))
check("B225 a plain duty is not", not ed.b225_sunset_only("The commissioner shall adopt rules within ninety days."))
recs = []
for f in sorted(glob.glob(str(HERE.parent.parent / "data" / "duties" / "20*.json"))):
    recs += next(v for v in json.load(open(f)).values() if isinstance(v, list))
if recs:
    left = [r["obligation_id"] for r in recs if r.get("extends_existing") and ed.b225_sunset_only(r.get("quote") or "")
            and "moratori" not in ((r.get("law_title") or "") + " " + (r.get("action_summary") or "")).lower()]          # B118 (ruling Dec 17 2026): a moratorium extension is a duty
    check("B225 no sunset-only extension is stored as a duty, moratoriums aside: %s" % left[:5], not left)
else:
    print("skipped: data absent")
print(f"{P} passed, {F} failed")
