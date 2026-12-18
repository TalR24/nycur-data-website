"""Plain script: Dec 25 2026 gates N1 to N5 (audit nights 20261218 A and B), one hit and one near-miss each. Prints 'N passed, M failed'."""
import os, sys
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import extract_duties as ed

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

for sw in ("APPLY_N1225_1", "APPLY_N1225_2", "APPLY_N1225_3", "APPLY_N1225_4", "APPLY_N1225_5"):
    off = sw in ("APPLY_N1225_2", "APPLY_N1225_5")   # OFF Dec 18 2026 after the blind judge (quality/rework/n1225_verdicts_20261218.json)
    check(sw + (" off" if off else " on"), getattr(ed, sw) is (not off))
check("APPLY_B235 stays off", ed.APPLY_B235 is False)

LAND = "§ 1. The commissioner of general services is hereby authorized to convey the land described in section two to the county.\n"
# N1
o = {"extends_existing": False}
check("N1 hit: land shall be used", ed.n1225_1(o, "The land described in section two of this act shall be used exclusively for the public purposes set forth by the county of Warren.", LAND))
check("N1 hit: conveyance shall contain", ed.n1225_1(o, "The conveyance of the land described in this act shall contain a covenant and restriction requiring that the land be used for the purposes set forth in subdivision (a).", LAND))
check("N1 hit: property shall not be transferred", ed.n1225_1(o, "This property shall not be transferred to or conveyed at any time to any owner other than the county of Warren.", LAND))
check("N1 near-miss: widened use stays (2017-S6070-01)", not ed.n1225_1({"extends_existing": True}, "The land described in this act shall be used exclusively for the purposes of operating a county correctional facility, as well as on-site mitigation.", LAND))
check("N1 near-miss: government actor subject stays", not ed.n1225_1(o, "The commissioner of general services shall convey the land described in this act to the county.", LAND))
check("N1 near-miss: actor with a modal later in the sentence stays", not ed.n1225_1(o, "The land shall be used for parks, and the commissioner shall inspect it each year.", LAND))
# N2
par = ["The office of general services is hereby authorized to convey the lands described in section two to Warren County."]
ed.B163_CTX["quotes"] = par
q3 = "The office of general services shall not transfer or convey the aforesaid land unless application is made to the office of general services by Warren County within 1 year after the effective date of this act."
q2 = "Warren County may submit to the commissioner of general services, for such commissioner's approval, an accurate survey and description of the lands to be conveyed, which may be used in the conveyance thereof."
check("N2 hit: shall not transfer unless application", ed.n1225_2({}, q3, LAND))
check("N2 hit: survey submitted as a condition", ed.n1225_2({}, q2, LAND))
ed.B163_CTX["quotes"] = [q3]
check("N2 near-miss: no conveyance power stored in the law", not ed.n1225_2({}, q3, LAND))
ed.B163_CTX["quotes"] = par
check("N2 near-miss: a plain duty not tied to a transfer", not ed.n1225_2({}, "The commissioner shall not issue a permit unless an application is made.", LAND))
# N3
T3 = ("§ 1. The commission shall develop a guidebook that shall:\n"
      "(b) contain a distinct section for parties, which shall include, at a minimum:\n"
      "(i) a detailed description of the ratemaking process, including the various ways in which parties may participate;\n"
      "(ii) the commission shall post notices of each hearing.\n")
ed.B163_CTX["quotes"] = ["The commission shall develop a guidebook that shall: (b) contain a distinct section for parties, which shall include, at a minimum:"]
qi = "(i) a detailed description of the ratemaking process, including the various ways in which parties may participate;"
check("N3 hit: item whose 'may' belongs to the parties", ed.n1225_3({}, qi, T3, ed.locate_span(qi, T3)))
qii = "(ii) the commission shall post notices of each hearing."
check("N3 near-miss: item with a government subject and its own modal stays", not ed.n1225_3({}, qii, T3, ed.locate_span(qii, T3)))
# N4
S4 = "The [department] {{office of children and family services}} shall also issue guidelines which shall set forth the circumstances under which:"
check("N4 hit: renamed office", ed.n1225_4({}, "The office of children and family services shall also issue guidelines", S4))
S4b = "Such notice may also provide that, in lieu of a check, [bidders may furnish as security] {{the deposit may also be in the form of}} cash by wire transfer."
check("N4 hit: reword that keeps the modal", ed.n1225_4({}, "Such notice may also provide that, in lieu of a check, the deposit may also be in the form of cash by wire transfer.", S4b))
S4c = "The [council] {{commissioner}} shall issue guidelines on the matter."
check("N4 near-miss: change of holder stays", not ed.n1225_4({}, "The commissioner shall issue guidelines on the matter.", S4c))
S4d = S4 + " The office shall also {{adopt standards for training}} each year."
check("N4 near-miss: an added unpaired new action stays", not ed.n1225_4({}, "The office shall also adopt standards for training", "The [department] {{office of children and family services}} shall promulgate regulations to establish {{standards for training,}} and criteria."))
# N5
check("N5 hit: new officers shall receive training", bool(ed.N5_SUBJ.search("All new officers shall receive such training and instruction, as part of the basic curriculum at the state police academy.")))
check("N5 near-miss: the academy as subject stays", not ed.N5_SUBJ.search("The state police academy shall provide such training and instruction to all new officers."))
check("N5 near-miss: an officer who shall receive pay is not training", not ed.N5_SUBJ.search("All new officers shall receive a salary of fifty thousand dollars."))

# whole-gate checks on cached law text (skipped when the cache is absent)
cache = HERE / "cache" / "text_marked"
if (cache / "2025-A9334.txt").exists() and (cache / "2025-S900.txt").exists():
    import copy
    t = (cache / "2025-A9334.txt").read_text()
    ed.B163_CTX["quotes"] = [q3, q2, "The office of general services is hereby authorized to convey the aforesaid land to Warren County."]
    g = ed.gate_record({"quote": "This property shall not be transferred to or conveyed at any time to any owner other than the county of Warren or the state of New York.", "quote_verified": True, "extends_existing": False}, t, "{{" in t)
    check("gate: 2025-A9334-07 dropped by N1", bool(g) and "N1" in g[1])
    t2 = (cache / "2025-S900.txt").read_text()
    g = ed.gate_record({"quote": "Such notice may also provide that, in lieu of a certified or cashier's check, the deposit may also be in the form of cash in such amount remitted by wire transfer to an account specified in the notice or an eligible surety bond or an eligible letter of credit", "quote_verified": True, "extends_existing": True}, t2, True)
    check("gate: 2025-S900-04 dropped by N4", bool(g) and "N4" in g[1])
else:
    print("skip: cache/text_marked not present, whole-gate checks not run")

print(f"{passed} passed, {failed} failed")
