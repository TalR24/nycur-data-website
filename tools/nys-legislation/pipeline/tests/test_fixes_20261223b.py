"""Dec 23 2026: ruling X-17 (contract terms), the 10-law long draw with a window budget, and appropriation bills left unread."""
import json, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE.parent / "quality")]
import extract_duties as ed
import next_packet_batch as nb

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)


T = ed.x17_contract_term
for q in ("Such lease shall include an indemnity provision whereby the lessee promises to indemnify the lessor",
          "The total payment pursuant to any one contract shall not exceed five hundred thousand dollars and the contract shall provide for completion of the program within a reasonable period",
          "No such contract or lease for the design and construction only of such addition shall provide for a fee simple conveyance",
          "The loan agreement shall not contain a fee or penalty for the prepayment of the loan."):
    check("contract term: " + q[:50], T(q))
for q in ("each contract for purchase or procurement made by any public authority shall contain a provision that the rock salt shall be mined in the United States",
          "Every contract entered into by the jsc board for a project shall contain a provision that the design shall be subject to review",
          "Every contract entered into by resolution of the RJSCB pursuant to this act shall contain a provision providing that payment shall be withheld",
          "Each party to this agreement shall provide samples of driver licenses",
          "the commissioner shall enter into a cooperative agreement with the state comptroller, which agreement shall provide for the utilization of information",
          "such contract shall also include a plan, developed with the bargaining units, to reduce actual class sizes",
          "The department shall provide a contract to each applicant."):
    check("stays a record: " + q[:50], not T(q))
ed.DROPPED.clear()
d = [{"obligation_id": "1999-S1-01", "quote": "Such lease shall include an indemnity provision."}, {"obligation_id": "1999-S1-02", "quote": "The department shall report."}]
ed.post_pass_x17({"key": "1999-S1"}, d)
check("dropped with its rule named", [o["obligation_id"] for o in d] == ["1999-S1-02"] and len(ed.DROPPED) == 1)
ed.DROPPED.clear()
left = [r["obligation_id"] for f in sorted((HERE.parent / "data" / "duties").glob("20??.json")) for r in json.load(open(f))["obligations"] if T(r["quote"])]
check("no stored duty is a contract term: %s" % left[:5], not left)

A = nb.is_appropriation_bill
check("appropriation bill", A("STATE OPERATIONS BUDGET", "Personal service ........ 1,250,000\n" * 200))
check("budget-policy bill is read", not A("Enacts into law major components", "Section 1 of the tax law is amended to read as follows: the fee shall be 1,000 dollars. " * 200))
check("bargaining agreement salary tables are read", not A("Relates to the collective bargaining agreement", "Grade 5 ..... 51,250\n" * 200))

real, tmp = nb.long_candidates, Path(tempfile.mkdtemp()) / "draws.json"
try:
    nb.long_candidates = lambda **k: [{"key": "L%02d" % i, "windows": w, "answered": 0} for i, w in enumerate([20] * 12)]
    check("ten laws a night", len(nb.draw_long(draws_path=tmp)) == 10)
    nb.long_candidates = lambda **k: [{"key": "L%02d" % i, "windows": w, "answered": 0} for i, w in enumerate([140, 140, 140])]
    check("the window budget holds", len(nb.draw_long(draws_path=tmp)) == 2)
    nb.long_candidates = lambda **k: [{"key": "L0", "windows": 400, "answered": 0}]
    check("one law over the budget is still taken", len(nb.draw_long(draws_path=tmp)) == 1)
finally:
    nb.long_candidates = real
ap = set(json.load(open(HERE.parent / "data" / "appropriation_bills.json"))["laws"])
dl = {x["key"] for x in json.load(open(HERE.parent / "data" / "deferred_long.json"))["laws"]}
check("appropriation bills are among the deferred laws (%d)" % len(ap), 40 <= len(ap) and ap <= dl)
check("the MRTA, SAFE Act and rent law are not among them", not ap & {"2021-S854", "2013-S2230", "2019-S6458"})
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
