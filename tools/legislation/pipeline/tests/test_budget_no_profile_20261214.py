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


# The City budget lines that were unmatched on Dec 14 2026 (coverage.budget_unmatched before the fix).
DEC14_LINES = [
 {
  "agency_number": "098",
  "agency_name": "MISCELLANEOUS",
  "adopted_total": 62912082758.0
 },
 {
  "agency_number": "095",
  "agency_name": "PENSION CONTRIBUTIONS",
  "adopted_total": 39286915822.0
 },
 {
  "agency_number": "98",
  "agency_name": "MISCELLANEOUS",
  "adopted_total": 28939337868.0
 },
 {
  "agency_number": "95",
  "agency_name": "PENSION CONTRIBUTIONS",
  "adopted_total": 19450235822.0
 },
 {
  "agency_number": "099",
  "agency_name": "DEBT SERVICE",
  "adopted_total": 18676447993.0
 },
 {
  "agency_number": "99",
  "agency_name": "DEBT SERVICE",
  "adopted_total": 3777478434.0
 },
 {
  "agency_number": "127",
  "agency_name": "FINANCIAL INFORMATION SERVICE AGENCY",
  "adopted_total": 705661651.0
 },
 {
  "agency_number": "906",
  "agency_name": "OFFICE OF PROSECUTION SPEC NARCO",
  "adopted_total": 175616390.0
 },
 {
  "agency_number": "213",
  "agency_name": "OFFICE OF RACIAL EQUITY",
  "adopted_total": 27536742.0
 },
 {
  "agency_number": "941",
  "agency_name": "PUBLIC ADMINISTRATOR-NEW YORK COUNTY",
  "adopted_total": 7611195.0
 },
 {
  "agency_number": "943",
  "agency_name": "PUBLIC ADMINISTRATOR-KINGS COUNTY",
  "adopted_total": 6222442.0
 },
 {
  "agency_number": "942",
  "agency_name": "PUBLIC ADMINISTRATOR-BRONX COUNTY",
  "adopted_total": 4934333.0
 },
 {
  "agency_number": "944",
  "agency_name": "PUBLIC ADMINISTRATOR- QUEENS COUNTY",
  "adopted_total": 4130781.0
 },
 {
  "agency_number": "945",
  "agency_name": "PUBLIC ADMINISTRATOR-RICHMOND COUNTY",
  "adopted_total": 3821619.0
 },
 {
  "agency_number": "058",
  "agency_name": "OFFICE OF COMMUNITY SAFETY",
  "adopted_total": 3078000.0
 },
 {
  "agency_number": "130",
  "agency_name": "DEPARTMENT OF JUVENILE JUSTICE",
  "adopted_total": 0.0
 },
 {
  "agency_number": "094",
  "agency_name": "DEPARTMENT OF EMPLOYMENT",
  "adopted_total": 0.0
 },
 {
  "agency_number": "817",
  "agency_name": "DEPARTMENT OF MENTAL HEALTH",
  "adopted_total": 0.0
 },
 {
  "agency_number": "94",
  "agency_name": "DEPARTMENT OF EMPLOYMENT",
  "adopted_total": 0.0
 }
]


def test_no_profile_lines_helper():
    lines = {"941": {"canon": "PA-NY", "agency_name": "PUBLIC ADMINISTRATOR-NEW YORK COUNTY", "total": 7611195.004},
             "841": {"canon": "DOT", "agency_name": "DEPARTMENT OF TRANSPORTATION", "total": 1.0}}
    out = b.no_profile_lines(lines, {"DOT"}, "agency_number", "adopted_total")
    assert out == [{"agency_number": "941", "agency_name": "PUBLIC ADMINISTRATOR-NEW YORK COUNTY",
                    "adopted_total": 7611195.0, "matched_to": "PA-NY", "note": "matched agency has no profile page"}]
    assert b.no_profile_lines(lines, {"DOT", "PA-NY"}, "agency_number", "adopted_total") == []


def test_main_keeps_every_budget_line_visible(monkeypatch, tmp_path):
    """Run the real main() with only Socrata mocked: today's unmatched budget lines are replayed as
    the FY2027 adopted budget, every other dataset answers empty. Every line must come out either
    attached to a profiled agency or listed in coverage.budget_unmatched (audit round 3: a test of
    the helper alone passed with either call in main() removed)."""
    lines = DEC14_LINES
    budget_id = b.DATASETS["budget"]["id"]

    def fake_page(ds, params):
        if ds != budget_id:
            return []
        if "agency" not in params.get("$group", "x"):
            return [{"fiscal_year": "2027", "publication_date": "20260630", "n": "1"}]
        return [{"agency_number": l["agency_number"], "agency_name": l["agency_name"],
                 "adopted": str(l["adopted_total"])} for l in lines]

    monkeypatch.setattr(b, "socrata_page", fake_page)
    monkeypatch.setattr(b, "OUT_PATH", tmp_path / "agencies.json")
    monkeypatch.setattr(sys, "argv", ["build_agency_profiles.py"])
    b.main()
    out = json.loads((tmp_path / "agencies.json").read_text(encoding="utf-8"))
    listed = {l["agency_number"]: l for l in out["coverage"]["budget_unmatched"]}
    attached = {a["id"]: a["budget"] for a in out["agencies"] if a["budget"]}
    for l in lines:
        canon = b.resolve(l["agency_number"], b.load_overrides(), [l["agency_name"]])[0]
        assert l["agency_number"] in listed or (canon and b.slug(canon) in attached), f"budget line {l} vanished"
    # every agency with an adopted budget has a profile since Dec 14 2026 (Tal), so the five public
    # administrators and the Special Narcotics Prosecutor attach to their own pages
    for code in ("906", "941", "942", "943", "944", "945"):
        canon = b.resolve(code, b.load_overrides(), [next(l["agency_name"] for l in lines if l["agency_number"] == code)])[0]
        assert code not in listed and b.slug(canon) in attached, code
    assert not any(l.get("matched_to") and b.slug(l["matched_to"]) in attached for l in listed.values()), \
        "a line listed as no-profile also has a profile"
