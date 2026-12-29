"""Dec 29 2026: X-22, a privacy limit on a report or release is part of the duty it limits, never its own record."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_duties as N
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    if not cond:
        print("FAIL: " + name)


LAW = {"key": "2099-S9", "matter_id": "2099-S9"}
limit = {"obligation_id": "2099-S9-02", "quote": "Such report shall not include personal identifying information of any borrower."}
order = {"obligation_id": "2099-S9-03", "quote": "Such report shall not contain any individually identifiable information and shall be provided to the Office of Mental Health upon completion."}
duties, powers = [dict(limit), dict(order)], []
N.post_pass_x22(LAW, duties, powers)
check("the limit leaves, the order stays", [o["obligation_id"] for o in duties] == ["2099-S9-03"])
check("the drop is logged with its rule", N.DROPPED and N.DROPPED[-1]["rule"] == "privacy_limit_on_a_report")
src = (Path(N.__file__)).read_text()
check("it runs after the judged restores", src.index("        judged_restores(law, law_d, law_p)\n") < src.index("        post_pass_x22(law, law_d, law_p)"))
DATA = Path(N.__file__).resolve().parent.parent / "data"
stored = []
for k in ("duties", "powers"):
    for f in sorted((DATA / k).glob("20*.json")):
        d = json.loads(f.read_text())
        rows = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list) and v), [])
        stored += [o["obligation_id"] for o in rows if N.eo.privacy_limit_only(o.get("quote"))]
check("none stored: %s" % stored[:5], not stored)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
