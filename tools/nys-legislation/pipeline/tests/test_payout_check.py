"""A new clause that orders the comptroller to pay needs a record; a reprinted one does not (night 20261230)."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "quality"))
import payout_check as pc

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


C = "Such moneys shall be payable on the audit and warrant of the comptroller on vouchers certified by the director of the budget."
ACT = "§ 2. The sum of one million dollars ($1,000,000) is hereby appropriated to the department. " + C
check("an appropriation section (2015-S7160)", len(pc.missing(ACT, [])) == 1)
check("stored", not pc.missing(ACT, [C]))
check("two sections need two records (2015-S5965)", len(pc.missing(ACT + " " + ACT.replace("§ 2", "§ 3"), [C])) == 1)
R = "§ 4. Section 97-z of the state finance law is amended to read as follows: § 97-z. Fund. 1. The {{grants}} fund. 5. " + C
check("a reprinted clause", not pc.missing(R, []))
check("the same clause in new matter (2021-S945)", len(pc.missing(R.replace(C, "{{" + C + "}}"), [])) == 1)
check("a deleted clause", not pc.missing(R.replace(C, "[" + C + "]"), []))
print("%d passed, %d failed" % (ok, bad))
