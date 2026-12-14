"""The committed agency crosswalk must be exactly what build_agency_crosswalk.py builds (Dec 14 2026).

On Sep 27 2026 four bodies (Citywide, Borough Presidents, Gambling Control Commission,
Department of Coastal Protection), eleven variants and NYCC's public_body flag were
added to data/agency_crosswalk.json by hand, so any rebuild would have dropped them.
They now live in the builder. This test rebuilds into a temp file and compares the
parsed result, so a hand edit to the JSON fails here until it is moved into the builder.
"""
import importlib
import json
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPE))


def test_builder_reproduces_committed_crosswalk(tmp_path, capsys):
    bac = importlib.import_module("build_agency_crosswalk")
    bac.OUT_JSON = tmp_path / "agency_crosswalk.json"
    bac.main()
    built = json.loads(bac.OUT_JSON.read_text())
    committed = json.loads((PIPE.parent / "data" / "agency_crosswalk.json").read_text())
    assert built["lookup"] == committed["lookup"], "lookup differs: edit the builder, not the JSON"
    assert built["agencies"] == committed["agencies"], "agencies differ: edit the builder, not the JSON"


def test_civic_dictionary_spellings_resolve():
    sys.path.insert(0, str(PIPE.parents[3] / "pipeline"))
    from agency_canon import canonicalize
    assert canonicalize("Borough President - Manhattan")[0] == "Office of the Borough President of Manhattan"
    assert canonicalize("District Attorney -Kings County")[0] == "Brooklyn District Attorney's Office"
    assert canonicalize("Department of Juvenile Justice")[0] == "ACS"
    assert canonicalize("Office of the Comptroller")[0] == "Comptroller"
    assert canonicalize("Debt Service")[0] is None  # a budget line, never an agency
    # City budget dataset spellings that were unmatched on the Agencies page
    assert canonicalize("PUBLIC ADMINISTRATOR- QUEENS COUNTY")[0] == "Public Administrator of Queens County"
    assert canonicalize("OFFICE OF PROSECUTION SPEC NARCO")[0] == "Office of the Special Narcotics Prosecutor"
