"""Plain script: Dec 8 2026 fixes (B209). Prints 'N passed, M failed'."""
import json, glob, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
data = HERE.parent.parent / "data"
recs = []
for f in sorted(glob.glob(str(data / "duties" / "20*.json"))) + sorted(glob.glob(str(data / "powers" / "20*.json"))):
    d = json.load(open(f)); recs += next(v for v in d.values() if isinstance(v, list))
if recs:
    import re
    bad = [r["obligation_id"] for r in recs if r.get("deadline_kind") == "fixed_date" and re.match(r"(?i)\s*(?:on\s+or\s+)?after\b", r.get("deadline_text") or "")]
    check("B209 no 'on or after' start stored as a fixed_date deadline", not bad)
    s811 = [r for r in recs if r["obligation_id"] == "2025-S811-05"]
    check("B209 2025-S811-05 has no deadline", not s811 or s811[0].get("deadline_kind") == "none")
else:
    print("skipped: data absent")
print(f"{P} passed, {F} failed")
