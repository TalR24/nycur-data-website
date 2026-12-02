"""Dec 1 2026 rulings 6 and 7: pay a person 'shall receive' is an entitlement; employee ethics rules are not records."""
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

check("ruling 6: modal-start pay is an entitlement", ed.b104_employee_pay("shall be entitled to a lump sum payment for the difference between the salary to which such incumbent is entitled"))
check("ruling 6: a county receiving proposals is still a duty", not ed.b104_employee_pay("shall receive any proposals for modifications of such proposal"))
def gate(q):
    return ed.gate_record({"quote": q, "quote_verified": True, "agency": "X", "agency_unit": None, "actor_raw": "x"}, q, False)
g = gate("No authority employee shall disclose confidential information acquired by the employee in the course of official duties.")
check("ruling 7: confidential-information rule dropped", bool(g) and g[0] == "ethics_rule_individual")
g = gate("No board of elections employee shall maintain a direct financial interest in or be employed by a vendor.")
check("ruling 7: financial-interest rule dropped", bool(g) and g[0] == "ethics_rule_individual")
g = gate("No state employee shall disclose to an immigration authority an individual's personally identifiable information.")
check("ruling 7: an official-capacity limit stays", not g or g[0] != "ethics_rule_individual")
g = gate("No school district or employee shall take a retaliatory action against any such person.")
check("ruling 7: a body named with employees stays", not g or g[0] != "ethics_rule_individual")
g = gate("An authority employee shall abstain from making personal investments in enterprises which such employee has reason to believe may be directly involved in decisions.")
check("ruling 7: code-of-ethics standard dropped", bool(g) and g[0] == "ethics_rule_individual")
g = gate("The authority shall make available their code of ethics on their website, which is applicable to all authority employees.")
check("ruling 7: the authority's own posting duty stays", not g or g[0] != "ethics_rule_individual")
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
