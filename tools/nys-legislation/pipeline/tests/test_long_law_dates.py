"""Dec 24 2026, the audit of 78 long laws: Part and Subpart dates, a Part's own dated sections, prohibitions, start dates."""
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import effective_date as E
import extract_duties as N
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    if not cond:
        print("FAIL: " + name)


T = """PART ZZ

Section 1. The labor law is amended by adding a new section 9 to read as follows:

{{§ 9. The commissioner shall post the notice on the website of the department.}}

§ 2. This act shall take effect immediately. {{Part aaa}}

Section 1. {{The commissioner shall count the forms filed under this article each year.}}

§ 2. {{The commissioner shall mail the forms to each county clerk in the state.}}

§ 3. {{The commissioner shall burn the forms left over at the end of the year.}}

§ 4. This act shall take effect immediately and shall be deemed to have been in full force and effect on and after April 1, 2019 provided that: 1. sections two through three of this act shall take effect January 1, 2020; 2. any rules may be promulgated.

PART BBB

Section 1. This act enacts into law components of legislation. Each component is wholly contained within a Subpart.

{{Subpart}} A

Section 1. {{The commissioner shall audit the fund kept for the canal corporation.}}

§ 2. This act shall take effect July 1, 2019.

{{Subpart}} B

Section 1. {{The commissioner shall close the fund kept for the bridge authority.}}

§ 2. This act shall take effect immediately.

§ 3. This act shall take effect immediately provided, however, that the applicable effective date of Subparts A through B of this act shall be as specifically set forth in the last section of such Subparts.

PART CCC

Section 1. {{The commissioner shall issue the bonds described in this section of the act.}}

§ 2. This act shall take effect only in the event that section 1 of part A is submitted to the people at the general election.

§ 4. This act shall take effect immediately provided, however, that the applicable effective date of Parts ZZ through CCC of this act shall be as specifically set forth in the last section of such Parts.
"""
eff = E.parse_effective(T, "2019-04-12")
parts = {p["part"]: p for p in eff["section_dates"] if p.get("part")}
check("Parts past ZZ, in all three printed forms", [k for k in parts if "/" not in k] == ["ZZ", "AAA", "BBB", "CCC"])
check("Subparts are read inside their Part", {"BBB/A", "BBB/B"} <= set(parts))


def when(q):
    return N.section_effective({"quote": q, "citation": ""}, T, eff)


check("a Part's undated section takes the Part's date, not a later proviso's", when("The commissioner shall count the forms filed under this article each year.") == ("2019-04-12", "part"))
check("a range of sections takes its own date", when("The commissioner shall burn the forms left over at the end of the year.") == ("2020-01-01", "part_section"))
check("a Subpart's date wins over its Part's", when("The commissioner shall audit the fund kept for the canal corporation.")[0] == "2019-07-01")
check("the next Subpart keeps its own", when("The commissioner shall close the fund kept for the bridge authority.")[0] == "2019-04-12")
check("a Part that waits on a vote has no date", when("The commissioner shall issue the bonds described in this section of the act.") == (None, "open"))
q = E._part_date_from_quarter_or_month
check("sales tax quarter", q("This act shall take effect on the first day of a sales tax quarterly period, as described in subdivision (b) of section 1136 of the tax law, beginning at least ninety days after the date this act shall have become a law", date(2017, 4, 10))[0] == date(2017, 9, 1))
check("month after days", q("This act shall take effect on the first day of the month next commencing at least ninety days after this act shall have become a law", date(2026, 5, 28))[0] == date(2026, 9, 1))
check("an approval has no date", q("This act shall take effect upon approval by the federal centers", date(2014, 3, 31)) == (None, None))
check("section numbers without 'of this act'", E._only_section_numbers("Sections three, four, and five") and not E._only_section_numbers("section 205 of the tax law"))
check("lettered and ranged sections", N._section_set("sections fifty-nine-a and one hundred ten through one hundred twelve of this act") == {"59-a", 110, 111, 112})
check("prohibitions bind", N.prohibition_only("no permit may be issued without a hearing") and N.prohibition_only("The department may not limit the number of interviews"))
check("a grant with a limit stays a power", not N.prohibition_only("the commission may not order suspension but may recommend impeachment") and not N.prohibition_only("the board may include, but may not be limited to, a fee"))
check("a denial of authority is not a grant", not N.ae1_authority_power("Neither an assessor nor a board has the authority to consider it.") and N.ae1_authority_power("The board shall have the authority to hire staff."))
check("a start is not a deadline", N.start_date_only({"deadline_kind": "fixed_date", "deadline_text": "Beginning April 1, 2019", "recurrence": "ongoing", "quote": "x"}))
check("a due date stays", not N.start_date_only({"deadline_kind": "fixed_date", "deadline_text": "", "quote": "a report no later than February first setting forth"}))
check("the first due date of a yearly report stays", not N.start_date_only({"deadline_kind": "fixed_date", "deadline_text": "beginning December 31, 2024", "recurrence": "annual", "quote": "x"}))
print("%d passed, %d failed" % (ok, bad))
