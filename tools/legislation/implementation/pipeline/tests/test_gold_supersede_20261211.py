"""Gold grows by appending (Dec 11 2026, cross-tracker ledger L-02): a later
entry for the same bill and field (fiscal) or the identical quote (duties)
supersedes an earlier one; same-day entries and merely similar quotes both
still count; an "excluded" fiscal verdict fails when the bill comes back."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "quality"))
import score_gold as sg  # noqa: E402


def _fake(monkeypatch, files):
    monkeypatch.setattr(sg, "load", lambda p, default: files.get(Path(p).name, default))


def test_fiscal_later_entry_supersedes(monkeypatch):
    _fake(monkeypatch, {
        "gold_fiscal.json": [
            {"matter_id": "1", "fields_expected": {"total_revenue": 45}, "verdict": "correct", "date": "2026-09-27"},
            {"matter_id": "1", "fields_expected": {"total_revenue": 20}, "verdict": "correct", "date": "2026-12-11"}],
        "fiscal_impacts.json": {"records": [{"matter_id": "1", "total_revenue": 20}]}})
    assert sg.score_fiscal()["regressions"] == []


def test_fiscal_same_day_conflict_stays_visible(monkeypatch):
    _fake(monkeypatch, {
        "gold_fiscal.json": [
            {"matter_id": "1", "fields_expected": {"total_revenue": 45}, "verdict": "correct", "date": "2026-12-11"},
            {"matter_id": "1", "fields_expected": {"total_revenue": 20}, "verdict": "correct", "date": "2026-12-11"}],
        "fiscal_impacts.json": {"records": [{"matter_id": "1", "total_revenue": 20}]}})
    assert len(sg.score_fiscal()["regressions"]) == 1


def test_fiscal_excluded_bill_must_stay_out(monkeypatch):
    _fake(monkeypatch, {
        "gold_fiscal.json": [{"matter_id": "1", "fields_expected": {}, "verdict": "excluded", "date": "2026-12-11"}],
        "fiscal_impacts.json": {"records": [{"matter_id": "1"}]}})
    assert sg.score_fiscal()["regressions"][0]["type"] == "gold_excluded_bill_present"


def test_duties_similar_quotes_do_not_supersede(monkeypatch):
    base = "If the responsible agency identifies, based on a review of available data, that a program rent benefit may be transferred pursuant to subdivision 4-a of section "
    _fake(monkeypatch, {
        "gold_obligations.json": [
            {"matter_id": "1", "quote": base + "467-b, the agency shall send a notice.", "verdict": "correct", "date": "2026-09-27"},
            {"matter_id": "1", "quote": base + "467-c, the agency shall send a notice.", "verdict": "correct", "date": "2026-12-11"}],
        "obligations.json": {"obligations": []}, "powers.json": {"powers": []}, "record_overrides.json": {}})
    assert len(sg.score_obligations()["regressions"]) == 2


def test_duties_later_not_a_real_duty_supersedes(monkeypatch):
    q = "Any vacancy shall be filled in the same manner as the original appointment."
    _fake(monkeypatch, {
        "gold_obligations.json": [
            {"matter_id": "1", "quote": q, "verdict": "correct", "date": "2026-09-27"},
            {"matter_id": "1", "quote": q, "verdict": "not_a_real_duty", "date": "2026-12-11"}],
        "obligations.json": {"obligations": []}, "powers.json": {"powers": []}, "record_overrides.json": {}})
    assert sg.score_obligations()["regressions"] == []
