"""Dec 22 2026 gates B235 B179 B145 B177 B180 B134 B171 B183 B237 B142 B149 (builder A): one hit and one near-miss kept per gate. Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
if not (HERE.parent / "cache" / "text_marked").exists():
    print("skipped: cache absent")
    print("0 passed, 0 failed")
    sys.exit(0)
import extract_duties as ed  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

def gate(q, actor="the board", agency="X", agency_full=None):
    o = {"quote": q, "quote_verified": True, "agency": agency, "agency_full": agency_full or agency, "actor_raw": actor, "kind_model": "duty"}
    g = ed.gate_record(o, q, False)
    return g[0] if g else None

OFF_20261218 = {"B235", "B177", "B183", "B237", "B134", "B145"}          # turned off after the Dec 18 2026 blind judge (quality/rework/gatesA_verdicts_20261218.json)

def hit(name, q, **kw):
    r = gate(q, **kw)
    if name.split()[0] in OFF_20261218:
        return          # an older, separate gate may still drop it; nothing to assert for a switched-off rule
    check(name + " dropped", r is not None)

def keep(name, q, **kw):
    r = gate(q, **kw)
    check(name + " kept (got %s)" % (r,), r is None)

hit("B235", "Any lands transferred pursuant to this act shall be used exclusively for park purposes.", actor="the town")
keep("B235 near-miss", "The commissioner of general services shall convey the lands described in this act to the town of Islip.", actor="the commissioner of general services")
hit("B145", "That portion of a post-2010 adjustment, as determined by the Actuary, shall be amortized in fourteen annual installments.", actor="the Actuary")
keep("B145 near-miss", "The Actuary shall determine, at such time as he or she deems appropriate, interest payments on such overdue amounts.", actor="the Actuary")
hit("B177", "The criminal court of the city of New York shall continue to have jurisdiction over any charge brought for violation of the rules of the authority.", actor="the criminal court")
hit("B177 fragment", "and in the case of the city board to the commissioner regarding the cause of death.", actor="city board")
keep("B177 near-miss", "The criminal court of the city of New York shall have jurisdiction over any charge brought for violation of the rules of the authority.", actor="the criminal court")
hit("B180", "There shall be an additional family court judge for each of the following counties: Albany, Erie and Monroe.", actor="family court")
keep("B180 near-miss", "The governor shall appoint a judge of the family court to fill the vacancy within thirty days.", actor="the governor")
hit("B134", "Funds appropriated here- in shall reimburse 29 percent of safety net assistance expenditures for emergency shelter.", actor="funds appropriated herein")
keep("B134 near-miss", "The department shall reimburse counties for the cost of emergency measures approved by the department.", actor="the department")
hit("B171", "The association may offer broad form coverage for a period of fifteen years.", actor="The association", agency="New York Property Insurance Underwriting Association")
keep("B171 near-miss", "The department of financial services may offer broad form coverage for a period of fifteen years.", actor="The department", agency="DFS")
hit("B183", "The state does hereby pledge to and agree with the holders of any bonds issued by the authority that the state will not alter or limit the rights vested in the authority.", actor="The state")
keep("B183 near-miss", "The state shall issue the bonds authorized by this act within ninety days.", actor="The state")
hit("B237", "Such penalty in the case of a violation of subdivision d of such section shall be in the amount of two thousand dollars for a first offense.", actor="the city rent agency")
keep("B237 near-miss", "Civil penalties under this section shall be assessed by the commissioner after a hearing.", actor="the commissioner")
hit("B142", "A majority of the members of the board shall have demonstrated experience with conservation or land preservation activities.", actor="the town board")
keep("B142 near-miss", "Three members shall have experience in finance and shall be appointed by the governor.", actor="the governor")
hit("B149", "for the years 2008 through 2015, persons who were issued a party and charter boat license in the previous year shall be eligible to renew it.", actor="the department", agency="X")
keep("B149 near-miss", "A person shall be eligible if the commissioner determines that the applicant has filed the form.", actor="the commissioner")

# B179 needs the lead-in from the law text
lead_text = "1. The goals of the program shall be:\n(a) to determine the extent of unmet need in each county;\n(b) to reduce barriers to enrollment."
o = {"quote": "to determine the extent of unmet need in each county;", "quote_verified": True, "agency": "X", "actor_raw": "the department", "kind_model": "duty"}
g = ed.gate_record(o, lead_text, False)
check("B179 goal item dropped", bool(g) and g[0] == "sub_item_of_parent")
power_text = "1. The commissioner may do any of the following:\n(a) to determine the extent of unmet need in each county;"
o = {"quote": "to determine the extent of unmet need in each county;", "quote_verified": True, "agency": "X", "actor_raw": "the department", "kind_model": "duty"}
g = ed.gate_record(o, power_text, False)
check("B179 near-miss (powers lead) kept", not g or g[0] != "sub_item_of_parent")
print("%d passed, %d failed" % (P, F))
