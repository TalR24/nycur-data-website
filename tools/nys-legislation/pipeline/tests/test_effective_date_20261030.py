"""Plain script: python3 tests/test_effective_date_20261030.py  ->  'N passed, M failed'. B15: day-of-month forms and same-date-as-reversion."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from effective_date import parse_effective

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def eff(clause, signed="2020-03-15", resolver=None):
    e = parse_effective(clause, signed, resolver=resolver, _parts=False)
    return e["effective_date"], e["rule"], e


d, r, _ = eff("§ 3. This act shall take effect on the first of January, 2020, and shall apply to all policies.", "2019-06-01")
check("fixed first of January 2020", (d, r) == ("2020-01-01", "fixed_date"), (d, r))
d, r, _ = eff("§ 2. This act shall take effect on the first day of June 2021.")
check("first day of June 2021", d == "2021-06-01" and r == "fixed_date", (d, r))
d, r, _ = eff("§ 6. This act shall take effect on the first day of January next.", "2020-03-15")
check("first day of January next", (d, r) == ("2021-01-01", "day_of_month_next_succeeding"), (d, r))
d, r, _ = eff("§ 6. This act shall take effect on the first day of January next succeeding the date on which it shall have become a law.")
check("first day of January next succeeding", d == "2021-01-01", d)
d, r, _ = eff("§ 4. This act shall take effect on January first next succeeding the date on which it shall have become a law and shall apply to contracts.")
check("January first next succeeding", d == "2021-01-01", d)
d, r, _ = eff("§ 4. This act shall take effect on the fifteenth of December next succeeding the date on which it shall have become a law.")
check("fifteenth of December", d == "2020-12-15", d)
d, r, _ = eff("§ 2. This act shall take effect on the first of the month next succeeding the date on which it shall have become a law.")
check("first of the month next succeeding", (d, r) == ("2020-04-01", "day_of_month_next_succeeding"), (d, r))
d, r, _ = eff("§ 2. This act shall take effect on the second of January next succeeding the date on which it shall have become a law.")
check("second of January", d == "2021-01-02", d)
d, r, _ = eff("§ 1. This act shall take effect on the first day of January after it becomes a law.")
check("first day of January after it becomes a law", d == "2021-01-01", d)
d, r, _ = eff("§ 3. This act shall take effect on the first of January following the first of September next succeeding the date on which it shall have become a law.")
check("compound date stays unparsed", r == "unparsed" and d is None, (d, r))
d, r, _ = eff("§ 3. This act shall take effect on the first day of the eighteenth month after it shall have become a law.")
check("first day of the eighteenth month", (d, r) == ("2021-09-01", "first_of_nth_month_after_law"), (d, r))
d, r, _ = eff("§ 2. This act shall take effect immediately.")
check("immediately unchanged", r == "immediately", r)

REV = "§ 2. This act shall take effect on the same date as the reversion of subdivision 2 of section 591 of the labor law as provided in section 10 of chapter 413 of the laws of 2003, as amended."
seen = {}


def unresolved(bills=None, chapter=None, year=None):
    seen["call"] = (chapter, year)
    return {"unresolved": True, "bills": [], "chapter": chapter, "year": year, "tried": "no chapter in the API before 2009"}


d, r, e = eff(REV, "2019-06-01", unresolved)
check("reversion unresolved rule", d is None and r == "same_as_reversion_unresolved", (d, r))
check("reversion unresolved keeps reference", e.get("reference", {}).get("chapter") == 413 and e["reference"].get("year") == 2003, e.get("reference"))
check("reversion looked up chapter 413 of 2003", seen.get("call") == (413, 2003), seen)


def known(bills=None, chapter=None, year=None):
    return {"chapter": chapter, "year": year, "signed_date": "2019-01-10", "effective_date": "2019-01-10", "rule": "immediately", "expires_date": "2022-09-01"}


d, r, e = eff(REV, "2019-06-01", known)
check("reversion resolved to the chapter's expiry", (d, r) == ("2022-09-01", "same_as_reversion"), (d, r))
d, r, e = eff(REV, "2019-06-01", None)
check("reversion without resolver stays open", r == "same_as_reversion_unresolved", r)

# E1/E2/E3 (night 20261030)
C1 = "§ 3. This act shall take effect immediately, provided, however, that the amendments to section 500-c of the correction law made by section two of this act shall not affect the repeal of such section and shall be deemed to repeal therewith."
_, _, e = eff(C1)
check("E1 'deemed to repeal therewith' is section-bound", e.get("expires_rule") == "with_referenced_section", e.get("expires_rule"))
_, _, e = eff("§ 2. This act shall take effect immediately and shall be deemed to have been in full force on and after December 21, 2018.", "2019-03-01")
check("E2 retroactive without 'and effect'", e.get("retroactive_to") == "2018-12-21", e.get("retroactive_to"))
_, _, e = eff("§ 2. This act shall take effect immediately; provided that the amendments to section 4 of chapter 434 of the laws of 2022 made by section one of this act shall not affect the repeal of such chapter and shall be deemed repealed therewith.")
check("E3 'such chapter' is section-bound", e.get("expires_rule") == "with_referenced_section", e.get("expires_rule"))
_, _, e = eff("§ 5. This act shall take effect immediately, provided that: (a) the amendments to item (d) of section 11-0907 of the environmental conservation law, made by section one of this act, shall not affect the expiration and repeal of the amendments thereto, made by chapter 141 of the laws of 2014, and shall expire and be deemed repealed therewith, when upon such date section two of this act shall take effect.")
check("E3 'amendments thereto' is section-bound", e.get("expires_rule") == "with_referenced_section", e.get("expires_rule"))
_, _, e = eff("§ 2. This act shall take effect immediately; the amendments to section 1680 of the public authorities law shall not affect the expiration and repeal of such undesignated paragraphs pursuant to section 5 of chapter 371 of the laws of 1998, as amended, and shall expire and be deemed repealed therewith.")
check("E3 'such undesignated paragraphs' is section-bound", e.get("expires_rule") == "with_referenced_section", e.get("expires_rule"))

# N1 (night 20261101): the law's own marked text moves the referenced section's expiry
CL = "§ 4. This act shall take effect immediately, provided, however, that the amendments to section 1950 of the education law made by section one of this act and the amendments to section 3 of chapter 396 of the laws of 2012 made by section three of this act shall not affect the repeal of such provisions and shall be deemed repealed therewith."
AM = "§ 2. Section 4 of chapter 396 of the laws of 2012, amending the education law, is amended to read as follows:\n\n § 4. This act shall take effect immediately and shall expire and be deemed repealed July 1, [2014] {{2019}}.\n\n"
def idx(bills=None, chapter=None, year=None):
    return {"chapter": chapter, "year": year, "signed_date": "2012-07-01", "effective_date": "2012-07-01", "rule": "immediately", "expires_date": "2014-07-01"}
e = parse_effective(AM + CL, "2013-12-01", resolver=idx, _parts=False)
check("N1 amended expiry wins over chapter index", e["expires_date"] == "2019-07-01" and e.get("expires_source") == "amended_in_this_law", (e["expires_date"], e.get("expires_source")))
e = parse_effective(CL, "2013-12-01", resolver=idx, _parts=False)
check("N1 not amended in this law: index date stays", e["expires_date"] == "2014-07-01" and not e.get("expires_source"), (e["expires_date"], e.get("expires_source")))
e = parse_effective(AM.replace("chapter 396", "chapter 111") + CL, "2013-12-01", resolver=idx, _parts=False)
check("N1 other chapter amended: index date stays", e["expires_date"] == "2014-07-01", e["expires_date"])

# N2 (night 20261105): this law amends the referenced chapter's act clause; the date is recomputed from the amended clause
def idx2(bills=None, chapter=None, year=None):
    return {"chapter": 743, "year": 2021, "signed_date": "2021-12-22", "effective_date": "2022-06-20", "rule": "nth_day_after_law"}
T4 = "§ 4. This act shall take effect immediately; provided, however, sections one and two of this act shall take effect on the same date and in the same manner as a chapter of the laws of 2021, amending the public health law, as proposed in legislative bills numbers S. 5973 and A. 6392, takes effect."
A3 = "§ 3. Section 3 of a chapter of the laws of 2021, amending the public health law, as proposed in legislative bills numbers S. 5973 and A. 6392, is amended to read as follows:\n\n § 3. This act shall take effect [on the one hundred eightieth day] {{one year}} after it shall have become a law[; provided, however, that if chapter 149 of the laws of 2020 shall not have taken effect then this act shall take effect on the same date]. {{Effective immediately, rules may be made.}}\n\n"
e = parse_effective(A3 + T4, "2022-02-24", resolver=idx2, _parts=False)
sd = [x for x in e["section_dates"] if x["rule"] == "same_as_chapter"]
check("N2 amended clause recomputed from chapter signing date", sd and sd[0]["effective_date"] == "2022-12-22" and sd[0].get("effective_source") == "amended_in_this_law", sd)
e = parse_effective(T4, "2022-02-24", resolver=idx2, _parts=False)
sd = [x for x in e["section_dates"] if x["rule"] == "same_as_chapter"]
check("N2 not amended: index date stays", sd and sd[0]["effective_date"] == "2022-06-20" and "effective_source" not in sd[0], sd)
e = parse_effective(A3.replace("a chapter of the laws of 2021", "chapter 111 of the laws of 2021") + T4, "2022-02-24", resolver=idx2, _parts=False)
sd = [x for x in e["section_dates"] if x["rule"] == "same_as_chapter"]
check("N2 other chapter amended: index date stays", sd and sd[0]["effective_date"] == "2022-06-20", sd)

# N3 (night 20261108): "take effect D; provided that if this act shall have become a law after such date it shall take effect immediately and ... deemed in full force on and after D"
CD = "§ 3. This act shall take effect July 1, 2021; provided, however, that if this act shall have become a law after such date it shall take effect immediately and shall be deemed to have been in full force and effect on and after July 1, 2021."
e = parse_effective(CD, "2021-12-22", _parts=False)
check("N3 signed after the date: effective = signing", e["effective_date"] == "2021-12-22" and e["rule"] == "immediately_after_date" and e["retroactive_to"] == "2021-07-01", (e["effective_date"], e["rule"], e["retroactive_to"]))
e = parse_effective(CD, "2021-06-15", _parts=False)
check("N3 signed before the date: fixed date unchanged", e["effective_date"] == "2021-07-01" and e["rule"] == "fixed_date", (e["effective_date"], e["rule"]))

e = parse_effective("§ 5. This act shall take effect July 1, 2021, except that if it shall have become a law subsequent to such date, this act shall take effect immediately and be deemed to have been in full force and effect on and after July 1, 2021.", "2021-12-22", _parts=False)
check("N3 2021-S7159 clause (subsequent to)", e["effective_date"] == "2021-12-22" and e["rule"] == "immediately_after_date" and e["retroactive_to"] == "2021-07-01", (e["effective_date"], e["rule"], e["retroactive_to"]))

# N4 (night 20261110): fixed date before the signing date
A33 = "\u00a7 2. This act shall take effect January 1, 2024."
e = parse_effective(A33, "2024-01-30", _parts=False)
check("N4 A3340 fixed date before signing: effective = signing, stated date kept (B294)", e["effective_date"] == "2024-01-30" and e["rule"] == "fixed_date_before_signing" and e["retroactive_to"] == "2024-01-01", (e["effective_date"], e["rule"], e["retroactive_to"]))
e = parse_effective(A33, "2023-12-01", _parts=False)
check("N4 fixed date after signing unchanged", e["effective_date"] == "2024-01-01" and e["rule"] == "fixed_date", (e["effective_date"], e["rule"]))
e = parse_effective("\u00a7 2. This act shall take effect January 1, 2024 and shall be deemed to have been in full force and effect on and after January 1, 2024.", "2024-01-30", _parts=False)
check("N4 deemed in full force: signing + retroactive_to", e["effective_date"] == "2024-01-30" and e["rule"] == "fixed_date_before_signing" and e["retroactive_to"] == "2024-01-01", (e["effective_date"], e["rule"], e["retroactive_to"]))

e = parse_effective("\u00a7 26. This act shall take effect immediately, provided however, that if this act is enacted before April 1, 2013, it shall take effect on April 1, 2013.", "2013-07-31", _parts=False)
check("B294 a date that only applied to an earlier signing is not kept", e["effective_date"] == "2013-07-31" and e["retroactive_to"] is None, (e["effective_date"], e["retroactive_to"]))

for c in ("This act shall take effect immediately, provided however, that if this act shall have become a law before April 1, 2013, it shall take effect on April 1, 2013.",
          "This act shall take effect immediately and section one of this act shall take effect April 1, 2013.",
          "This act shall take effect immediately, except that section one shall take effect on April 1, 2013."):
    e = parse_effective("\u00a7 9. " + c, "2013-07-31", _parts=False)
    check("B294 a conditional or one-section date is not the act's", e["retroactive_to"] is None, (c, e["retroactive_to"]))

# N5 (night 20261110): 2021-S9403 two section lists, two offsets
C5 = "\u00a7 5. This act shall take effect immediately; provided, however, that sections one and three of this act shall take effect one year after it shall have become a law and section four of this act shall take effect on the one hundred twentieth day after it shall have become a law. Effective immediately, rules may be made."
e = parse_effective(C5, "2022-11-22", _parts=False)
sd = {x["applies_to"]: x["effective_date"] for x in e["section_dates"]}
check("N5 S9403 offsets stay with their sections", sd == {"sections one and three of this act": "2023-11-22", "section four of this act": "2023-03-22"}, sd)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
