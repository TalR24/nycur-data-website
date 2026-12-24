"""Dec 24 2026: contract terms (X-17) stay out of the Council tables, and every excluded record is logged (L-03). Run: python3 pipeline/tests/test_transfers_20261224.py"""
import json, os, sys, tempfile
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import extract_obligations as eo
import validate_obligations as vo


def test_log_accumulates():
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "l.json"
        a = {"matter_id": "1", "rule": "private_party", "agency": None, "quote": "x"}
        assert eo.log_left_out([a], f) == 1
        assert eo.log_left_out([a], f) == 1          # the same exclusion is not counted twice
        assert eo.log_left_out([], f) == 1           # a build that leaves nothing out keeps the history
        assert eo.log_left_out([{**a, "quote": "y"}], f) == 2
        assert all(r["first_left_out"] for r in json.loads(f.read_text()))


def test_contract_terms():
    t = vo.contract_term
    assert t("Every shelter contract shall require the shelter operator to ensure that all covered guards receive training")
    assert t("All installment agreements executed on or after March first, two thousand fifteen shall include a conspicuous statement")
    assert not t("All agency contracts involving city contracted vehicles shall contain the requirements of this section")
    assert not t("All city bids or contracts for the construction of a city road shall include a provision stating")
    assert not t("The commissioner shall include in each contract a provision requiring training")


def test_none_stored():
    d = json.loads((P.parent / "data" / "obligations.json").read_text())["obligations"]
    assert not [o["obligation_id"] for o in d if vo.contract_term(o.get("quote"))]


if __name__ == "__main__":
    fs = [f for n, f in list(globals().items()) if n.startswith("test_")]
    for f in fs:
        f()
    print("%d passed, 0 failed" % len(fs))
