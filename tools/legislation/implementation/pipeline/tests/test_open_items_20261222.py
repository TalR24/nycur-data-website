"""Dec 22 2026 open-items close-out: a law with a blank Legistar enactment
date takes its signing date from the fallback table, and a DORIS report filed
under an amending law is read under the law that created it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_report_filings as brf  # noqa: E402
import fetch_enacted_laws as fel  # noqa: E402
import validate_against_doris as vad  # noqa: E402


def test_blank_enactment_date_takes_the_fallback():
    rec = fel._normalize_record({"matter_id": "4424528", "enactment_date": "", "sponsors": []})
    assert rec["enactment_date"] == "2021-05-13"


def test_fallback_never_overwrites_a_legistar_date():
    rec = fel._normalize_record({"matter_id": "4424528", "enactment_date": "2021-05-14", "sponsors": []})
    assert rec["enactment_date"] == "2021-05-14"


def test_other_laws_untouched():
    rec = fel._normalize_record({"matter_id": "1", "enactment_date": "", "sponsors": []})
    assert rec["enactment_date"] == ""


def test_doris_report_read_under_its_creating_law():
    assert brf.law_of("LL 152/2023", "Annual Report of the Office of Nightlife") == "Local Law 178 of 2017"
    assert brf.law_of("LL 152/2023", "Report on Multi-Agency Response to  Community Hotspots (MARCH)") == "Local Law 220 of 2019"
    assert brf.law_of("LL 152/2023", "Coordinating a United Resolution with Establishments (CURE) Report") == "Local Law 220 of 2019"
    assert brf.law_of("LL 152/2023", "Some untraced report") is None
    assert brf.law_of("LL 152/2023") is None
    assert brf.law_of("LL 12/2023", "anything") == "Local Law 12 of 2023"
    assert vad.law_key("LL 152/2023", "Annual Report of the Office of Nightlife") == (2017, "Local Law 178 of 2017")
    assert vad.law_key("LL 152/2023", "Some untraced report") == (None, None)
    assert vad.law_key("LL 12/2023") == (2023, "Local Law 12 of 2023")


def test_crosscheck_drops_the_amending_law_gap():
    ours = {"laws": [{"law_number_display": "Local Law 152 of 2023"},
                     {"law_number_display": "Local Law 178 of 2017"}],
            "obligations": [{"law_number_display": "Local Law 178 of 2017", "deliverable_type": "report"}]}
    from datetime import date
    mandates = [{"local_law": "LL 152/2023", "name": "Annual Report of the Office of Nightlife"},
                {"local_law": "LL 152/2023", "name": "A report with no traced creating law"}]
    out = brf.law_crosscheck(mandates, ours, date(2026, 12, 22))
    assert out["coverage_gaps"] == []
    assert out["laws_in_both"] == 1
    assert out["mandates_traced"] == 1
