"""Calendar months and years for computed dates (Tal, Dec 12 2026)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calendar_dates as cd  # noqa: E402
from fetch_enacted_laws import parse_effective_date  # noqa: E402


def test_add_months_clamps_to_month_end():
    assert cd.add_months(date(2026, 10, 10), 6) == date(2027, 4, 10)
    assert cd.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert cd.add_months(date(2026, 5, 30), 24) == date(2028, 5, 30)


def test_law_effective_date_moves_to_the_calendar():
    recs = [{"effective_date": "2027-04-08", "deadline_date": "2027-04-08", "deadline_kind": "on_effective_date"},
            {"effective_date": "2027-04-08", "deadline_date": "2028-09-29", "deadline_kind": "days_after_effective",
             "deadline_text": "until 18 months after this local law takes effect"}]
    eff, n = cd.recalendar_law("2027-04-08", "This local law takes effect 6 months after it becomes law.", "2026-10-10", recs)
    assert eff == "2027-04-10" and n == 2
    assert recs[0]["deadline_date"] == "2027-04-10" and recs[1]["deadline_date"] == "2028-10-10"


def test_a_date_not_made_by_the_old_rule_is_left_alone():
    recs = [{"effective_date": "2027-04-01", "deadline_date": "2027-05-01", "deadline_text": "within six months of the effective date"}]
    eff, n = cd.recalendar_law("2027-04-01", "This local law takes effect on April 1, 2027.", "2026-10-10", recs)
    assert eff == "2027-04-01" and n == 0


def test_second_pass_changes_nothing():
    recs = [{"effective_date": "2027-04-10", "deadline_date": "2027-04-10", "deadline_kind": "on_effective_date"}]
    eff, n = cd.recalendar_law("2027-04-10", "This local law takes effect 6 months after it becomes law.", "2026-10-10", recs)
    assert eff == "2027-04-10" and n == 0


def test_rule_parser_uses_calendar_months():
    assert parse_effective_date("This local law takes effect 6 months after it becomes law.", "2026-10-10") == "2027-04-10"
    assert parse_effective_date("This local law takes effect 120 days after it becomes law.", "2026-10-10") == "2027-02-07"


def test_twelve_months_was_360_days_under_the_old_rule():
    recs = [{"effective_date": "2027-10-05", "deadline_date": "2027-10-05", "deadline_kind": "on_effective_date"}]
    eff, n = cd.recalendar_law("2027-10-05", "This local law takes effect 12 months after it becomes law.", "2026-10-10", recs)
    assert eff == "2027-10-10" and recs[0]["deadline_date"] == "2027-10-10"
