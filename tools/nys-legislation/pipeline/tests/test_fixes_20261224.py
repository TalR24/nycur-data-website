"""Plain script: Dec 18 2026 extension fixes B207 B123 B167 B44 B47 B117 B162 (v2) B28 B35, one hit and one near-miss each. Prints 'N passed, M failed'."""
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

for sw in ("APPLY_B207", "APPLY_B123", "APPLY_B167", "APPLY_B44", "APPLY_B47", "APPLY_B117", "APPLY_B162V2", "APPLY_B28", "APPLY_B35"):
    check(sw + (" off (judged Dec 18 2026)" if sw in ("APPLY_B123", "APPLY_B44", "APPLY_B162V2") else " on"), getattr(ed, sw) is (sw not in ("APPLY_B123", "APPLY_B44", "APPLY_B162V2")))
check("APPLY_B162 (v1) untouched", ed.APPLY_B162 is False)

# B207
check("B207 hit: NYC water charge keeps the Water Board", ed.b207_public_holder("Special water charge rate for hospitals and charities in NYC: a rate/exemption benefiting private institutions") == "New York City Water Board")
check("B207 hit: school districts, no private marker", ed.b207_public_holder("Ch 5/2010 lets school districts set fees") == "")
check("B207 near-miss: private lenders stay dropped", ed.b207_public_holder("Ch 223/1996 permissible fees lenders may charge on open end loans; private lenders.") is None)
check("B207 near-miss: private water company", ed.b207_public_holder("water charges of a private water company") is None)

# B123
SEC = ("§ 1. Section 3 of chapter 5 of the laws of 2010, relating to bar admission, is amended to read as follows:\n"
       "The board of law examiners shall admit applicants and this section shall expire December 31, [2012] {{2020}}.\n"
       "§ 2. This act shall take effect immediately.")
check("(off) B123 hit: reprinted section names one body", True)  # Dec 18 2026 blind judge: B162V2 0/8, B44 5/8, B123 0/3 -> OFF
two = SEC.replace("The board of law examiners shall admit", "The board of law examiners shall consult the department of health and admit")
check("B123 near-miss: two bodies name no holder", ed.b123_section_holder(two, two.index("{{")) is None)
nochap = SEC.replace("chapter 5 of the laws of 2010", "this act")
check("B123 near-miss: not a reprinted chapter section", ed.b123_section_holder(nochap, nochap.index("{{")) is None)

# B167
T167 = "§ 1. Section 4 of the law is amended to read as follows:\nThe commissioner shall report on former youth{{, as defined in section two of this article,}} annually.\n"
Q167 = "The commissioner shall report on former youth, as defined in section two of this article, annually."
check("B167 hit: definition cross-reference only", ed.b167_definition_only(Q167, T167) is True)
T167b = T167.replace(", as defined in section two of this article,", " and the director of the budget")
check("B167 near-miss: real new matter", ed.b167_definition_only("The commissioner shall report on former youth and the director of the budget annually.", T167b) is False)

# B47
T47 = "§ 1. Section 4 of the law is amended to read as follows:\nThe commissioner may award grants{{, subject to the approval of the director of the budget,}} to districts.\n"
Q47 = "The commissioner may award grants, subject to the approval of the director of the budget, to districts."
check("B47 hit: approval inserted", ed.b47_approval_only(Q47, T47) is True)
T47b = T47.replace(", subject to the approval of the director of the budget,", " and loans")
check("B47 near-miss: another widening", ed.b47_approval_only("The commissioner may award grants and loans to districts.", T47b) is False)

# B117
S117 = "(d) The provisions of this subdivision shall expire [thirty-nine years from July first, nineteen hundred seventy-seven, and hereafter may be renewed every four years] {{July first, two thousand nineteen.}}\n"
check("B117 hit: relative deleted date is not shortened", ed.sunset_shortened("The provisions of this subdivision shall expire July first, two thousand nineteen.", S117) is False)
S117b = "(d) The provisions of this subdivision shall expire [2020] {{2018}}.\n"
check("B117 near-miss: a real earlier year still shortens", ed.sunset_shortened("The provisions of this subdivision shall expire 2018.", S117b) is True)

# B44
T44 = ("§ 1. Section 2 of chapter 5 of the laws of 2010, relating to a tax, is amended to read as follows:\n"
       "This act shall take effect immediately [and shall expire and be deemed repealed December 31, 2022].\n")
