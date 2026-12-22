"""Plain script: apply_recheck_fixes (Dec 21 2026). Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
Q = "The commissioner shall determine the form of such notice and publish it."
def rec(i, actor, kind="duty"):
    return {"obligation_id": "2099-S1-%02d" % i, "quote": Q, "actor_raw": actor, "kind": kind, "kind_rule": kind, "deadline_kind": "none", "deadline_date": None, "agency": "Unspecified"}
def load(fixes):
    ed.RECHECK_BY_LAW.clear(); ed.RECHECK_UNMATCHED.clear(); ed.RECHECK_LOADED[0] = True
    for fid, v in fixes.items():
        ed.RECHECK_BY_LAW.setdefault(v["law"], []).append((fid, v))
law = {"key": "2099-S1"}
load({"2099-S1|01": {"law": "2099-S1", "quote": Q, "actor_raw": "The commissioner", "fixes": {"deadline_kind": "on_effective_date", "deadline_date": "2099-07-01"}, "drop": False}})
a, b = rec(1, "The commissioner"), rec(2, "The board")
d, p = [a, b], []
ed.apply_recheck_fixes(law, "", (d, p))
check("match by quote and actor", a["deadline_kind"] == "on_effective_date" and a["deadline_date"] == "2099-07-01")
check("sibling with another actor untouched", b["deadline_kind"] == "none" and "recheck_fix" not in b)
load({"2099-S1|03": {"law": "2099-S1", "quote": Q, "actor_raw": "The board", "fixes": {}, "drop": True, "why": "x"}})
a, b = rec(1, "The commissioner"), rec(2, "The board")
d, p = [a, b], []
ed.apply_recheck_fixes(law, "", (d, p))
check("drop removes only the matching record", d == [a] and any(x["rule"] == "recheck_not_real" for x in ed.DROPPED[-1:]))
load({"2099-S1|01": {"law": "2099-S1", "quote": Q, "actor_raw": "The commissioner", "fixes": {"kind": "power"}, "drop": False}})
a = rec(1, "The commissioner"); d, p = [a], []
ed.apply_recheck_fixes(law, "", (d, p))
check("kind fix moves the record to powers", d == [] and p == [a] and a["kind"] == "power")
load({"2098-S9|01": {"law": "2098-S9", "quote": Q, "actor_raw": "The commissioner", "fixes": {"deadline_kind": "fixed_date"}, "drop": False}})
a = rec(1, "The commissioner"); d, p = [a], []
ed.apply_recheck_fixes(law, "", (d, p))
check("unknown law is a no-op", d == [a] and a["deadline_kind"] == "none")
print(f"{P} passed, {F} failed")
