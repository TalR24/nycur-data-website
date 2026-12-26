"""Tal, Dec 26 2026 (X-14 widened): an ongoing duty with no stated date has no deadline; paid leave for State employees is a duty of the State."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


def run(q, rec="ongoing", text=None, kind="on_effective_date"):
    o = {"quote": q, "recurrence": rec, "deadline_kind": kind, "deadline_date": "2020-01-01", "deadline_text": text}
    N.standing_no_deadline([o])
    return o["deadline_kind"], o["deadline_date"]


check("a registry has no deadline", run("The department shall establish and maintain a registry") == ("none", None))
check("a one-time setup duty keeps the date", run("The department shall adopt rules", "one-time") == ("on_effective_date", "2020-01-01"))
check("a named effective date stays", run("Commencing on the effective date of this section, the district shall create and maintain a schedule") == ("on_effective_date", "2020-01-01"))
check("a fixed date stays", run("The department shall maintain a list by June 1", kind="fixed_date")[0] == "fixed_date")

D = [r for f in sorted((N.DATA / "duties").glob("*.json")) for r in json.load(open(f))["obligations"]]
left = [r["obligation_id"] for r in D if r["deadline_kind"] == "on_effective_date" and r["recurrence"] == "ongoing" and not N.STATED_START.search("%s %s" % (r["quote"], r["deadline_text"] or ""))]
check("no stored ongoing duty takes the effective date on its own %s" % left[:5], not left)
paid = {r["matter_id"] for r in D if r["quote"].startswith("shall be granted leave from work with pay")}
check("paid leave for State employees is stored as a duty", {"2025-A10351", "2021-A1414"} <= paid)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
