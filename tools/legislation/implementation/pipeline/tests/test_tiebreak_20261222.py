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


def test_exact_frequency_is_recognised():
    assert brf.same_frequency("annual", "Every 1 Year")
    assert brf.same_frequency("semiannual", "Every 6 Months")
    assert brf.same_frequency("quarterly", "Every 3 Months")
    assert not brf.same_frequency("annual", "Every 3 Months")
    assert not brf.same_frequency("one-time", "Once")
    assert not brf.same_frequency("annual", None)


def test_pinned_match_is_keyed_to_law_quote_and_report():
    mid, pre, name = next(iter(brf.PINNED_MATCHES))
    o = {"matter_id": mid, "quote": pre.upper() + " and the rest of the sentence"}
    assert brf.pinned_match(o, name.title())
    assert not brf.pinned_match(o, "some other report")
    assert not brf.pinned_match({**o, "matter_id": "1"}, name)


def test_no_pair_is_both_pinned_and_rejected():
    assert not (brf.PINNED_MATCHES & brf.REJECTED_MATCHES)


def test_twin_adds_stay_separate_in_the_built_data():
    """Two adds that share their first 80 characters and differ afterwards are
    two records (two blind readers, Dec 22 2026)."""
    import json
    from collections import Counter
    root = HERE.parents[2]
    ov = json.loads((root / "pipeline" / "record_overrides.json").read_text())
    sys.path.insert(0, str(root / "pipeline"))
    from extract_obligations import normalize_quote
    rows = json.loads((root / "data" / "obligations.json").read_text())["obligations"]
    rows += json.loads((root / "data" / "powers.json").read_text())["powers"]
    have = Counter((r["matter_id"], r["agency"], normalize_quote(r["quote"])[:80]) for r in rows)
    checked = 0
    for mid, m in ov.items():
        groups = {}
        for e in m.get("add", []):
            groups.setdefault((e.get("agency"), normalize_quote(e.get("quote", ""))[:80]), set()).add(
                normalize_quote(e["quote"]))
        for (agency, pre), quotes in groups.items():
            distinct = [q for q in quotes
                        if not any(o != q and o.startswith(q) for o in quotes)]
            if len(distinct) > 1:
                checked += 1
                assert have[(mid, agency, pre)] >= len(distinct), (mid, agency, pre)
    assert checked >= 7


def test_a_report_can_also_be_read_under_a_later_listed_law():
    for name, laws in brf.ALSO_UNDER.items():
        assert name == " ".join(name.lower().split())
        assert all(l.startswith("Local Law ") for l in laws)


def test_cadence_mismatch_needs_a_near_full_name_match():
    assert 0.75 < brf._MISMATCH_MIN_SCORE <= 1.0
    assert not brf.cadence_ok("annual", "Once")


def test_no_one_time_report_is_held_by_a_recurring_duty_on_a_weak_match():
    """A second blind sample (Dec 22 2026) found one-time plans held by
    recurring contents clauses at scores of 0.5 or less."""
    import json
    root = HERE.parents[2]
    f = json.loads((root / "data" / "report_filings.json").read_text())["filings"]
    obs = {o["obligation_id"]: o for o in json.loads((root / "data" / "obligations.json").read_text())["obligations"]}
    bad = [i for i, v in f.items() if v.get("doris_name") and i in obs
           and not brf.cadence_ok(obs[i].get("recurrence"), v.get("frequency"))
           and (v.get("match_confidence") or 0) < brf._MISMATCH_MIN_SCORE
           and not any(brf.pinned_match(obs[i], v.get("doris_name")) for _ in (0,))]
    assert not bad, bad[:5]

