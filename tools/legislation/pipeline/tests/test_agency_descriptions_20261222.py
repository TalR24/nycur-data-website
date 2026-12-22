"""Agency descriptions are site copy: no em dashes, semicolons or double
hyphens (Dec 22 2026: 14 of 61 broke the rule)."""
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data"


def _bad(text):
    return any(mark in (text or "") for mark in ("\u2014", ";", "--"))


def test_gov_bodies_descriptions():
    bodies = json.loads((DATA / "gov_bodies.json").read_text())["agencies"]
    assert [a["id"] for a in bodies if _bad(a.get("desc"))] == []


def test_agency_profile_descriptions():
    data = json.loads((DATA / "agencies.json").read_text())
    agencies = data["agencies"] if isinstance(data, dict) else data
    agencies = list(agencies.values()) if isinstance(agencies, dict) else agencies
    assert [a["id"] for a in agencies if _bad(a.get("description"))] == []
