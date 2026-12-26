"""B287 (a restore never erases another left-out record) and B288 (acts that wait for another state's matching law), Dec 25 2026."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402
import other_state_dates as S  # noqa: E402
import build_site_data as B  # noqa: E402

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


NJ = "upon the enactment into law by the state of New Jersey of legislation having an identical effect with this act, but if the state of New Jersey shall have already enacted such legislation, this act shall take effect immediately"
WHOLE = "§ 3. This act shall take effect " + NJ + "."
PROVEN = {"2099-S1": {"enacted": "2099-06-01", "citation": "P.L.2099, c.1"}, "2099-S2": {"enacted": "2097-06-01"}}


def run(clause, key="2099-S9", tab=None, date="2099-01-05", text=""):
    return S.apply(key, text, {"effective_date": date, "rule": "immediately", "raw_clause": clause, "section_dates": []}, "2099-01-05", tab or {})


e = run(WHOLE)
check("a whole act stays open", e["effective_date"] is None and e["rule"] == "on_other_state" and "New Jersey" in e["depends_on"])
check("a proven later law gives its date", run(WHOLE, "2099-S1", PROVEN)["effective_date"] == "2099-06-01")
check("an earlier law gives the signing date", run(WHOLE, "2099-S2", PROVEN)["effective_date"] == "2099-01-05")
check("the sixtieth-day act with the same proviso is open", run("§ 2. This act shall take effect on the sixtieth day after it shall have become a law; provided, however that this act shall take effect " + NJ)["effective_date"] is None)
check("another state works the same way", "Connecticut" in run(WHOLE.replace("New Jersey", "Connecticut"))["depends_on"])
e = run("§ 6. This act shall take effect on the first of April next; provided however, that section four of this act shall take effect " + NJ)
check("only the named section waits", e["effective_date"] == "2099-01-05" and [(x["applies_to"], x["effective_date"], x["rule"]) for x in e["section_dates"]] == [("section four of this act", None, "on_event")])
e = run("With respect to the Port Authority of New York and New Jersey, this act shall take effect " + NJ)
check("only the named body waits", e["effective_date"] == "2099-01-05" and S.for_body(e["body_condition"], {"agency": "PANYNJ"}) == (None, "open") and S.for_body(e["body_condition"], {"agency": "MTA"}) is None)
e = run("provided, however, that the port authority of New York and New Jersey shall not be subject to the provisions of this act until the date of enactment into law by the state of New Jersey of legislation")
check("'shall not be subject to' is the same condition", bool(e.get("body_condition")))
e = run("§ 5. This act shall take effect immediately.")
check("a plain act is untouched", e["effective_date"] == "2099-01-05" and e["rule"] == "immediately")
lettered = "Text.\n\n§ 10. (a) Sections one and two of this act shall take effect " + NJ + " provided further that sections three and five of this act shall take effect when sections one and two of this act take effect;\n\n(d) Any amendments to paragraph (c) of this section shall take effect only upon the enactment into law."
e = run("(d) Any amendments to paragraph (c) of this section shall take effect only upon the enactment into law.", text=lettered)
check("a lettered closing section is read whole", [x["applies_to"] for x in e["section_dates"]] == ["Sections one and two of this act", "sections three and five of this act"])
part = {"effective_date": "2099-01-05", "rule": "immediately", "raw_clause": "", "section_dates": [{"part": "CC", "effective_date": "2099-01-05", "rule": "immediately", "raw_clause": WHOLE}, {"part": "DD", "effective_date": "2099-01-05", "rule": "immediately", "raw_clause": "This act shall take effect immediately."}]}
S.apply("2099-S9", "", part, "2099-01-05", {})
check("one Part waits, its neighbour does not", [x["effective_date"] for x in part["section_dates"]] == [None, "2099-01-05"] and part["effective_date"] == "2099-01-05")

# B287
LAW = {"key": "2099-S1"}
rec = lambda n, q, **k: {"obligation_id": "2099-S1-%02d" % n, "matter_id": "2099-S1", "quote": q, "agency": "Test Board", "kind": "duty", **k}
saved = list(N.DROPPED)
N.DROPPED[:] = [rec(2, "One member appointed by the minority leader."), rec(3, "The board may hold hearings.")]
d, p = [rec(1, "The board shall meet.")], []
N.judged_restores(LAW, d, p, {"2099-S1": [rec(2, "The comptroller shall dedicate employees.")]})
check("the other sentence stays on the left-out list under a free number", sorted((x["obligation_id"], x["quote"][:3]) for x in N.DROPPED) == [("2099-S1-03", "The"), ("2099-S1-04", "One")])
check("the restored record keeps its number", d[-1]["obligation_id"] == "2099-S1-02")
N.judged_restores(LAW, d, p, {"2099-S1": [rec(3, "The board may hold hearings.")]})
check("a restored sentence leaves the left-out list", [x["obligation_id"] for x in N.DROPPED] == ["2099-S1-04"])
N.DROPPED[:] = saved

# pages: a record that waits never shows the law's own date
r = {"obligation_id": "x", "matter_id": "y", "effective_date": None, "effective_rule": "open_on_expiration_of_other_law"}
c = B.compact(r, "obligations", "2020-01-01")
check("a waiting record carries w and no date", c.get("w") == 1 and "ef" not in c)
check("a dated record carries its date", B.compact({**r, "effective_date": "2021-01-01"}, "obligations", "2020-01-01").get("ef") == "2021-01-01")

# B289: the form ruling (X-20) read on the whole sentence
F = lambda q, who, text=None: N.x20_sentence({"quote": q, "actor_raw": who}, text or q)
check("the owner named first", F("a property owner shall submit a written request to the assessor on a form prescribed by the commissioner", "the commissioner"))
frag = "on or before the taxable status date on a form as prescribed by the commissioner"
check("a fragment takes its sentence", F(frag, "the commissioner", "6. Application for such exemption shall be filed with the assessor " + frag + ". 7. No applicant shall"))
check("a fragment of a report stays", not F("in the form prescribed by the commissioner", "the commissioner", "The hospital shall submit a report in the form prescribed by the commissioner."))
check("a form the body must prescribe stays", not F("Application forms for use pursuant to this section shall be in a form prescribed by the state board of elections.", "the state board of elections"))
check("a notice stays", not F("Such notification shall be in writing on a form to be prescribed by the chief administrator of the courts.", "the chief administrator of the courts"))
check("an act of the body beside the form stays", not F("The owner's application shall be on a form prescribed by the commissioner, who shall make available such forms", "the commissioner"))

# whole database
al = N.eo.alnum
for f in sorted((N.DATA / "duties").glob("*.json")):
    y = f.stem
    eff = json.load(open(N.DATA / "effective_dates" / (y + ".json")))
    stored = json.load(open(f))["obligations"] + json.load(open(N.DATA / "powers" / (y + ".json")))["powers"]
    ids = {}
    for o in stored:
        ids[o["obligation_id"]] = o
        if (eff.get(o["matter_id"]) or {}).get("rule") == "on_other_state" and o["effective_date"]:
            check("%s has a date though its act waits" % o["obligation_id"], False)
    clash = [x["obligation_id"] for x in json.load(open(N.DATA / "dropped" / (y + ".json")))["dropped"]
             if x.get("obligation_id") in ids and ids[x["obligation_id"]].get("restored_by") == "two_blind_readers"]
    check("%s: no restored record shares its number with a left-out one %s" % (y, clash[:3]), not clash)
for k, v in S.table().items():
    check("%s: a proven law has a date, a citation and a link" % k, not v.get("enacted") or (len(v["enacted"]) == 10 and v.get("citation") and str(v.get("source", "")).startswith("https://")))
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
