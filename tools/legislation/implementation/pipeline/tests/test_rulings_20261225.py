"""Dec 25 2026: rulings X-20 (applicant's own filing) and X-21 (exceptions that free a City body) in the Council tables. Run: python3 pipeline/tests/test_rulings_20261225.py"""
import json, os, sys
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import validate_obligations as vo


def stored():
    return [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]


def test_applicant_form():
    t = vo.applicant_form
    assert t("An application for a certification of no harassment shall be in such form and shall contain such information as shall be prescribed by the department.")
    assert t("Each applicant applying for a car wash license or renewal thereof shall file an application in such form and detail as the commissioner shall prescribe")
    assert t("Such request shall be made in the form or manner to be provided or approved by the department.")
    assert not t("Such application shall be in a form and manner as determined by the department of finance and shall be made available, in downloadable format, on such department's website.")
    assert not t("The form and manner of applying for a short-term rental registration shall be established by rules of the administering agency.")
    assert not t("The board of elections shall design and distribute a municipal voter registration application form")


def test_none_stored():
    assert not [o["obligation_id"] for o in stored() if vo.applicant_form(o.get("quote"))]


def test_exceptions_stored():
    rows = stored()
    for mid, words, kind in (("1709613", "freezing temperatures preclude", "power"), ("1889555", "shall not publish or distribute such guide", "duty"),
                             ("5188250", "storage of noncombustible", "power"),
                             ("5188250", "High explosives to be used", "power"), ("5188250", "special effects permit", "power")):
        assert [o for o in rows if str(o["matter_id"]) == mid and words in o["quote"] and o["kind"] == kind], (mid, words)


if __name__ == "__main__":
    fs = [f for n, f in list(globals().items()) if n.startswith("test_")]
    for f in fs:
        f()
    print("%d passed, 0 failed" % len(fs))
