"""X-23, X-24 and X-25 (Tal, Dec 31 2026): a private party's paper on a body's form, a denied pension refund, a widened right to buy pension credit."""
import json
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import extract_duties as N

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


def left(q):
    d = [{"quote": q, "actor_raw": "the comptroller", "agency": "State Comptroller"}]
    N.post_pass_x24({"key": "2099-S1"}, d, [])
    return bool(d)


for q in ("Upon the granting of such retroactive membership, Jane Q. Doe shall not be granted a refund of any employee contribution made by her",
          "Jane Doe shall not be granted a refund of any employee contribution made by her to the system."):
    check("dropped: " + q[:40], not left(q))
for q in ("Upon the granting of such status, John Doe shall be granted a refund of any employee contributions made by him",
          "The comptroller shall not grant a refund of any employee contribution",
          "A taxpayer shall not be granted a refund of any tax",
          "The comptroller shall refund contributions. Jane Doe shall not be granted a refund of any employee contribution",
          "The comptroller shall notify each member who shall not be granted a refund of any contributions of the reasons",
          "Jane Doe shall not be granted a refund of any employee contribution made by her, and the retirement system shall credit such contributions to her account"):
    check("kept: " + q[:40], left(q))

data = os.path.join(os.path.dirname(os.path.dirname(HERE)), "data")
fixes = json.load(open(os.path.join(data, "recheck_record_fixes.json")))["records"]
gone = {(f["law"], " ".join(f["quote"].split()), f["actor_raw"]) for k, f in fixes.items() if "|X23_" in k}
check("the settled records are on file", len(gone) >= 94)
stored = set()
for sub, key in (("duties", "obligations"), ("powers", "powers")):
    for y in range(2009, 2026, 2):
        for r in json.load(open(os.path.join(data, sub, "%d.json" % y)))[key]:
            stored.add((r["matter_id"], " ".join((r.get("quote_original") or r["quote"]).split()), r["actor_raw"]))
check("none of them is stored", not gone & stored)
print("%d passed, %d failed" % (ok, bad))
sys.exit(bool(bad))
