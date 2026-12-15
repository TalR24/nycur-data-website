"""Payroll on agency profiles (audit, Dec 14 2026).

The City published every FY2026 payroll row with a blank agency_name, so no profile had FY2026 payroll
while the footnote said "latest FY 2026"; and 20 budgeted agencies showed no payroll because their
payroll spelling matched nothing. Socrata is mocked.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEG = HERE.parents[1]
sys.path.insert(0, str(LEG / "pipeline"))
sys.path.insert(0, str(LEG.parents[1] / "pipeline"))

import build_agency_profiles as b  # noqa: E402

OV = b.load_overrides()


def _fake(rows_by_fy, names):
    def page(ds, params, page_limit=50000):
        sel = params["$select"]
        if sel.startswith("fiscal_year, count"):
            return [{"fiscal_year": fy, "n": "1"} for fy in rows_by_fy]
        if sel.startswith("fiscal_year, payroll_number"):
            return names
        fy = params["$where"].split("'")[1]
        return rows_by_fy[fy]
    return page


def _row(code, name, n, rg=100.0):
    r = {"payroll_number": code, "n": str(n), "rg": str(rg), "ot": "0"}
    if name:
        r["agency_name"] = name
    return r


NAMES = [{"fiscal_year": "2025", "payroll_number": "136", "agency_name": "LANDMARKS PRESERVATION COMM", "n": "5"},
         {"fiscal_year": "2025", "payroll_number": "21", "agency_name": "TAX COMMISSION", "n": "50"}]


def test_blank_names_are_filled_from_the_payroll_code(monkeypatch):
    monkeypatch.setattr(b, "socrata_page", _fake({"2025": [_row("136", "LANDMARKS PRESERVATION COMM", 80)],
                                                  "2026": [_row("136", None, 82)]}, NAMES))
    p = b.fetch_payroll(OV)
    assert [y["fy"] for y in p["payroll_by_canon"]["LPC"]] == [2026, 2025]
    assert p["payroll_by_canon"]["LPC"][0]["employees"] == 82 and p["matched_fys"][0] == "2026"


def test_an_unmatched_year_is_not_reported_as_latest(monkeypatch, capsys):
    monkeypatch.setattr(b, "socrata_page", _fake({"2025": [_row("136", "LANDMARKS PRESERVATION COMM", 80)],
                                                  "2026": [_row("999", None, 80)]}, NAMES))
    p = b.fetch_payroll(OV)
    assert p["matched_fys"][0] == "2025" and "::warning::payroll FY2026" in capsys.readouterr().out


def test_payroll_spellings_reach_their_agency():
    want = {"TAX COMMISSION": "OATA", "DISTRICT ATTORNEY RICHMOND COU": "Staten Island District Attorney's Office",
            "QUEENS COMMUNITY BOARD #14": "CB", "STATEN ISLAND COMMUNITY BD #2": "CB",
            "PUBLIC ADMINISTRATOR-KINGS": "KCPA", "CULTURAL AFFAIRS": "DCLA"}
    assert {k: b.resolve_payroll(k, OV) for k in want} == want
    bad = [k for k, v in b.PAYROLL_NAMES.items() if not b.resolve(v, OV)[0]]
    assert not bad, f"targets that resolve to no agency: {bad}"
