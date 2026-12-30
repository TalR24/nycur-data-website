"""Night 20261230: every wording that grants jurisdiction is a power, and one that also orders something stays a duty."""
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


def p(q):
    return ed.ag11_power(q, q)


check("retain (2009-A156)", p("During the period of a defendant's participation in the judicial diversion program, the court shall retain jurisdiction of the defendant."))
check("also have (2021-S2740)", p("Such tribunal, except in a city with a population of one million or more, shall also have jurisdiction of abandoned vehicle violations."))
check("continue to have (2015-A7683)", p("The criminal court of the city of New York shall continue to have jurisdiction over any criminal charge brought for violation of the rules of the authority."))
check("have, as before", p("The court shall have exclusive original jurisdiction over such proceedings."))
check("a second order keeps it a duty (2017-A9505)", not p("shall have jurisdiction in each of the participating towns, shall preside in the town courts of such towns"))
check("a denial stays a duty (2011-A8510)", not p("no court of this state shall have jurisdiction to hear or determine any matter"))
check("retaining records is a duty", not p("The court shall retain the records of each proceeding under its jurisdiction."))
check("continuing a program is a duty", not p("The board shall continue to operate the program within its jurisdiction."))
C = "The commission shall require each electric corporation, gas corporation, and municipality to establish an independent classification of service"
check("the party to be required holds nothing (2025-A11560)", ed.required_party({"quote": C, "agency": "Municipalities (all)", "agency_org_type": "local government group"}))
check("the body that must require it does", not ed.required_party({"quote": C, "agency": "PSC", "agency_org_type": "board/commission"}))
check("a locality's own duty", not ed.required_party({"quote": "Each municipality shall establish a classification of service", "agency_org_type": "local government group"}))
check("powers include (2013-A7807)", ed.powers_item("The powers of the Superintendent with respect to supervisory colleges include:\n\n(1) initiating the establishment of a supervisory college;"))
check("powers include, with an order", not ed.powers_item("The powers of the board include: (1) hiring staff, and the board shall report annually"))
E = {"deadline_kind": "on_effective_date"}
check("hearings on a draft (2019-S6599)", ed.draft_step(dict(E, quote="The council shall hold at least six regional public hearings on the draft criteria")))
check("a draft posted for comment (2021-A7389)", ed.draft_step(dict(E, quote="Any generic environmental impact statement draft shall be posted on the department's website")))
check("a hearing with no draft keeps its date", not ed.draft_step(dict(E, quote="The task force shall hold at least one public hearing in the state")))
check("a stated date stays", not ed.draft_step({"deadline_kind": "fixed_date", "quote": "hold a hearing on the draft report no later than October first"}))
T = "The rates of such tax shall [be one] {{not exceed three}} percent of the per diem rental rate for each room"
check("a fixed rate that becomes a higher cap (2025-A7634)", ed.raised_cap("The rates of such tax shall not exceed three percent of the per diem rental rate for each room", T))
check("a cap that goes down", not ed.raised_cap("The rates of such tax shall not exceed one percent of the per diem rental rate for each room", T.replace("[be one]", "[be three]").replace("exceed three", "exceed one")))
print("%d passed, %d failed" % (ok, bad))