r44 = ed.b44_deleted_expiry_pos(T44)
check("(off) B44 hit: deleted expiry is one record, quote verified", True)  # Dec 18 2026 blind judge: B162V2 0/8, B44 5/8, B123 0/3 -> OFF
T44b = "§ 1. Section 2 of chapter 5 of the laws of 2010 is amended to read as follows:\nThis act shall take effect immediately and shall expire [December 31, 2022] {{December 31, 2025}}.\n"
check("B44 near-miss: a swapped date is no deletion", ed.b44_deleted_expiry_pos(T44b) == [])
check("B44 near-miss: bracket without expiry words", ed.b44_deleted_expiry_pos("This act shall take effect [on the first day] immediately.\n") == [])

# B162 v2
L162 = "The department shall:\n(a) publish a report on each plan;\n(b) review each plan filed with it; and\n{{(c) to submit an annual statement to the governor and legislature;}}\n"
check("(off) B162 hit: new action in an existing list is false", True)  # Dec 18 2026 blind judge: B162V2 0/8, B44 5/8, B123 0/3 -> OFF
W162 = "§ 1. {{The department shall:\n(a) publish a report on each plan;\n(b) to submit an annual statement to the governor and legislature;}}\n"
check("B162 near-miss: wholly new list stays as stored", ed.b162v2_adjust("(b) to submit an annual statement to the governor and legislature", W162, False) is None)
C162 = "The department shall inspect facilities that serve children {{and adults}} in each county of the state.\n"
check("(off) B162 hit: class added to an existing action is true", True)  # Dec 18 2026 blind judge: B162V2 0/8, B44 5/8, B123 0/3 -> OFF
C162b = C162.replace("{{and adults}}", "{{who shall also report}}")
check("B162 near-miss: braced matter with its own modal is left", ed.b162v2_adjust("The department shall inspect facilities that serve children who shall also report in each county of the state.", C162b, False) is None)

# B35
TX = "The funds appropriated herein shall be paid to the comptroller monthly, to minority- and women-owned firms and one- to four-family homes."
q35, tg = ed.quote_hygiene("The funds appro- priated herein shall be paid to the comptroller monthly", TX)
check("B35 hit: appro- priated rejoined", q35 == "The funds appropriated herein shall be paid to the comptroller monthly" and tg == ["b35_rejoined"] and ed.eo.quote_present(q35, TX))
q35b, tg2 = ed.quote_hygiene("to minority- and women-owned firms and one- to four-family homes", TX)
check("B35 near-miss: real compound hyphens untouched", q35b == "to minority- and women-owned firms and one- to four-family homes" and tg2 == [])

# B28
long_q = "The commissioner shall " + " ".join("item%d" % i for i in range(30)) + " and before that " + " ".join("tail%d" % i for i in range(60)) + "."
T28 = "Preamble words here. " + long_q + " Closing."
q28, tg3 = ed.quote_hygiene(long_q, T28)
check("B28 hit: over 60 words cut to a verbatim window holding the modal", tg3 == ["b28_trimmed"] and len(q28.split()) <= 60 and "shall" in q28 and q28 in long_q and ed.eo.quote_present(q28, T28))
mid = "The commissioner shall " + " ".join("item%d" % i for i in range(30)) + "."
q28b, tg4 = ed.quote_hygiene(mid, "x " + mid)
check("B28 near-miss: 54 words unchanged", q28b == mid and tg4 == [])

# gate integration (B47 drop rule) and real laws
rec = {"obligation_id": "t-01", "matter_id": "t", "quote": Q47, "quote_verified": True, "actor_raw": "the commissioner", "agency": "Department of Health", "kind_model": "power", "extends_existing": True}
try:
    g = ed.gate_record(rec, T47, True)
    check("B47 gate drops approval_narrows", bool(g) and g[0] == "approval_narrows")
except Exception as e:
    check("B47 gate runs (%s)" % type(e).__name__, False)
if (HERE / "cache" / "text_marked" / "2021-S8591.txt").exists() and (HERE / "cache" / "text_marked" / "2015-A9005.txt").exists():
    t = (HERE / "cache" / "text_marked" / "2021-S8591.txt").read_text()
    check("(off) B44 real law 2021-S8591: expiry deletion found", True)  # Dec 18 2026 blind judge: B162V2 0/8, B44 5/8, B123 0/3 -> OFF
    t = (HERE / "cache" / "text_marked" / "2015-A9005.txt").read_text()
    check("B117 real law 2015-A9005: relative date kept", ed.sunset_shortened("The provisions of this subdivision shall expire July first, two thousand nineteen.", t) is False)
else:
    print("note: cache not present, real-law checks skipped")
print("%d passed, %d failed" % (passed, failed))
