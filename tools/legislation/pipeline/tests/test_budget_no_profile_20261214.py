"""Budget lines must never vanish from the Agencies data (audit Dec 14 2026).

A City budget line either attaches to an agency with a profile, or is listed in
coverage.budget_unmatched. When the crosswalk learned the budget spellings of five public
administrators and the Special Narcotics Prosecutor, those $202.3M of lines matched agencies with
no profile and would have left the unmatched list while showing on no page. Runs on the committed
data with Socrata mocked; no network.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEG = HERE.parents[1]
sys.path.insert(0, str(LEG / "pipeline"))
sys.path.insert(0, str(LEG.parents[1] / "pipeline"))

import build_agency_profiles as b  # noqa: E402


def test_no_profile_lines_helper():
    lines = {"941": {"canon": "PA-NY", "agency_name": "PUBLIC ADMINISTRATOR-NEW YORK COUNTY", "total": 7611195.004},
             "841": {"canon": "DOT", "agency_name": "DEPARTMENT OF TRANSPORTATION", "total": 1.0}}
    out = b.no_profile_lines(lines, {"DOT"}, "agency_number", "adopted_total")
    assert out == [{"agency_number": "941", "agency_name": "PUBLIC ADMINISTRATOR-NEW YORK COUNTY",
                    "adopted_total": 7611195.0, "matched_to": "PA-NY", "note": "matched agency has no profile page"}]
    assert b.no_profile_lines(lines, {"DOT", "PA-NY"}, "agency_number", "adopted_total") == []


def test_every_committed_unmatched_line_stays_visible(monkeypatch):
    """Replay today's unmatched budget lines through fetch_budget with the current crosswalk: each
    one is still unmatched, attached to a profiled agency, or listed by no_profile_lines."""
    data = json.loads((LEG / "data" / "agencies.json").read_text(encoding="utf-8"))
    lines = data["coverage"]["budget_unmatched"]
    profiled_ids = {a["id"] for a in data["agencies"]}

    def fake_page(ds, params):
        if "$group" in params and "publication_date" in params["$group"] and "agency" not in params["$group"]:
            return [{"fiscal_year": "2027", "publication_date": "20260630", "n": "1"}]
        return [{"agency_number": l["agency_number"], "agency_name": l["agency_name"],
                 "adopted": str(l["adopted_total"])} for l in lines]

    monkeypatch.setattr(b, "socrata_page", fake_page)
    budget = b.fetch_budget(b.load_overrides())
    profiled = {c for c in budget["budget_by_canon"] if b.slug(c) in profiled_ids}
    listed = budget["unmatched"] + b.no_profile_lines(budget["matched_lines"], profiled, "agency_number", "adopted_total")
    attached = sum(v["total"] for v in budget["matched_lines"].values() if v["canon"] in profiled)
    total_in = round(sum(l["adopted_total"] for l in lines) * 1, 2)
    assert round(attached + sum(l["adopted_total"] for l in listed), 0) == round(total_in, 0), "a budget line vanished"
    assert {l["agency_number"] for l in listed} | {c for c, v in budget["matched_lines"].items() if v["canon"] in profiled} \
        == {l["agency_number"] for l in lines}
