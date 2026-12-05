"""Dec 4 2026 (B184): re-asks too long for one pass go to the window path instead of a whole-law chunk."""
import sys, json, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import next_packet_batch as nb  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

check("cap set", nb.REASK_MAX_BYTES == 60000)
with tempfile.TemporaryDirectory() as d:
    dp = Path(d) / "deferred_skipped.json"; dp.write_text(json.dumps({"laws": [{"key": "2019-S1", "reason": "x"}]}))
    added = nb.defer_too_long(["2019-S1", "2021-S2", "2021-S2"], dp)
    keys = [x["key"] for x in json.load(open(dp))["laws"]]
    check("adds only new keys once", added == ["2021-S2"] and keys == ["2019-S1", "2021-S2"])
import extract_duties as ed
def gate(q):
    return ed.gate_record({"quote": q, "quote_verified": True, "agency": "X", "agency_unit": None, "actor_raw": "x"}, q, False)
g = gate("has not been retired for more than thirty-five years; and (3) dies from a qualifying World Trade Center condition, as defined in section two")
check("B191 eligibility condition dropped", bool(g) and g[0] == "eligibility_condition")
g = gate("Have the power to establish pilot programs for the filing of petitions for temporary orders of protection by electronic means.")
check("B191 a power list item stays", not g or g[0] != "eligibility_condition")
check("B195 audit-and-warrant payout is not an entitlement", not ed.benefit_entitlement({"actor_raw": "x"}, "such approved amount shall be payable on or before June thirtieth of such school year upon the audit and warrant of the state comptroller"))
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
