"""Dec 25 2026 backlog reading: judged restores, contents of a notice of liability, the agency behind mental health bonds, and every pin that two readers agreed on."""
import json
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


LAW = {"key": "2099-S1"}


def rec(n, quote, agency="Cities", kind="duty"):
    return {"obligation_id": "2099-S1-%02d" % n, "matter_id": "2099-S1", "quote": quote, "agency": agency, "kind": kind, "kind_rule": kind}


SENT = "A notice of liability shall be sent by first class mail to each person alleged to be liable as an owner."
HOLDS = "The notice of liability shall contain information advising the person charged of the manner and the time in which such person may contest the liability."
d, p = [rec(1, SENT), rec(2, HOLDS), rec(3, "Such notice of liability shall also contain a warning.")], []
N.post_pass_backlog1225(LAW, d, p)
check("contents of the notice leave, the duty to send it stays", [o["obligation_id"] for o in d] == ["2099-S1-01"])
d = [rec(1, HOLDS)]
N.post_pass_backlog1225(LAW, d, p)
check("contents stay when the law has no record for sending the notice", len(d) == 1)
BOND = "the agency shall not issue mental health services facilities improvement bonds and mental health services facilities improvement notes in an aggregate principal amount exceeding ten billion dollars"
d = [rec(1, BOND, "State agencies"), rec(2, BOND, "DASNY"), rec(3, "the agency shall not issue housing bonds", "State agencies")]
N.post_pass_backlog1225(LAW, d, p)
check("mental health bonds take the named agency", d[0]["agency"] == N.MCFFA and d[1]["agency"] == "DASNY" and d[2]["agency"] == "State agencies")

ONE = dict(rec(2, "The board may hold hearings.", "Test Board", "power"))
d, p = [rec(1, SENT)], []
check("a judged record comes back", N.judged_restores(LAW, d, p, {"2099-S1": [ONE]}) == 1 and p[0]["restored_by"] == "two_blind_readers" and p[0]["obligation_id"] == "2099-S1-02")
check("it is not added twice", N.judged_restores(LAW, d, p, {"2099-S1": [ONE]}) == 0 and len(p) == 1)
TWIN = dict(ONE, citation="Another Law § 9", own_provision=True)
check("the same sentence in another provision comes back when marked", N.judged_restores(LAW, d, p, {"2099-S1": [TWIN]}) == 1 and len(p) == 2)
check("and is not added twice", N.judged_restores(LAW, d, p, {"2099-S1": [TWIN]}) == 0 and len(p) == 2)
check("without the mark it stays out", N.judged_restores(LAW, d, p, {"2099-S1": [dict(ONE, citation="Third Law § 3")]}) == 0)
N.settle_restores(LAW, d, p, "§ 1. The board may hold hearings. § 2. The board may hold hearings.")
check("printed twice, stored twice: both stay and the mark is gone", len(p) == 2 and not any("own_provision" in o for o in p))
d, p = [], [dict(ONE, restored_by=None, citation="Another Law § 9(a) of the act")]
N.judged_restores(LAW, d, p, {"2099-S1": [TWIN]})
N.settle_restores(LAW, d, p, "§ 1. The board may hold hearings.")
check("printed once and already stored under another citation: the restore goes", len(p) == 1 and p[0]["citation"].startswith("Another Law § 9(a)"))
N.EFFECTIVE["2099-S1"] = {"effective_date": "2099-01-01", "rule": "immediately", "section_dates": []}
p = [dict(ONE, restored_by="two_blind_readers", effective_date="2098-06-01", deadline_kind="on_effective_date", deadline_date="2098-06-01")]
N.settle_restores(LAW, [], p, "§ 1. The board may hold hearings.")
check("a restore takes the date the parser gives now", p[0]["effective_date"] == "2099-01-01" and p[0]["deadline_date"] == "2099-01-01")
del N.EFFECTIVE["2099-S1"]
d, p = [rec(1, SENT), rec(2, "The city shall report.")], []
N.judged_restores(LAW, d, p, {"2099-S1": [ONE]})
check("a taken number is replaced, never shared", len({o["obligation_id"] for o in d + p}) == 3)

stored = {}
for folder, name in (("duties", "obligations"), ("powers", "powers")):
    for f in (N.DATA / folder).glob("*.json"):
        for r in json.load(open(f))[name]:
            stored.setdefault(r["matter_id"], []).append(r)
norm = lambda s: N.eo.alnum(s or "")
lost = [r["obligation_id"] for law, L in json.load(open(N.DATA / "judged_restores.json"))["laws"].items() for r in L
        if not any(norm(r["quote"]) in (norm(o["quote"]), norm(o.get("quote_original"))) for o in stored.get(law, []))]
check("every judged restore is stored %s" % lost[:5], not lost)
gone = [r["obligation_id"] for law, L in json.load(open(N.DATA / "judged_restores.json"))["laws"].items() for r in L if r.get("own_provision")
        and not any(norm(r["quote"]) in (norm(o["quote"]), norm(o.get("quote_original"))) and o["citation"] == r["citation"] for o in stored.get(law, []))]
check("every restore of a repeated sentence is stored under its own provision %s" % gone[:5], not gone)
twin = {"2009-A157-334", "2025-S10571-06"}          # the stored record cites the same provision in other words
unmarked = [r["obligation_id"] for law, L in json.load(open(N.DATA / "judged_restores.json"))["laws"].items() for r in L if not r.get("own_provision") and r["obligation_id"] not in twin
            for same in [[o for o in stored.get(law, []) if norm(o["quote"]) == norm(r["quote"]) and o["agency"] == r["agency"]]] if same and norm(r["citation"]) not in {norm(o["citation"]) for o in same}]
check("a restore whose sentence that body holds only in another provision is marked own_provision %s" % unmarked[:5], not unmarked)
left = [o["obligation_id"] for L in stored.values() for o in L if N.NOTICE_CONTENTS.search(o["quote"]) and any(N.NOTICE_SENT.search(x["quote"]) and not N.NOTICE_CONTENTS.search(x["quote"]) for x in L)]
check("no stored record holds only the contents of a notice of liability %s" % left[:5], not left)
bond = [o["obligation_id"] for L in stored.values() for o in L if o["agency"] == "State agencies" and N.MENTAL_HEALTH_BONDS.search(o["quote"])]
check("no mental health bond cap sits under State agencies %s" % bond[:5], not bond)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
