"""Dec 30 2026: 326 hand-checked corrections were written with the holder as a name instead of [body, unit]; none matched a record and nothing said so.
Every correction from BL1230_575 on must have the right shape, reach its record, and leave the values it sets."""
import glob
import json
import os
import re
import sys

T = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
P = F = 0


def check(name, bad):
    global P, F
    P += not bad; F += bool(bad)
    if bad:
        print("FAIL %s: %d %s" % (name, len(bad), bad[:6]))


norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())[:180]
fixes = json.load(open(os.path.join(T, "data", "recheck_record_fixes.json")))["records"]
check("a holder is [body, unit]", [k for k, v in fixes.items() if v.get("holder") is not None and not (isinstance(v["holder"], list) and len(v["holder"]) == 2)])
stored, by_fix = [], {}
for f in glob.glob(os.path.join(T, "data", "duties", "20*.json")) + glob.glob(os.path.join(T, "data", "powers", "20*.json")):
    d = json.load(open(f))
    for r in d.get("obligations") or d.get("powers"):
        stored.append(r)
        if r.get("recheck_fix"):
            by_fix[r["recheck_fix"]] = r
new = {k: v for k, v in fixes.items() if "|BL1230_" in k and int(k.rsplit("_", 1)[1]) >= 575}
check("the corrections were read", [] if len(new) > 300 else ["only %d" % len(new)])
where = {}
for r in stored:
    for q in {norm(r["quote"]), norm(r.get("quote_original"))} - {""}:
        where.setdefault((r["matter_id"], q, r["citation"], r["agency"], r.get("agency_unit")), []).append(r["obligation_id"])
check("no removed record is stored", [k for k, v in new.items() if v.get("drop") and where.get((v["law"], norm(v["quote"]), v.get("citation"), *(v.get("holder") or [None, None])))])
check("every correction reached its record", [k for k, v in new.items() if not v.get("drop") and k not in by_fix])
wrong = []
for k, v in new.items():
    r = by_fix.get(k)
    for x, want in (v.get("fixes") or {}).items() if r else ():
        if (want.get("agency") if x == "agency" and isinstance(want, dict) else want) != r.get(x):
            wrong.append((k, x, r.get(x)))
check("every corrected value is stored", wrong)
print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
