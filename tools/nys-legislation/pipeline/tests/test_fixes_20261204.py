"""Dec 4 2026: B161 (custody-fund sentence is no record), B162 (list extends_existing). Prints 'N passed, M failed'."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import sys
from pathlib import Path
HERE = Path(_os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import extract_duties as ed  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

def flag(name, val):
    old = getattr(ed, name); setattr(ed, name, val); return old

# B161
fund = "There is hereby established in the joint custody of the state comptroller and the commissioner of taxation and finance a special fund to be known as the \"anti-stigma fund\"."
pay = "Moneys of the fund shall be paid out on the audit and warrant of the comptroller on vouchers certified by the commissioner."
dep = "The commissioner of taxation and finance shall deposit into the fund all moneys received under this section."
old = flag("APPLY_B161", False)
check("B161 off: custody sentence not dropped", not ed.b161_fund_establishment(fund))
flag("APPLY_B161", True)
o = {"quote_verified": True, "quote": fund}
g = ed.gate_record(o, fund, False)
check("B161 custody-fund sentence dropped", g is not None and g[0] == "fund_establishment")
check("B161 payout sentence kept", not ed.b161_fund_establishment(pay))
g2 = ed.gate_record({"quote_verified": True, "quote": dep, "actor_raw": "commissioner of taxation and finance"}, dep, False)
check("B161 shall-deposit duty kept", not ed.b161_fund_establishment(dep) and not (g2 and g2[0] == "fund_establishment"))
flag("APPLY_B161", old)

# B162
lead = "The commissioner shall:\n(a) review each application;\n(e) maintain a registry;\n"
t_new = lead + "{{(f) publish a report on each denial.}}\n"
t_cls = "The commissioner shall inspect facilities operated by counties, cities {{, villages}} and towns within the state each year.\n"
t_amt = "Grants under this section shall not exceed [$5,000] {{$10,000}} per applicant in any fiscal year, as determined by the commissioner.\n"
t_sec = "Section 4. The commissioner shall establish a registry of providers.\n\n{{Section 5. The department shall publish a yearly report on all grants awarded.}}\n"
old = flag("APPLY_B162", False)
check("B162 off: no adjustment", ed.b162_adjust("(f) publish a report on each denial.", t_new, True) is None)
flag("APPLY_B162", True)
check("B162 new-action item false", ed.b162_adjust("(f) publish a report on each denial.", t_new, True) is False)
check("B162 added class true", ed.b162_adjust(", villages", t_cls, False) is True)
check("B162 added amount true", ed.b162_adjust("Grants under this section shall not exceed $10,000 per applicant in any fiscal year, as determined by the commissioner.", t_amt, False) is True)
check("B162 wholly new section untouched", ed.b162_adjust("Section 5. The department shall publish a yearly report on all grants awarded.", t_sec, False) is None)
flag("APPLY_B162", old)
print("%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
