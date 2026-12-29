"""Dec 29 2026 random audit: reprinted records carry no date, and the audited laws hold the corrected records. Run: python3 pipeline/tests/test_random_audit_20261229.py"""
import json, os, sys
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import extract_obligations as eo

ROWS = [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]


def test_rule():
    rows = [{"restated": True, "deadline_date": "2020-01-01"}, {"deadline_date": "2020-01-01"}]
    assert eo.clear_reprint_dates(rows) == 1
    assert [r["deadline_date"] for r in rows] == [None, "2020-01-01"]


def test_no_reprint_has_a_date():
    assert not [o["obligation_id"] for o in ROWS if o.get("restated") and o.get("deadline_date")]


def test_audited_laws():
    law = lambda m: [o for o in ROWS if o["matter_id"] == m]
    assert sum(o.get("deadline_date") == "2026-09-30" for o in law("7696073")) == 3
    assert {"SBS", "DCP", "DEP", "DPR", "HPD"} <= {o["agency"] for o in law("1946641") if "advisory board." in o["action_summary"]}
    assert not [o for o in law("7732584") if o["quote"].startswith("Nothing in this section")]
    assert len([o for o in law("3830901") if "cooperation" in o["quote"]]) == 2
    assert {o["agency"] for o in law("5698213") if "21-991" in o["citation"]} == {"DCAS", "NYCPS"}


if __name__ == "__main__":
    n = [f() for k, f in list(globals().items()) if k.startswith("test_")]
    print(f"{len(n)} passed, 0 failed")
