"""The same sentence in two provisions gives two records; two versions of one provision give one (Dec 30 2026)."""
import json
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import extract_duties as ed

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


d = ed.citations_differ
check("two act sections", d("Section 50(b) of the act", "Section 51(b) of the act"))
check("a dashed paragraph", d("Education Law \u00a7 3609-b(1)(a)", "Education Law \u00a7 3609-b(1)(a-1)"))
check("two Parts", d("Section 4(a) of part LLL", "Section 4(a) of Part QQQ"))
check("one provision amended twice", not d("Executive Law \u00a7 246(4) (section 102 of Part WWW)", "Executive Law \u00a7 246(4) (section 103 of Part WWW)"))
check("version note", not d("Education Law \u00a7 355(2)(h)(4), section 1 of the act", "Education Law \u00a7 355(2)(h)(4), section 2 of the act"))
check("a provision and its part", not d("Vehicle and Traffic Law \u00a7 235", "Vehicle and Traffic Law \u00a7 235(1)"))
check("no section named", not d("Aid to Localities appropriation", "Section 11 of the act"))

S = "The claim shall be payable upon determination by the commissioner that the form has been submitted as prescribed."
T = "Section 1. " + S + "\n\u00a7 2. " + S + "\n\u00a7 3. This act shall take effect immediately.\n"


def rec(i, cite):
    return {"obligation_id": "2099-S1-%02d" % i, "matter_id": "2099-S1", "agency": "SED", "agency_unit": None, "kind": "duty", "quote": S, "citation": cite, "deadline_kind": "none", "actor_resolved_model": "the commissioner"}


check("printed twice, cited apart", ed.repeated_sentence(rec(1, "Section 1 of the act"), rec(2, "Section 2 of the act"), T))
check("printed twice, one provision", not ed.repeated_sentence(rec(1, "Education Law \u00a7 5(1), section 1 of the act"), rec(2, "Education Law \u00a7 5(1), section 2 of the act"), T))
check("printed once", not ed.repeated_sentence(rec(1, "Section 1 of the act"), rec(2, "Section 2 of the act"), T.split("\n")[0]))
check("both kept by the merge", len(ed.dedupe_law([rec(1, "Section 1 of the act"), rec(2, "Section 2 of the act")], T)) == 2)
check("a copy is still merged", len(ed.dedupe_law([rec(1, "Section 1 of the act"), rec(2, "Section 1 of the act")], T)) == 1)
judged = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "repeated_sentences_judged.json")))["laws"]
law = sorted(judged)[0]
a, b = rec(1, "Section 1 of the act"), rec(2, "Section 2 of the act"); a["matter_id"] = b["matter_id"] = law
check("laws read by hand are left alone", not ed.repeated_sentence(a, b, T))
Q1 = "Assessed value shall be reduced by fifteen percent where the property lost at least ten percent but less than twenty percent of its improved value because of the storm."
Q2 = Q1.replace("fifteen", "twenty-five").replace("ten percent", "twenty percent", 1).replace("than twenty percent", "than thirty percent")


def par(i, cite, q, law="2099-S1"):
    return dict(rec(i, cite), quote=q, matter_id=law)


check("paragraphs that differ in their numbers", ed.sibling_provisions(par(1, "Section 4(a)(i) of the act", Q1), par(2, "Section 4(a)(ii) of the act", Q2), ""))
check("one paragraph, two readings", not ed.sibling_provisions(par(1, "Section 4(a) of the act", Q1), par(2, "Section 4(a)(ii) of the act", Q2), ""))
check("other words differ too", not ed.sibling_provisions(par(1, "Section 4(a)(i) of the act", Q1), par(2, "Section 4(a)(ii) of the act", Q2 + " The assessor files it."), ""))
check("same words in two paragraphs", ed.sibling_provisions(par(1, "Tax Law \u00a7 5(a)", Q1), par(2, "Tax Law \u00a7 5(b)", Q1), "(a) " + Q1 + " (b) " + Q1))
check("same words printed once", not ed.sibling_provisions(par(1, "Tax Law \u00a7 5(a)", Q1), par(2, "Tax Law \u00a7 5(b)", Q1), "(a) " + Q1))
check("sibling paragraphs both kept", len(ed.dedupe_law([par(1, "Section 4(a)(i) of the act", Q1), par(2, "Section 4(a)(ii) of the act", Q2)], "x")) == 2)
SL = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "repeated_sentences_judged.json")))["laws_siblings"][0]
check("laws whose removed records were read keep their judged records", not ed.sibling_provisions(par(1, "Section 4(a)(i) of the act", Q1, SL), par(2, "Section 4(a)(ii) of the act", Q2, SL), ""))
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
