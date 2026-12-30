"""Dec 30 2026: an item under a lead-in that only grants is a power, though the lead says "shall have"."""
import glob
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402

P = F = 0


def check(name, ok):
    global P, F
    if ok:
        P += 1
    else:
        F += 1; print("FAIL", name)


YES = ["The Commission shall have All powers necessary or convenient to carry out its purposes including, but not limited to, the power to:",
       "The powers of the commissioner of Health in administering the Program shall include but Not be limited to the following:",
       "the local housing agency shall be authorized to:", "the department is hereby authorized to:", "The authority may:"]
NO = ["The agency may not:", "No person may:", "The director is not authorized to:", "The office shall have the following functions, powers and duties:", "The powers and duties of the board shall include:", "The commissioner shall:",
      "a local or state agency with authority to regulate the business shall:", "the trust may contract. The trust shall:", "", None]
for t in YES:
    check("grants: " + t[:60], ed.power_lead(t))
for t in NO:
    check("does not grant: " + str(t)[:60], not ed.power_lead(t))
bad = []
for f in glob.glob(str(HERE.parent.parent / "data" / "duties" / "20*.json")):
    for r in json.load(open(f))["obligations"]:
        if r.get("kind_from_lead_in") == "duty" and r.get("kind_model") == "power" and ed.power_lead(r.get("lead_in")) and not r.get("recheck_fix"):
            bad.append(r["obligation_id"])
check("stored duties under a granting lead-in: %s" % bad[:5], not bad)
print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
