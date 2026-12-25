"""Dec 25 2026 (B74): a list item takes the label of the lead its list opens with."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_duties as N
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    if not cond:
        print("FAIL: " + name)


T = """{{The office of the sheriff shall have the authority to: 1. order any person who is selling to cease the sale at once; 2. seize and destroy the product that is found on the premises.}}

§ 2. {{The working group shall: a. advise the council on issues of workforce development; b. identify the industries that use the most energy in the state.}}

§ 3. {{The board shall have the following powers and duties: 1. to study the incidents of the past ten years; 2. to keep the books of the fund in order.}}

§ 4. {{An employer may not: 1. discharge an employee for the filing of a complaint under this act.}}
"""


def lab(q, kind, model=None):
    return N.list_lead_label({"quote": q, "kind_model": model}, kind, T)


check("the first item under a grant is a power", lab("order any person who is selling to cease the sale at once;", "duty") == "power")
check("a later item follows when the model agrees", lab("seize and destroy the product that is found on the premises.", "duty", "power") == "power")
check("a later item stays when the model does not", lab("seize and destroy the product that is found on the premises.", "duty", "duty") is None)
check("an item under a plain shall is a duty", lab("advise the council on issues of workforce development;", "power") == "duty" and lab("identify the industries that use the most energy in the state.", "power", "duty") == "duty")
check("powers and duties decides nothing", lab("to study the incidents of the past ten years;", "duty") is None)
check("may not is no grant", lab("discharge an employee for the filing of a complaint under this act.", "duty") is None)
check("a right label is left alone", lab("advise the council on issues of workforce development;", "duty") is None)
o = {"quote": "order any person who is selling to cease the sale at once;", "obligation_id": "X-01", "kind_model": "power", "deadline_kind": "fixed_date", "deadline_date": "2024-01-01"}
d, p = [o], []
N.post_pass_list_lead(d, p, T)
check("a record that moves to the powers carries no deadline", not d and p == [o] and o["kind"] == "power" and o["deadline_kind"] == "none" and o["deadline_date"] is None)
print("%d passed, %d failed" % (ok, bad))
