"""parse_sunset() counts "N years after such effective date" from the law's
EFFECTIVE date (enactment + the effective-date clause; months 30 days, years
365), not from enactment (Dec 3 2026 audit: LL 163 of 2026 stored 2029-11-06,
the law gives May 2030). Run: python3 pipeline/tests/test_sunset_from_effective_date_20261203.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fetch_enacted_laws as F  # noqa: E402

LL163 = ("§ 2. This local law takes effect 180 days after it becomes law and "
         "expires and is deemed repealed 3 years after such effective date. JLB/TIW LS #20953")
LL98_2017 = ("§ 2. This local law takes effect 180 days after it becomes law and "
             "expires and is deemed repealed 2 years after such effective date. MWC 5/18/2017")
LL19_2014 = ("§ 5. This local law shall take effect July 1, 2014 and shall expire and be deemed "
             "repealed two years after the effective date thereof; provided that the amendment "
             "to section 26-509 shall not affect the expiration of such section.")
IMMEDIATE = "§ 2. This local law takes effect immediately and expires and is deemed repealed 2 years after it becomes law."
EVENT = "§ 2. This local law takes effect upon the completion of the study and expires and is deemed repealed 3 years after such effective date."


def test_ll163_counts_from_effective_date():
    assert F.parse_sunset(LL163, "2026-11-07")[1] == "2030-05-06"   # 2026-11-07 + 180d, then 3 calendar years (Dec 12 2026)


def test_ll98_of_2017():
    assert F.parse_sunset(LL98_2017, "2017-05-30")[1] == "2019-11-26"   # +180d = 2017-11-26, +730d


def test_ll19_of_2014_fixed_effective_date():
    assert F.parse_sunset(LL19_2014, "2014-05-29")[1] == "2016-07-01"   # 2014-07-01 + 2 calendar years (Dec 12 2026)


def test_after_it_becomes_law_still_counts_from_enactment():
    assert F.parse_sunset(IMMEDIATE, "2026-01-01")[1] == "2028-01-01"


def test_undatable_effective_date_gives_no_date_not_a_wrong_one():
    clause, d = F.parse_sunset(EVENT, "2026-01-01")
    assert clause and d is None


def test_event_clause_with_incidental_date_gives_no_date():
    # LL 90 of 2020: the only calendar date in the clause is the emergency order's
    ev = ("§ 4. This local law takes effect 120 days after it becomes law, provided that section "
          "three of this local law expires 180 days following the expiration of the local state of "
          "emergency declared by the mayor in emergency executive order number 98, issued on "
          "March 12, 2020, as extended.")
    clause, d = F.parse_sunset(ev, "2020-09-27")
    assert clause and d is None


# R1 (Dec 3 2026 review): a sunset clause that amends ANOTHER law's expiry, or a
# list's life, is not this law's sunset; bracketed (deleted) text is never a date source.
LL121_2023 = ("§ 9. Subdivision f of section 1 of local law number 77 for the year 2020, as amended by local law "
              "number 114 for the year 2020, is amended to read as follows: f. Expiration. The outdoor restaurants "
              "program established pursuant to this local law shall remain in effect until [September 30, 2021] "
              "{{section 6 of a local law for the year 2023 amending the New York city charter, as proposed in "
              "introduction number 31-C, takes effect}}. § 10. Any restaurant operating outdoor dining")
LL140_2021 = ("§ 7. Section 5 of local law number 1 for the year 2018, as amended by local law number 140 for the "
              "year 2021, is amended to read as follows: § 5. This local law takes effect 270 days after it becomes "
              "a law. This local law shall remain in effect until [October 31, 2021] {{September 27, 2026,}} after "
              "which date it is deemed repealed. Notwithstanding the repeal of this local law, the provisions")
LL114_2020 = ("§ 3. Subdivision f of section 1 of local law number 77 for the year 2020 is amended to read as "
              "follows: f. Expiration. The outdoor restaurants program shall remain in effect until [September 8, "
              "2020 or until such later date as the department of transportation shall determine] {{September 30, 2021}}.")
LL138_2026 = ("b. [Pilot program] {{Program}} list. {{Such list shall remain in effect until publication of a new "
              "program list. The department shall include on any new program list any building.}}")
FIXED = "§ 3. This local law takes effect immediately and expires and is deemed repealed on December 31, 2024."


def test_amendment_of_another_laws_expiry_is_not_this_laws_sunset():
    for t in (LL121_2023, LL140_2021, LL114_2020):
        assert F.parse_sunset(t, "2023-08-16") == (None, None), t[:40]


def test_a_lists_life_is_not_a_sunset():
    assert F.parse_sunset(LL138_2026, "2026-09-12") == (None, None)


def test_list_publication_clause_in_effective_date_section():
    t = ("§ 8. This local law takes effect immediately, except that the pilot program list published in "
         "accordance with section 27-2093.1 shall remain in effect until the publication of a program list in "
         "accordance with section 27-2093.1 as amended by sections one through six of this local law.")
    assert F.parse_sunset(t, "2026-09-12") == (None, None)


def test_ordinary_fixed_date_still_dated():
    assert F.parse_sunset(FIXED, "2022-05-01")[1] == "2024-12-31"


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    print(f"{fails} failed")
    sys.exit(1 if fails else 0)
