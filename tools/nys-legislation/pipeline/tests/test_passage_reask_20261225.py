"""Dec 25 2026: a passage re-read can only add records (B272); X-20 applications on a prescribed form."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_duties as N
import passage_reask as P
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    if not cond:
        print("FAIL: " + name)


TEXT = "Section 1. The education law is amended by adding a new section 9 to read as follows:\n\n{{§ 9. The commissioner shall publish a report on class size. The commissioner may waive the class size limit for a rural district.}}\n\n§ 2. This act shall take effect immediately.\n"
LAW = {"key": "2099-S1", "matter_id": "2099-S1", "session": 2099, "print_no": "S1", "chapter_number": 1, "chapter_year": 2099, "signed_date": "2099-01-02", "enactment_date": "2099-01-02", "title": "t"}
REC = {"actor_raw": "The commissioner", "actor_resolved": "commissioner of education", "actor_unit": None, "action_summary": "Waive the limit.", "deliverable_type": "other", "citation": "Education Law § 9",
       "quote": "The commissioner may waive the class size limit for a rural district.", "deadline": {"kind": "none", "fixed_date": None, "offset": None, "text": None}, "recurrence": "ongoing", "affected_groups": [], "provision_kind": "power", "extends_existing": False}
N.EFFECTIVE["2099-S1"] = {"rule": "immediately", "effective_date": "2099-01-02", "raw_clause": "This act shall take effect immediately."}
N.PASSAGE_CTX["2099-S1"] = (LAW, TEXT)
held = {"obligation_id": "2099-S1-01", "quote": "The commissioner shall publish a report on class size.", "kind": "duty", "agency": "SED"}
res = {"model": "m", "obligations": [dict(held)]}
check("one record added", N.add_passage_records("2099-S1", res, {"2099-S1": [REC]}) == 1)
check("the first record keeps its place, number and content", res["obligations"][0] == held)
check("the addition is numbered after it and its quote is verified", res["obligations"][1]["obligation_id"] == "2099-S1-02" and res["obligations"][1]["quote_verified"])
check("a second ingest adds nothing", N.add_passage_records("2099-S1", res, {"2099-S1": [REC]}) == 0 and len(res["obligations"]) == 2)
kept, refused = P.screen("2099-S1", [REC, {**REC, "quote": "publish a report on class size"}, {**REC, "quote": "The commissioner shall hire ten inspectors every year."}], TEXT, [held["quote"]], [])
check("a repeat of a stored record and an invented quote are refused", len(kept) == 1 and [w for w, _ in refused] == ["already stored", "quote not in the law"])
check("a sentence a rule set aside is refused", P.screen("2099-S1", [REC], TEXT, [], [REC["quote"]])[1][0][0] == "set aside by rule")
body, n, checks = P.packets_of(LAW, [{"check": "b", "sentence": REC["quote"]}, {"check": "passive_subject_actor", "record": "2099-S1-01"}], TEXT, [held], [])[0]
check("the packet shows the flag, the record to check and what is recorded", n == 1 and checks == ["2099-S1-01"] and "- 2099-S1-01 | duty" in body and "1. The commissioner may waive" in body)
form = lambda q, who: N.x20_applicant_form({"quote": q, "actor_raw": who})
check("an applicant's form", form("Such exemption shall be granted only upon application by the owner of such real property on a form prescribed by the commissioner.", "the commissioner"))
check("an application to a department", form("Application for a permit shall be made by the owner in a manner and format prescribed by the Department.", "the Department"))
check("the form itself is the board's duty", not form("Application forms for use pursuant to this section shall be in a form prescribed by the state board of elections.", "the state board of elections"))
check("a school district's own application stays", not form("Such application shall be in a form prescribed by the commissioner and shall be submitted not later than May fifteenth of each school year.", "All school districts"))
check("a body that issues a licence on a form stays", not form("the authority shall issue a license in such form as shall be determined by its rules", "the authority"))
adds = json.load(open(N.DATA / "passage_additions.json"))["laws"]
have = {}
for y in N.PILOT_SESSIONS:
    for folder, name in (("duties", "obligations"), ("powers", "powers"), ("dropped", "dropped")):
        for r in json.load(open(N.DATA / folder / ("%d.json" % y)))[name]:
            have.setdefault(r["matter_id"], []).extend(N.eo.alnum(q) for q in (r["quote"], r.get("quote_original")) if q)          # a widened quote keeps its first wording
lost = [(k, o["quote"][:60]) for k, v in adds.items() for o in v if not any(N.eo.alnum(o["quote"])[:120] in q or q in N.eo.alnum(o["quote"]) for q in have.get(k, []))]
check("every addition is stored or listed as dropped %s" % lost[:5], not lost)
row = {"agency": "State Legislature", "agency_full": "State Legislature", "quote": "q"}
check("one body, one name", N.merge_agency_names([row]) == 1 and row["agency"] == "Legislature" and row["quote"] == "q")
split = json.load(open(N.DATA / "agency_name_merge.json"))["merge"]
left = [r["obligation_id"] for y in N.PILOT_SESSIONS for folder, name in (("duties", "obligations"), ("powers", "powers")) for r in json.load(open(N.DATA / folder / ("%d.json" % y)))[name] if (r["agency"] in split and r["agency"] != split[r["agency"]]["agency"]) or (r["agency"] == "DOB" and r["jurisdiction"] == "nyc")]
check("no stored record uses a merged spelling %s" % left[:3], not left)
row = {"agency": "DOB", "agency_full": "Department of Buildings", "jurisdiction": "nyc"}; budget = {"agency": "DOB", "agency_full": "Division of the Budget", "jurisdiction": "state"}
N.merge_agency_names([row, budget])
check("the City buildings department is not the State budget division", row["agency"] == "Department of Buildings" and budget["agency_full"] == "Division of the Budget")
names = {}
for y in N.PILOT_SESSIONS:
    for folder, name in (("duties", "obligations"), ("powers", "powers")):
        for r in json.load(open(N.DATA / folder / ("%d.json" % y)))[name]:
            names.setdefault(r["agency"], {}).setdefault(r.get("jurisdiction"), set()).add(r["agency_full"].replace("New York City ", ""))
clash = sorted(k for k, v in names.items() if "nyc" in v and "state" in v and not v["nyc"] & v["state"])
check("no name covers both a State and a City body %s" % clash, not clash)
print("%d passed, %d failed" % (ok, bad))
