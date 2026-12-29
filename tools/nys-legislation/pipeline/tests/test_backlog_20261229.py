"""Dec 29 2026 (B296, B298, B299, B301 to B304, B306): classes of holders, event-tied deadlines, page headers inside quotes, board-size sentences, shared-sentence fixes."""
import json, re, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


def holder(a, j="state", unit=None):
    o = {"agency": a, "jurisdiction": j, "agency_unit": unit}
    N.bl1229_holder(o)
    return o["agency"], o["jurisdiction"], o["agency_unit"]


check("a class of police bodies has no named holder", holder("Law Enforcement Agency Having Jurisdiction") == ("Unspecified", None, None))
check("the misconduct office is a named body", holder("Law Enforcement Misconduct Investigative Office")[0] == "Law Enforcement Misconduct Investigative Office")
check("a local police agency is local", holder("Local Law Enforcement Agency") == ("Municipalities (all)", "local", None))
check("a parking bureau is local", holder("Parking Violations Bureau") == ("Municipalities (all)", "local", "Parking Violations Bureau"))
check("New York City's own bureau stays", holder("New York City Parking Violations Bureau", "nyc")[0] == "New York City Parking Violations Bureau")
check("Buffalo's agency stays", holder("Buffalo Traffic Violations Agency", "local", "City of Buffalo")[2] == "City of Buffalo")
check("small business is a division of ESD", holder("Division for Small Business") == ("ESD", "state", "Division for Small Business"))
check("the City's small business department is not", holder("SBS", "nyc")[0] == "SBS")
check("a class is not a unit", holder("School districts", "local", "Current School District") == ("School districts", "local", None))
check("a named district stays", holder("School districts", "local", "Wyandanch Union Free School District")[2] == "Wyandanch Union Free School District")



def state(q, a="DOH", actor="the state"):
    o = {"agency": a, "jurisdiction": "state", "agency_unit": None, "actor_raw": actor, "quote": q}
    N.bl1229_holder(o)
    return o["agency"], o["agency_unit"]


check("the State itself", state("the state shall withhold funding from those districts") == ("State agencies", "State of New York"))
check("a federal department is not the holder", state("the state shall apply to the United States department of veterans affairs")[0] == "State agencies")
check("a body named beside the State keeps the record", state("If the Department undertakes the project, the state shall enter into an agreement")[0] == "DOH")
check("the State acting through an official", state("the state may, acting through the budget director, amend it", "DOB")[0] == "DOB")
check("the Governor stays", state("The state may elect to provide", "Governor")[0] == "Governor")

q = {"quote": "until it has independently S. 2810--c 43 A. 4010--c verified that"}
check("a page header leaves the quote", N.strip_page_header(q) and q["quote"] == "until it has independently verified that" and "S. 2810" in q["quote_original"])
q = {"quote": "a manufacturer may be clas- S. 2 11 A. 2 sified as eligible"}
check("a word broken by the header is joined", N.strip_page_header(q) and q["quote"] == "a manufacturer may be classified as eligible")
q = {"quote": "as proposed in legislative bills numbers S.5928-A and A.8134-A, takes effect"}
check("bill numbers in a sentence stay", not N.strip_page_header(q))

q = {"quote": "all long- S. 2810--c 43 A. 4010--c term leases and twenty- S. 2810--c 44 A. 4010--c five members"}
check("a compound at a page break keeps its hyphen", N.strip_page_header(q, "a long-term lease") and q["quote"] == "all long-term leases and twenty-five members" and "S. 2810" in q["header_removed"])

# the code review of Dec 29 2026: made-up acts signed Mar 1 2026
import effective_date as E  # noqa: E402
S1 = "Section 1. Subdivision 2 of section 5 of the tax law is amended to read as follows:\n\n2. {{The commissioner shall publish the yearly report on the exemption granted.}}\n\n§ 2. Section 9 of the tax law is amended to read as follows:\n\n{{The commissioner shall keep a register of every exemption that was granted.}}\n\n§ 3. "
REC1 = {"quote": "The commissioner shall publish the yearly report on the exemption granted.", "citation": "Tax Law § 5(2)"}


def act(clause, resolver=lambda **k: None):
    return N.b202_parse(S1 + clause, "2026-03-01", resolver)


e = act("This act shall take effect immediately; provided that the amendments to subdivision 2 of section 5 of the tax law made by section one of this act shall take effect April 1, 2025.")
check("no provision starts before the signing", N.section_effective(REC1, S1, e)[0] == "2026-03-01")
e = act("This act shall take effect immediately; provided that section one of this act shall take effect January 1, 2027; and provided further that section two of this act shall take effect one year after such effective date.")
check("'such effective date' is the date stated just before", [x["effective_date"] for x in e["section_dates"] if "two" in x["applies_to"]] == ["2028-01-01"])
base, N.APPLY_B202 = N.APPLY_B202, False
e = act("This act shall take effect immediately, provided, however, that section one of this act shall take effect on the same date and in the same manner as chapter 642 of the laws of 2004, takes effect.")
N.APPLY_B202 = base
e2 = {"effective_date": "2026-03-01", "section_dates": [{"applies_to": "section one of this act", "effective_date": None, "rule": "same_as_chapter_unresolved"}]}
check("a section that waits on an unknown chapter has no date", N.section_effective(REC1, S1, e2) == (None, "open"))
SUCH = "This act shall take effect immediately; provided, however, if this act shall become a law after June 1, 2025, it shall be deemed to have been in effect on and after such date."
check("deemed in effect on such date", (act(SUCH)["retroactive_to"], act(SUCH.replace("2025", "2026"))["retroactive_to"]) == ("2025-06-01", None))

