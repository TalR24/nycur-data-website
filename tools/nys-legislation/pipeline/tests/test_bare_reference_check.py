"""Records that rest only on a deletion or a reference are listed for a reader (night 20261231)."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "quality"))
import bare_reference_check as br

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


def rec(q, kind="duty", ext=True, i=1):
    return {"obligation_id": "2099-S1-%02d" % i, "matter_id": "2099-S1", "agency": "DOH", "kind": kind, "extends_existing": ext, "quote": q, "citation": "A § 1"}


def rows(r, text, done=()):
    return [k for k, _ in br.open_records([r], lambda l: text, done)]


Q = "The commissioner shall establish such regulations as may be necessary"
check("a deletion alone", rows(rec(Q), "2. The commissioner[, in consultation with the board,] shall establish such regulations as may be necessary.") == ["deletion"])
check("a deletion with new words", not rows(rec(Q), "2. The commissioner[, in consultation with the board,] shall establish such {{regulations}} as may be necessary."))
check("inside new matter", not rows(rec(Q), "{{2. The commissioner[, with the board,] shall establish such regulations as may be necessary.}}"))
check("reprinted, no deletion", not rows(rec(Q), "2. The commissioner shall establish such regulations as may be necessary."))
check("a replaced amount is new", not rows(rec("shall issue bonds not to exceed $18,000,000 in all"), "shall issue bonds not to exceed [$15,000,000] $18,000,000 in all"))
check("one printing with new words is enough", not rows(rec(Q), "The commissioner[, x,] shall establish such regulations as may be necessary. The {{commissioner}} shall establish such regulations as may be necessary."))
check("a wholly new duty is not looked at", not rows(rec(Q, ext=False), "2. The commissioner[, with the board,] shall establish such regulations as may be necessary."))
R = "at showcase events located at farmers' markets, as authorized by the office"
check("a reference stored as a power", rows(rec(R, "power", False), "{{" + R + "}}") == ["reference"])
check("a sentence with its own verb", not rows(rec("The office may hold events approved by the board", "power", False), "x"))
check("a settled record stays settled", not rows(rec(R, "power", False), R, {br.key(rec(R, "power", False))}))
check("no text, no claim", not rows(rec(Q), None))
two = [dict(rec("The superintendent and the commissioner may inspect records of the operator", "power", i=1), agency="DOH", actor_raw="the commissioner"),
       dict(rec("The superintendent and the commissioner may inspect records of the operator", "power", i=2), agency="DFS", actor_raw="superintendent")]
T1 = "The {{superintendent and the}} commissioner may inspect records of the operator."
check("the holder that was there before is listed, the new one is not", [(k, r["agency"]) for k, r in br.open_records(two, lambda l: T1)] == [("co-holder", "DOH")])
check("both new, neither listed", not br.open_records(two, lambda l: "{{The superintendent and the commissioner may inspect records of the operator.}}"))
check("one holder is no co-holder", not br.open_records(two[:1], lambda l: T1))
frm = lambda q, who, s="", i=9: dict(rec(q, "duty", False, i), actor_raw=who, action_summary=s)
check("a private filer's paper is listed", rows(frm("The registration shall be in such form as the superintendent prescribes.", "the superintendent"), "x") == ["form"])
check("a body not in the sentence is listed when the summary is about the form", rows(frm("Such report shall be in a form prescribed by it.", "the board", "Prescribe the form of reports"), "x") == ["form"])
check("a body that acts first is not", not rows(frm("The superintendent shall publish the rule in the form required by law", "the superintendent"), "x"))
check("a filer that is the stored body is not", not rows(frm("The county shall report in such form as the comptroller prescribes", "the county", "Report to the comptroller"), "x"))
check("a plain duty is not", not rows(frm("The department shall inspect each mill", "the department"), "x"))
def form(q, who="the department"):
    return br.form_only({"quote": q, "actor_raw": who, "action_summary": "Receive the filing"})


for q in ("An owner shall file with the department a report, in a form and manner prescribed by the department",
          "An owner shall notify the department in a manner prescribed by the department",
          "An application submitted to the department in a form prescribed by the department shall include the name of the owner",
          "An owner shall file with the department a report in such form as the department prescribes",
          "such report shall be filed with the department in a form and manner acceptable to the department"):
    check("form, the body named earlier: " + q[:50], form(q))
for q in ("The department shall submit to the owner a notice in a form prescribed by the department",
          "Upon notice to the department, the department shall inspect the premises in a manner prescribed by the department"):
    check("the body acts: " + q[:50], not form(q))
fil = lambda q, k="power": br.filing_item({"quote": q, "kind": k})          # night 20270102: 2011-S7314-07 and six more
check("an information item of a private filing", fil("reserve funds; And (G) Such other information as the superintendent May require."))
check("the body asks for it itself: not listed", not fil("The superintendent may require such other information as the superintendent may require"))
check("a duty is not listed", not fil("such other information as the superintendent may require", "duty"))
print("%d passed, %d failed" % (ok, bad))
