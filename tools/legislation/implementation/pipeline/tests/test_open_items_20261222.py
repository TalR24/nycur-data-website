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
    site_safety = "Report on Implementation of Section 3321 of the Building Code (Regarding Site Safety Training)"
    assert brf.law_of("LL 10/2020, LL 219/2019, LL 196/2017", site_safety) == "Local Law 196 of 2017"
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


def test_law_whose_last_duty_was_removed_is_named():
    """Jan 2 2027: a Dec 31 removal left a DORIS law with no duty and nothing said so until the monthly refresh."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "pipeline" / "tests"))
    import test_site_freshness as fresh
    a, b = "Local Law 1 of 2020", "Local Law 2 of 2020"
    from datetime import date
    duties = [{"law_number_display": k, "deliverable_type": "report"} for k in (a, b)]
    ours = {"laws": [{"law_number_display": k} for k in (a, b)], "obligations": duties}
    lc = brf.law_crosscheck([{"local_law": "LL 1/2020", "name": "x"}, {"local_law": "LL 2/2020", "name": "y"}], ours, date(2027, 1, 2))
    assert lc["laws_checked"] == [a, b]
    assert fresh.doris_laws_without_duty(lc, duties) == []
    assert fresh.doris_laws_without_duty(lc, duties[:1]) == [b]
    assert fresh.doris_laws_without_duty({}, []) == []


def test_site_safety_report_goes_to_the_commissioners_duty_only():
    import json
    name = "Report on Implementation of Section 3321 of the Building Code (Regarding Site Safety Training)"
    rows = json.loads((Path(brf.__file__).resolve().parents[1] / "data" / "obligations.json").read_text())["obligations"]
    duty = {o["obligation_id"]: o for o in rows if str(o["matter_id"]) == "2939936"}
    assert brf._keyed(duty["2939936-07"], name, brf.REJECTED_MATCHES)
    assert not brf._keyed(duty["2939936-10"], name, brf.REJECTED_MATCHES)