real_drop, N.drop = N.drop, lambda *a, **k: None
sur = lambda n: {"obligation_id": "T-%02d" % n, "agency": "Counties", "quote": SURQ, "actor_raw": "x", "citation": None}
SURQ = "A local law enacted pursuant to the authority of this section shall go into effect on the first day of January next succeeding and the surcharge shall end"
two = [sur(1), sur(2)] if N.SURCHARGE_LAW_DATE.search(SURQ) else None
check("the made-up surcharge sentence fits the rule", two is not None)
if two:
    N.post_pass_bl1229({"key": "T"}, [], two)
    check("two date sentences do not delete each other", len(two) == 2)
pol = [{"obligation_id": "T-0%d" % n, "agency": a, "jurisdiction": "state", "quote": "police agency or other law enforcement agency shall inform", "actor_raw": a, "citation": "Public Health Law § 1"} for n, a in ((1, "Police Agency"), (2, "Unspecified"))]
N.post_pass_bl1229({"key": "T"}, pol, [])
N.drop = real_drop
check("two unnamed police bodies are one record", [r["obligation_id"] for r in pol] == ["T-02"])

check("a first meeting is an event", N.FIRST_MEETING.search("These trustees shall at the first regular meeting of the board determine by lot"))
check("a dated meeting rule is not", not N.FIRST_MEETING.search("The council shall hold its first meeting within thirty days"))
check("a board-size sentence", N.BOARD_SIZE_ONLY.search("The Wallkill public library district shall be managed, operated and controlled by a board of trustees consisting of at least seven but no more than eleven members."))
check("a named appointer keeps the record", not N.BOARD_SIZE_ONLY.search("The authority shall be governed by a board of directors consisting of nine directors, to be appointed by the governor."))

# co-holders that share one actor phrase and one sentence: the fix reaches the named holder only
key = "TEST-LAW"
N.load_recheck_fixes()
N.RECHECK_BY_LAW[key] = [("t|1", {"law": key, "quote": "the mayor and the supervisors shall pay over", "actor_raw": "the mayor and the supervisors", "kind": "duty", "fixes": {}, "drop": True, "why": "t", "holder": ["Towns", None]})]
recs = [{"obligation_id": "%s-%02d" % (key, n), "quote": "the mayor and the supervisors shall pay over", "actor_raw": "the mayor and the supervisors", "agency": a, "agency_unit": None, "citation": None} for n, a in ((1, "Cities"), (2, "Towns"))]
real_drop, N.drop = N.drop, lambda *a, **k: None
N.apply_recheck_fixes({"key": key}, "", (recs, []))
N.drop = real_drop
del N.RECHECK_BY_LAW[key]
check("only the named co-holder is removed", [r["agency"] for r in recs] == ["Cities"])

D = [r for f in sorted((N.DATA / "duties").glob("*.json")) for d in [json.load(open(f))] for r in d["obligations"]]
P = [r for f in sorted((N.DATA / "powers").glob("*.json")) for d in [json.load(open(f))] for r in d.get("powers", d.get("obligations", []))]
A = D + P
check("both lists were read", len(D) > 30000 and len(P) > 15000)


def none_left(name, rows):
    rows = [r["obligation_id"] for r in rows]
    check("%s %d %s" % (name, len(rows), rows[:5]), not rows)


none_left("no class of police bodies is stored as an agency", [r for r in A if N.POLICE_CLASS.match(r["agency"]) or N.LOCAL_POLICE.match(r["agency"])])
none_left("no violations bureau is stored as a State body", [r for r in A if N.VIOLATIONS_BUREAU.search(r["agency"]) and r["jurisdiction"] == "state"])
none_left("the State itself is never stored as one agency", [r for r in A if N.bl1229_holder(dict(r)) == "the_state_itself"])
none_left("no quote holds a page header", [r for r in A if N.PAGE_HEADER.search(r["quote"])])
none_left("no first-meeting act is dated on the effective date", [r for r in D if r["deadline_kind"] == "on_effective_date" and N.FIRST_MEETING.search(r["quote"])])
none_left("no board-size sentence is stored", [r for r in A if N.BOARD_SIZE_ONLY.search(r["quote"])])
none_left("no locality unit is a class", [r for r in A if r["agency"] in N.LOC_GROUPS_B and N.CLASS_UNIT.match(r.get("agency_unit") or "")])
F = json.load(open(N.RECHECK_FIXES_FILE))["records"]
K = lambda law, q, a: (law, re.sub(r"\W+", "", (q or "").lower())[:200], re.sub(r"\W+", "", (a or "").lower()))
gone = {}
for k, v in F.items():
    if "|BL1229_" in k and v["drop"]:
        gone.setdefault(K(v["law"], v["quote"], v["actor_raw"]), []).append(v)
check("the removals were read", sum(map(len, gone.values())) > 240)
none_left("no record judged not real is stored", [r for r in A for v in gone.get(K(r["matter_id"], r.get("quote_original") or r["quote"], r["actor_raw"]), [])
                                                   if v.get("citation") in (None, r.get("citation")) and v.get("holder") in (None, [r["agency"], r.get("agency_unit")])])
have = {(r["matter_id"], re.sub(r"\W+", "", r["quote"].lower())) for r in A}
add = [(l, x) for l, v in json.load(open(N.DATA / "passage_additions.json"))["laws"].items() for x in v if x.get("tag") == "20261229r"]
miss = [(l, x["quote"][:60]) for l, x in add if (l, re.sub(r"\W+", "", x["quote"].lower())) not in have]
check("every provision the audit found missing is stored %s" % miss, len(add) >= 6 and not miss)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
