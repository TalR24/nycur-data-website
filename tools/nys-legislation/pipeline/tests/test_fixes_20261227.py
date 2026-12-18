"""Plain script: Dec 18 2026 wrong-drop restores (B108, B247, B198). Prints 'N passed, M failed'.
Skips the data-backed checks when the text cache is absent."""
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
# B108: an establishing sentence is no deadline clause
check("B108 hit: 'established within the department' has no time expression", ed.b108_no_deadline("There shall be established within the department the state geological planning and management board."))
check("B108 near miss: a real deadline still merges", not ed.b108_no_deadline("The campaign shall begin no later than 90 days after the effective date."))
check("B108 near miss: not a deadline pattern at all", not ed.b108_no_deadline("The commissioner shall issue a report."))
# B247
check("B247 near miss: 'may but shall not be required to' stays dropped (audits disagree, Dec 18 2026)", not ed.b247_gov_subject("An authorized entity awarding a design-build contract to a contractor offering the best value may but shall not be required to use the following types of contracts:"))
check("B247 hit: a department with its own shall", ed.b247_gov_subject("The department shall review each lease before it is signed."))
check("B247 near miss: the contract is the subject", not ed.b247_gov_subject("Any contract entered into pursuant to this act shall include a clause requiring that professional services be stamped and sealed."))
check("B247 near miss: a lease is the subject", not ed.b247_gov_subject("Such lease shall include an indemnity provision whereby the lessee promises to indemnify the lessor."))
check("B247 near miss: a negated modal", not ed.b247_gov_subject("The department shall not be liable for any claim."))
d = {"obligation_id": "x-01", "matter_id": "x", "rule": "instrument_term", "reason": "a term of a land conveyance written with the land (N1, criterion 1)", "agency": "DEC", "kind_model": "duty",
     "quote": "The department shall review each lease before it is signed."}
check("B247 near miss: an N1 drop is never restored", ed.part1_restore(d, "The department shall review each lease before it is signed.", [], []) is None)
d["reason"] = "the actor is a document or instrument"
check("B247 hit: part1_restore keeps a government subject", ed.part1_restore(d, "The department shall review each lease before it is signed.", [], []) == "B247")
check("B247 near miss: a stored record of the same holder blocks it", ed.part1_restore(d, "The department shall review each lease before it is signed.", [("DEC", d["quote"])], []) is None)
check("B247 near miss: a not_real gold verdict blocks it", ed.part1_restore(d, "The department shall review each lease before it is signed.", [], [d["quote"]]) is None)
# B198
sw = "Section 1. Paragraph f of section 13-0339-a of the environmental conservation law is amended to read as follows:\n\nf. alewife (Alosa pseudoharengus) until December thirty-first, two thousand [twenty-five] {{twenty-eight}},\n\n§ 2. This act shall take effect immediately."
q = "f. alewife (Alosa pseudoharengus) until December thirty-first, two thousand twenty-eight,"
check("B198 hit: a sunset swap on a list item with a resolved holder", ed.b198_sunset_item(q, sw, "DEC"))
check("B198 near miss: no holder named", not ed.b198_sunset_item(q, sw, "Unspecified"))
nr = sw.replace("until December thirty-first, two thousand [twenty-five] {{twenty-eight}}", "until December thirty-first, two thousand twenty-eight")
check("B198 near miss: no new matter in the sentence", not ed.b198_sunset_item(q, nr, "DEC"))
rp = "Report [annually] {{every three years, commencing January first, two thousand eighteen,}} to the commissioner"
check("B198 near miss: a reporting-cycle swap is not a sunset", not ed.b198_sunset_item("Report every three years, commencing January first, two thousand eighteen, to the commissioner", rp, "DEC"))
# data-backed
c = HERE.parent / "cache" / "text_marked"
if (c / "2025-A8658.txt").exists() and (c / "2025-S8394.txt").exists():
    t = (c / "2025-A8658.txt").read_text()
    dd = {"obligation_id": "2025-A8658-01", "rule": "designation_no_actor", "agency": "DEC", "kind_model": "power", "quote": "f. alewife (Alosa pseudoharengus) until December thirty-first, two thousand twenty-eight,"}
    check("B198 data: 2025-A8658 alewife is restored", ed.part1_restore(dd, t, [], []) == "B198")
    t = (c / "2025-S8394.txt").read_text()
    a = {"obligation_id": "2025-S8394-33", "rule": "instrument_term", "reason": "the actor is a document or instrument", "agency": "Westchester County Department of Public Works", "kind_model": "power",
         "quote": "An authorized entity awarding a design-build contract to a contractor offering the best value may but shall not be required to use the following types of contracts:"}
    check("B247 data: 2025-S8394 4(b) stays dropped while the audits disagree", ed.part1_restore(a, t, [], []) is None)
    b = dict(a, quote="Any contract entered into pursuant to this act shall include a clause requiring that any professional services regulated by articles 145, 147 and 148 of the education law shall be performed and stamped and sealed")
    check("B247 data near miss: the section 5 contract clause stays dropped", ed.part1_restore(b, t, [], []) is None)
else:
    print("skip: text cache absent")
print("%d passed, %d failed" % (P, F))
