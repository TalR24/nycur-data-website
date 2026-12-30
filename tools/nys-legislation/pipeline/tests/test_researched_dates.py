"""Start dates proven outside the law text, and four calendar forms (Dec 30 2026)."""
import json, sys
from datetime import date
from pathlib import Path
H = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(H), str(H.parent.parent / "legislation" / "implementation" / "pipeline")]
import effective_date as ed, extract_duties as x, researched_dates as rd  # noqa: E402

ok = bad = 0
def check(n, c, d=""):
    global ok, bad
    if c: ok += 1
    else: bad += 1; print("FAIL", n, d)

def one(cl, s): return ed._single("§ 2. This act shall take effect " + cl, date.fromisoformat(s))[:2]
for cl, s, want in [
    ("on the first day of the month next commencing after it shall have become a law and shall apply to sales made on or after that date.", "2009-07-11", "2009-08-01"),
    ("on the first day of the first month beginning 180 days or more after it shall have become a law; provided that rules may be made.", "2009-08-26", "2010-03-01"),
    ("on the first day of a sales tax quarterly period, as described in subdivision (b) of section 1136 of the tax law, next commencing at least 90 days after this act shall have become a law and shall apply.", "2011-08-03", "2011-12-01"),
    ("on the first day of a sales tax quarterly period, as described in subdivision (b) of section 1136 of the tax law, next commencing at least 90 days after this act shall have become a law and shall apply.", "2011-12-20", "2012-06-01"),
    ("on the first of January of the second calendar year commencing after this act shall have become a law and shall apply.", "2013-11-13", "2015-01-01"),
    ("on the second of January, next succeeding the date on which it shall have become a law.", "2013-08-02", "2014-01-02"),
    ("immediately.", "2013-08-02", "2013-08-02")]:
    got = one(cl, s); check(cl[:60], str(got[0]) == want, got)
check("a compound January date stays open", one("on the first of January, next succeeding the one hundred eightieth day after it shall have become a law.", "2013-08-02")[0] is None)
check("an event stays open", one("upon the adoption by the county of Albany of a local law imposing such tax.", "2009-07-11")[0] is None)

e = {"effective_date": None, "rule": "unparsed", "section_dates": [{"applies_to": "Part L of this act", "part": "L", "effective_date": None, "rule": "same_as_chapter_unresolved"}, {"applies_to": "section one of this act", "effective_date": "2020-01-01", "rule": "x"}]}
t = {"K|part:L": {"effective_date": "2018-01-01", "source": ["p"]}, "K|section one of this act": {"effective_date": "2021-01-01", "source": ["p"]}, "J": {"effective_date": "2001-01-01", "source": ["p"]}}
rd.apply("K", e, t)
check("a Part gets its proven date", e["section_dates"][0]["effective_date"] == "2018-01-01")
check("a date the parser gives stays", e["section_dates"][1]["effective_date"] == "2020-01-01")
check("another law's entry does nothing", e["effective_date"] is None)

T = json.load(open(H.parent / "data" / "researched_dates.json"))
check("every entry has proof", all(v["why"] and v["source"] and len(v["effective_date"]) == 10 for v in T["dates"].values()))
check("no date is past its recheck day", all(date.today().isoformat() < v.get("recheck_after", "9999") for v in T["dates"].values()), "the Legislature may have moved the date again: look it up")
signed = {}
for p in (H.parent / "data" / "signed").glob("*.json"):
    for l in json.load(open(p)): signed[l["key"]] = l
laws = [signed[k] for k in sorted({k.split("|")[0] for k in T["dates"]} | {"2009-A8955", "2011-A10158", "2011-S2933", "2025-S8413", "2025-S8837", "2015-S5813"})]
if all((x.TEXT_MARKED / (l["key"] + ".txt")).exists() for l in laws):
    tab = x.effective_table(laws)
    for k, v in T["dates"].items():
        law, _, what = k.partition("|"); en = tab[law]
        rows = [en] if not what else [y for y in en["section_dates"] if what == "part:%s" % y.get("part") or what.lower() == y["applies_to"].lower()]
        check(k[:70], rows and all(str(y["effective_date"]) == v["effective_date"] for y in rows), [(y.get("effective_date"), y.get("rule")) for y in rows])
    check("a last line without its section sign", str(tab["2009-A8955"]["effective_date"]) == signed["2009-A8955"]["signed_date"] and str(tab["2011-A10158"]["effective_date"]) == signed["2011-A10158"]["signed_date"], tab["2009-A8955"])
    check("unproven clauses stay open", tab["2011-S2933"]["effective_date"] is None and all(y["effective_date"] is None for y in tab["2025-S8413"]["section_dates"]))
print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
