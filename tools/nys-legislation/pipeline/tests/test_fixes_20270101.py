"""Plain script: night 20270101 fixes (B261 word-form dates and applicant periods, B258 neighbor dates, B156 fund deposits). Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

# B261 word-form date
check("word date parsed", ed.b261_word_dates("no later than July first, two thousand twenty-two") == ["2022-07-01"])
check("word date, day compound", ed.b261_word_dates("on September thirty-first, two thousand ten") == [])
check("near miss: no year, no date", ed.b261_word_dates("no later than the first day of July") == [])
check("near miss: digit date is N7's job", ed.b261_word_dates("no later than July 1, 2022") == [])

# B261 applicant period
HIT = "The office of general services shall not transfer or convey the aforesaid land unless application is made to the office of general services by Warren County within 1 year after the effective date of this act."
check("applicant period matched", bool(ed.B261_APPLICANT.search(HIT)))
check("near miss: the agency's own period", not ed.B261_APPLICANT.search("The office of general services shall transfer the land within 1 year after the effective date of this act."))
check("near miss: unless the agency acts", not ed.B261_APPLICANT.search("The office shall not convey the land unless the commissioner approves it within 1 year."))

# B258 neighbor date
def rec(i, q, kind="fixed_date", d="2010-09-01", t=None):
    return {"obligation_id": i, "quote": q, "deadline_kind": kind, "deadline_date": d, "deadline_text": t}
a = rec("L-01", "The commission shall study all aspects of the title.")
b = rec("L-02", "The commission shall report by September 1, 2010 on the study.", t="by September 1, 2010")
TXT = "The commission shall study all aspects of the title. The commission shall report by September 1, 2010 on the study."
check("neighbor date cleared", ed.b258_neighbor_date(a, [a, b], TXT))
check("near miss: the record's own sentence holds the date", not ed.b258_neighbor_date(b, [a, b], TXT))
c = rec("L-03", "The commission shall study all aspects of the title.")
check("near miss: no other record owns the date", not ed.b258_neighbor_date(a, [a, c], TXT))
check("near miss: not a fixed_date", not ed.b258_neighbor_date(rec("L-04", "x shall study", kind="none", d=None), [a, b], TXT))

check("may date, digits", ed.b258_text_has_date("On or before may 1, 2016, the Corporation shall post", "2016-05-01"))
check("yearless ordinal date", ed.b258_text_has_date("by November first of each year", "2021-11-01"))
check("near miss: another day", not ed.b258_text_has_date("by November first of each year", "2021-11-02"))
check("near miss: another year", not ed.b258_text_has_date("May 1, 2015", "2016-05-01"))

# B156 fund deposit
DEP = 'Revenue from the tax imposed by such local law equal to four-thirteenths of such distribution amount shall be credited to and deposited in a special account to be known as the "civic center debt service fund".'
check("deposit matched", bool(ed.B156_DEPOSIT.search(DEP)))
check("deposit not an entitlement", ed.benefit_entitlement({"actor_raw": "the county"}, DEP) is False or not ed.benefit_entitlement({"actor_raw": "the county"}, DEP))
check("near miss: a beneficiary's entitlement", not ed.B156_DEPOSIT.search("Eligible dwelling units shall receive a partial abatement of the tax."))
print(f"{P} passed, {F} failed")
