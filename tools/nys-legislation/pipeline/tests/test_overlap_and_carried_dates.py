"""Night 20270102. B326: a provision the chapter dates apart keeps its date when this act rewrites the whole section around it. B327: overlap_check.py lists one provision stored twice."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.dirname(HERE), os.path.join(T, "quality")]
import effective_date as ed
import overlap_check as oc

ok = bad = 0


def check(name, cond, got=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name, got)


CH = ("Section 1. The executive law is amended by adding a new section 838-a to read as follows:\n\n{{§ 838-a. Kits. 1. (a) Each agency shall submit kits. (c) Each agency shall count kits.}}\n\n"
      "§ 2. This act shall take effect one year after it shall have become a law.\n")
ACT = ("Section 1. Section 838-a of the executive law, as added by a chapter of the laws of 2016, is amended to read as follows:\n\n§ 838-a. Kits. 1. (a) Each {{police}} agency shall submit kits.\n\n"
       "§ 2. This act shall take effect on the same date as a chapter of the laws of 2016.\n")
entry = lambda what, d: {"applies_to": what, "effective_date": d, "rule": "nth_day_after_law"}
E = [entry("paragraph (c) of subdivision 1 of section 838-a of the executive law as added by section one of this act", "2016-11-28")]
got = ed._carried_provisions(E, ed.act_sections(CH), ACT, "2017-11-28")
check("a paragraph inside the rewritten section is carried", len(got) == 1 and got[0]["effective_date"] == "2016-11-28" and ed._provision(got[0]) == ({1}, [("838-a", "1", "c")]), got)
check("a record cited to it takes the date", ed.provision_entry(got, 1, ACT, ed.citation_path("Executive Law § 838-a(1)(c)")) is not None)
check("a record cited to its neighbor does not", ed.provision_entry(got, 1, ACT, ed.citation_path("Executive Law § 838-a(1)(a)")) is None)
check("the general date is not repeated", ed._carried_provisions(E, ed.act_sections(CH), ACT, "2016-11-28") == [])
check("another section of the same law carries nothing", ed._carried_provisions(E, ed.act_sections(CH), ACT.replace("838-a", "839"), "2017-11-28") == [])
check("another law carries nothing", ed._carried_provisions(E, ed.act_sections(CH), ACT.replace("executive law", "penal law"), "2017-11-28") == [])
check("the unit itself is dated by its section", ed._carried_provisions(E, ed.act_sections(CH), ACT.replace("Section 838-a of", "Paragraph (c) of subdivision 1 of section 838-a of"), "2017-11-28") == [])
check("section words", [ed._section_word(n) for n in (1, 20, 42, "12-a", 120)] == ["one", "twenty", "forty-two", "twelve-a", "120"])

p = os.path.join(T, "pipeline", "cache", "text_marked", "2017-S980.txt")
if os.path.exists(p):
    import extract_duties as x
    e = x.b202_parse(open(p).read(), "2017-02-01")
    d = {ed._provision(z)[1][0][-1]: z["effective_date"] for z in e["section_dates"] if ed._provision(z)}
    check("2017-S980: act 2017-11-28, (a) and (b) on the 90th day, (c) at signing", e["effective_date"] == "2017-11-28" and d == {"a": "2017-02-26", "c": "2017-02-01"}, (e["effective_date"], d))

TEXT = "§ 5. The clerk shall send a written warning by first class mail to each owner during the first ninety days of operation. The board shall appoint a chair and shall adopt rules."
rec = lambda i, q, s, c="Section 5 of the act", a="DMV", k="duty": {"obligation_id": i, "matter_id": "2025-S1", "kind": k, "agency": a, "quote": q, "action_summary": s, "citation": c}
a = rec("1", "shall send a written warning by first class mail to each owner", "Send a written warning to each owner by first class mail.")
b = rec("2", "The clerk shall send a written warning by first class mail to each owner during the first ninety days", "Send a written warning by mail to each owner for ninety days.")
run = lambda *r, ok=(), text=TEXT: [(x["obligation_id"], y["obligation_id"]) for x, y in oc.pairs(list(r), lambda law: text, ok)]
check("one quote inside the other is listed", run(a, b) == [("1", "2")], run(a, b))
check("partly overlapping quotes are listed", run(a, rec("3", "by first class mail to each owner during the first ninety days of operation", "Send each owner a warning by first class mail.")) == [("1", "3")])
check("a settled pair is not", run(a, b, ok={oc.key(a, b)}) == [])
check("another body is not", run(a, {**b, "agency": "DOT"}) == [])
check("an unnamed body is", run(a, {**b, "agency": "Unspecified"}) == [("1", "2")])
check("another kind is not", run(a, {**b, "kind": "power"}) == [])
check("two duties in one sentence are not", run(rec("4", "The board shall appoint a chair", "Appoint a chair."), rec("5", "The board shall appoint a chair and shall adopt rules", "Adopt rules.")) == [])
check("list items are not", run({**a, "citation": "Tax Law § 5(2)(a)"}, {**b, "citation": "Tax Law § 5(2)(b)"}) == [])
check("a sentence printed in two sections is two provisions", run({**a, "citation": "Tax Law § 5"}, {**b, "citation": "Tax Law § 6"}, text=TEXT + TEXT) == [])
check("unless both records cite one of them", run({**a, "citation": "Tax Law § 5"}, {**b, "citation": "Tax Law § 5(2)"}, text=TEXT + TEXT) == [("1", "2")])
import extract_duties as xd          # noqa: E402
Q = "The district shall provide quarterly reports to the monitors, and annual reports to the commissioner."
two = lambda a, b, q=Q: xd.second_act({"quote": q, "action_summary": a}, {"quote": q, "action_summary": b})
check("quarterly and annual reports are two duties", two("Provide quarterly reports to the monitors.", "Provide annual reports to the commissioner."))
check("the same report twice is one", not two("Provide quarterly reports to the monitors.", "Provide the monitors with quarterly reports."))
V = "the board shall notify the voter of such defect and, if time permits, provide the voter with a new ballot"
check("notify and provide are two duties", two("Notify the voter of the defect.", "Provide the voter with a new ballot.", V))
check("one summary that states both acts is one", not two("Notify the voter and provide a new ballot.", "Provide the voter with a new ballot.", V))
ev = lambda q, k="on_effective_date": xd.event_before({"quote": q, "deadline_kind": k})
check("days before a hearing: no date", ev("The proposed plans shall be made public at least three business days before such public hearing."))
check("before adopting the plans: no date", ev("Prior to adopting the plans, the board shall conduct a public hearing."))
check("the effective date itself stays", not ev("shall be published at least thirty days before the submission required on the effective date of this act"))
check("a plain setup duty stays", not ev("The board shall adopt a conflict of interest policy."))
CL = "Section 1. The tax law is amended.\n\n§ 2. This act shall take effect immediately; provided however that: (a) the office shall submit an amendment to the state plan; (b) this act shall not take effect until sixty days following the date that the United States Department approves a state plan amendment."
e = ed.parse_effective(CL, "2017-10-23")
check("an act that waits for an approval has no date, its own clause does", e["effective_date"] is None and e["rule"] == "on_event" and e["section_dates"][0]["effective_date"] == "2017-10-23", e)
e = ed.parse_effective("Section 1. X.\n\n§ 2. This act shall take effect immediately.", "2017-10-23")
check("a plain act keeps its date", e["effective_date"] == "2017-10-23")
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
