"""Dec 24 2026: the monthly random audit. Prints 'N passed, 0 failed'."""
import json, sys, tempfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "quality"))
import random_audit as ra
passed = failed = 0
def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)
with tempfile.TemporaryDirectory() as t:
    f = Path(t) / "l.json"
    check("nothing due before January 2027", ra.due(date(2026, 12, 31), f) == [])
    check("both trackers due in January", ra.due(date(2027, 1, 1), f) == ["state", "council"])
    f.write_text(json.dumps([{"month": "2027-01", "tracker": "state"}]))
    check("a recorded audit is no longer due", ra.due(date(2027, 1, 20), f) == ["council"])
    check("the next month is due again", ra.due(date(2027, 2, 1), f) == ["state", "council"])
L = ["l%d" % i for i in range(200)]
d = ra.draw("2027-01", L, L[:100])
check("40 laws, none audited before, none twice", len(set(d["A"] + d["B"])) == 40 and not set(d["A"] + d["B"]) & set(L[:100]))
check("the draw repeats for its month and changes with it", d == ra.draw("2027-01", L, L[:100]) and d["A"] != ra.draw("2027-02", L, L[:100])["A"])
print("%d passed, %d failed" % (passed, failed)); sys.exit(1 if failed else 0)
