"""Plain script: a deadline counted from "the effective date of this act" inside an earlier act the law rewrites (Dec 30 2026). Prints N passed, N failed."""
import copy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_duties as ed
P = F = 0
def check(name, ok, got=""):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name, got)

LEAD = "Section 1. Sections 1, 2 and 9 of a chapter of the laws of 2021 establishing an advisory council on ferries, as proposed in legislative bills numbers S. 1 and A. 2, are amended to read as follows: "
ACT = LEAD + "Section 1. There is established a council on ferries. \u00a7 2. The council shall meet within {{sixty}} days of the call. \u00a7 9. No later than one year after the effective date of this act, the council shall report on ferries to the governor. "
OWN = "\u00a7 2. The department shall within six months of the effective date of this act publish a list of ferry landings. \u00a7 3. This act shall take effect on the same date as a chapter of the laws of 2021 takes effect."
EFF = {"rule": "same_as_chapter", "retroactive_to": "2021-12-22", "effective_date": "2022-02-24"}
REP = {"deadline_kind": "days_after_effective", "deadline_date": "2023-02-24", "enactment_date": "2022-02-24", "deadline_text": "No later than one year after the effective date of this act",
       "quote": "No later than one year after the effective date of this act, the council shall report on ferries to the governor."}
LST = {"deadline_kind": "days_after_effective", "deadline_date": "2022-08-24", "enactment_date": "2022-02-24", "deadline_text": "within six months of the effective date of this act",
       "quote": "The department shall within six months of the effective date of this act publish a list of ferry landings."}
def run(o, text=ACT + OWN, eff=EFF, **k):
    o = dict(copy.deepcopy(o), **k); ed.amended_act_dates([o], text, eff); return o["deadline_date"]
check("it counts from the rewritten act's date", run(REP) == "2022-12-22", run(REP))
check("the law's own section keeps its own date", run(LST) == "2022-08-24", run(LST))
check("a date that had passed at signing is not shown", run(REP, enactment_date="2023-01-30") is None)
check("a judged record is left alone", run(REP, recheck_fix="X") == "2023-02-24")
check("a law with its own effective date is left alone", run(REP, eff={"rule": "immediately", "retroactive_to": "2021-12-22"}) == "2023-02-24")
check("a law that amends a statute is left alone", run(REP, text=ACT.replace("Sections 1, 2 and 9 of a chapter of the laws of 2021 establishing an advisory council on ferries, as proposed in legislative bills numbers S. 1 and A. 2, are", "Section 9 of the navigation law is")) == "2023-02-24")
check("a new section added to the earlier act", run(REP, text=LEAD.replace("Sections 1, 2 and 9 of a chapter", "A chapter").replace("are amended to read", "is amended by adding a new section 9 to read") + ACT[ACT.index("\u00a7 9."):] + OWN) == "2022-12-22")
check("a partial lead stops at this law's next section", run(LST, text=LEAD.replace("Sections 1, 2 and 9 of", "Subdivision 2 of section 9 of") + "2. The council shall meet yearly. " + OWN) == "2022-08-24")
check("two new sections added at once", run(REP, text=LEAD.replace("Sections 1, 2 and 9 of a chapter", "A chapter").replace("are amended to read", "is amended by adding two new sections 2 and 9 to read").replace("\u00a7 2.", "\u00a7 2.") + "\u00a7 2. The council shall have nine members. " + ACT[ACT.index("\u00a7 9."):] + OWN) == "2022-12-22")
WHOLE = LEAD.replace("Sections 1, 2 and 9 of a chapter", "Part B of a chapter").replace("are amended", "is amended") + ACT[len(LEAD):]
check("a part rewritten whole counts from its own act, and this law's next section does not", run(REP, text=WHOLE + OWN) == "2022-12-22" and run(LST, text=WHOLE + OWN) == "2022-08-24")
check("this law's lettered section is its own", run(LST, text=LEAD.replace("Sections 1, 2 and 9 of", "Subdivision 2 of section 9 of") + "2. The council shall meet yearly. " + OWN.replace("\u00a7 2.", "\u00a7 1-a.", 1)) == "2022-08-24")
check("a span of sections", run(REP, text=ACT.replace("Sections 1, 2 and 9 of", "Sections 1 through 9 of") + OWN) == "2022-12-22" and run(LST, text=(ACT + OWN).replace("Sections 1, 2 and 9 of", "Sections 1 through 9 of")) == "2022-08-24")
check("one paragraph of the earlier act", run(REP, text=LEAD.replace("Sections 1, 2 and 9 of", "Subparagraphs (vi) and (vii) of paragraph (a) of section 9 of") + ACT[ACT.index("\u00a7 9."):][5:]) == "2022-12-22")
ed.APPLY_AMENDED_ACT_DATE = False
check("the switch matters", run(REP) == "2023-02-24")
print("%d passed, %d failed" % (P, F)); sys.exit(1 if F else 0)
