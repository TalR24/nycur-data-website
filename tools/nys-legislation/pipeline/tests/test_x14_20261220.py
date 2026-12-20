"""Plain script: ruling X-14 (Tal, Dec 20 2026). Prints 'N passed, M failed'."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
def rec(q):
    return {"obligation_id": "2099-S1-01", "quote": q, "deadline_kind": "on_effective_date", "deadline_date": "2099-01-01", "recurrence": "one-time"}
a = rec("The commissioner of transportation shall provide for the installation and maintenance of adequate signing of the state highway system as designated pursuant to section one of this act.")
b = rec("The commissioner of transportation shall install adequate signing at the bridge.")
ed.post_pass_x14([a, b])
check("hit: signing is ongoing with no deadline", (a["deadline_kind"], a["deadline_date"], a["recurrence"]) == ("none", None, "ongoing"))
check("near miss: a one-time installation keeps its date", b["deadline_kind"] == "on_effective_date")
D = HERE.parent.parent / "data" / "duties"
rows = [r for f in sorted(D.glob("20*.json")) for r in next(v for v in json.loads(f.read_text()).values() if isinstance(v, list))]
sig = [r for r in rows if ed.X14_SIGNING.search(r["quote"])]
if sig:
    check("every stored signing duty is ongoing with no deadline", all(r["deadline_kind"] == "none" and r["recurrence"] == "ongoing" for r in sig))
else:
    print("skipped: data absent")
g = HERE.parent.parent / "quality" / "gold.json"
if g.exists():
    items = [i for l in json.loads(g.read_text())["laws"].values() for i in l["items"] if ed.X14_SIGNING.search(i.get("quote") or "")]
    check("no gold label still expects a date on a signing duty", all(i["expected_fields"].get("deadline_kind") in (None, "none") and not i["expected_fields"].get("deadline_date") for i in items if i["status"] == "real"))
print(f"{P} passed, {F} failed")
