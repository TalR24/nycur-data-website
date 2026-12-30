"""A sentence stored more often than its law prints it is listed for a reader (night 20261230)."""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "quality"))
import copies_check as cc

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


S = "The commissioner shall approve or deny each transfer application."
ONCE = "Section 1. {{" + S + "}} § 2. This act shall take effect immediately."
TWICE = "Section 1. {{" + S + "}} § 2. {{" + S + "}} § 3. This act shall take effect immediately."


def rec(i, cite, agency="OPRHP", quote=S):
    return {"obligation_id": "2099-S1-%02d" % i, "matter_id": "2099-S1", "agency": agency, "quote": quote, "citation": cite}


two = [rec(1, "Tax Law § 210-B(26)"), rec(2, "Section 1 of the act")]
check("a copy cited another way is listed", len(cc.groups(two, lambda l: ONCE)) == 1)
check("printed twice, stored twice", not cc.groups(two, lambda l: TWICE))
check("printed twice, stored three times", len(cc.groups(two + [rec(3, "Tax Law § 606")], lambda l: TWICE)) == 1)
check("two bodies are two holders", not cc.groups([rec(1, "A § 1"), rec(2, "A § 2", "DTF")], lambda l: ONCE))
check("two named villages are two holders", not cc.groups([dict(rec(1, "A § 1"), agency_unit="Village of Freeport"), dict(rec(2, "A § 2"), agency_unit="Village of Hempstead")], lambda l: ONCE))
check("a copy that names no unit is listed", len(cc.groups([dict(rec(1, "A § 1"), agency_unit="Office of Film"), rec(2, "A § 2")], lambda l: ONCE)) == 1)
check("one citation is the merge's work", not cc.groups([rec(1, "A § 1"), rec(2, "A § 1")], lambda l: ONCE))
check("a settled group stays settled", not cc.groups(two, lambda l: ONCE, {cc.key("2099-S1", S, "OPRHP")}))
check("no text, no claim", not cc.groups(two, lambda l: None))
check("deleted words do not hide a printing", cc.printed(S, "The commissioner shall [review and] approve or deny each transfer application.") == 1)
print("%d passed, %d failed" % (ok, bad))
