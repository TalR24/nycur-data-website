"""Plain script: a sentence that names several kinds of local government is stored for each (Dec 30 2026). Prints N passed, N failed."""
import json, sys
from pathlib import Path
T = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(T / "quality"))
import joint_holder_check as j
P = F = 0
def check(name, ok, got=""):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name, got)
R = lambda a, actor="Each county, city, town and village", q="shall certify the road costs", **k: {"obligation_id": a, "matter_id": "x", "agency": a, "actor_raw": actor, "quote": q, **k}
check("one group stored of four", [m for _, m in j.missing([R("Counties")])] == [["Cities", "Towns", "Villages"]])
check("all four stored", not j.missing([R(a) for a in ("Counties", "Cities", "Towns", "Villages")]))
check("a record for all municipalities covers them", not j.missing([R("Counties"), R("Municipalities (all)")]))
check("a named place is not a group", not j.missing([R("Counties", agency_unit="County of Nassau")]))
check("one group named is fine", not j.missing([R("Counties", "each county")]))
check("a settled record is not asked again", not j.missing([R("Counties")], {j.key(R("Counties"))}))
f = T / "data" / "joint_holder_ok.json"
left = j.missing(j.records(str(T / "data")), set(json.load(open(f))["keys"]) if f.exists() else ())
check("stored: few enough for one backlog item", len(left) <= 25, len(left))
print("%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
