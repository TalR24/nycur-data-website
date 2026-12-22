"""Dec 22 2026 gold tiebreak and report-match review: the conflict detector
counts only override entries that still decide a record, the fiscal scorer
closes a bill's earlier entries once it is excluded, and the DORIS matcher
prefers a report with the duty's cadence and never restores a rejected pair."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[3] / "quality"))

import build_report_filings as brf  # noqa: E402
import score_gold as sg  # noqa: E402

Q = "The department shall post a report on its website no later than March 1 of each year."
GOLD = [{"matter_id": "1", "quote": Q, "verdict": "correct", "date": "2026-09-27",
         "fields_expected": {"agency": "DOT", "deadline_date": "2024-03-01"}}]


def conflicts(ov):
    return sg.override_gold_conflicts({"1": ov}, GOLD)


def test_remove_of_a_gold_record_is_a_conflict():
    assert len(conflicts({"remove": [{"quote_prefix": Q[:60], "agency": "DOT"}]})) == 1


def test_remove_beside_an_add_for_the_same_quote_is_not():
    ov = {"remove": [{"quote_prefix": Q[:60], "agency": "DOT"}],
          "add": [{"quote": Q, "agency": "DOT", "deadline_date": "2024-03-01"}]}
    assert conflicts(ov) == []


def test_remove_that_keeps_one_copy_is_not():
    assert conflicts({"remove": [{"quote_prefix": Q[:60], "agency": "DOT", "keep": 1}]}) == []


def test_only_the_last_set_per_field_counts():
    stale = {"quote_prefix": Q[:60], "agency": "DOT", "fields": {"deadline_date": None}}
    final = {"quote_prefix": Q[:60], "agency": "DOT", "fields": {"deadline_date": "2024-03-01"}}
    assert conflicts({"set": [stale, final]}) == []
    assert len(conflicts({"set": [final, stale]})) == 1


def test_an_add_for_another_agency_does_not_hide_the_conflict():
    ov = {"remove": [{"quote_prefix": Q[:60], "agency": "DOT"}],
          "add": [{"quote": Q, "agency": "DSNY"}]}
    assert len(conflicts(ov)) == 1


def test_cadence_once_against_recurring():
    assert not brf.cadence_ok("annual", "Once")
    assert not brf.cadence_ok("one-time", "Every 1 Year")
    assert brf.cadence_ok("one-time", "Once")
    assert brf.cadence_ok("annual", "Every 6 Months")


def test_cadence_unknown_values_pass():
    assert brf.cadence_ok("annual", None)
    assert brf.cadence_ok(None, "Once")
    assert brf.cadence_ok("as-needed", "Once")
    assert brf.cadence_ok("multiple schedules", "Every 1 Year")
    assert brf.cadence_ok("annual", "whenever convenient")


def test_rejected_match_is_keyed_to_law_quote_and_report():
    o = {"matter_id": "3343761",
         "quote": "No later than December 31, 2011 and no later than December 31 of every year thereafter, the department shall"}
    assert brf.rejected_match(o, "Report on All-Electric School Bus Requirements")
    assert not brf.rejected_match(o, "Report on School Bus Retrofits")
    assert not brf.rejected_match({**o, "matter_id": "1"}, "Report on All-Electric School Bus Requirements")


def test_fiscal_excluded_bill_closes_its_earlier_entries(monkeypatch):
    gold = [{"matter_id": "9", "verdict": "wrong", "date": "2026-09-27", "fields_expected": {"total_expenditure": 0}},
            {"matter_id": "9", "verdict": "excluded", "date": "2026-12-12", "fields_expected": {}},
            {"matter_id": "8", "verdict": "correct", "date": "2026-09-27", "fields_expected": {"total_expenditure": 5}}]

    def fake_load(p, default):
        return gold if p == sg.GOLD_FIS else {"records": []}
    monkeypatch.setattr(sg, "load", fake_load)
    out = sg.score_fiscal()
    assert out["unmatched"] == 1                                   # bill 8 only
    assert [r["type"] for r in out["regressions"]] == ["gold_bill_missing"]
