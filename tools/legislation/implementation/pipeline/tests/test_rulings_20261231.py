"""Dec 31 2026 (Tal): X-20 covers every paper a private party files, gives, posts or keeps on a body's form. Run: python3 pipeline/tests/test_rulings_20261231.py"""
import json, os, sys
from pathlib import Path
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy")
P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
import quote_act
import validate_obligations as vo


def listed(q, who="the department"):
    return vo.private_form({"quote": q, "actor_raw": who})


def test_listed_for_a_reader():
    for q, who in (("a notice, in a form promulgated or approved by the department of health, about bedbugs", "the department of health"),
                   ("a delivery service must provide, in a form and manner designated by the department, a notice of layoff", "the department"),
                   ("Each licensee shall maintain a log in an electronic format to be designated by the commissioner.", "the commissioner"),
                   ("in a format as prescribed in the rules of the department", "the department"),
                   ("shall be submitted electronically in such form and manner as the mayor may determine", "the mayor"),
                   # the body is named before the form, only as the one who receives the paper
                   ("such owner shall submit to the department, in a form and manner determined by the department, a certification", "the department"),
                   ("An owner shall notify the department in a manner prescribed by the department", "the department"),
                   ("An application submitted to the department in a form prescribed by the department shall include the name of the owner", "the department"),
                   ("An owner shall file with the department a report in such form as the department prescribes", "the department"),
                   ("such report shall include, in a form and manner acceptable to the department, documentation showing such reason", "the department"),
                   ("An owner shall file with the department a plan in a form approved, or prescribed, by the department", "the department"),
                   ("The information shall be submitted electronically to the administering agency in a form and manner to be determined by the administering agency.", "the administering agency")):
        assert listed(q, who), q


def test_not_listed():
    for q, who in (("The department shall provide a notice in a form and manner determined by the department", "the department"),
                   ("The commissioner shall prescribe the form in which an owner may apply", "the commissioner"),
                   ("Upon request by the owner, the department shall inspect the premises in a manner prescribed by the commissioner", "the department"),
                   ("The department shall submit to the mayor a report in the form required by law", "the department"),
                   ("The department shall post a report on its website", "the department")):
        assert not listed(q, who), q


def test_every_stored_one_was_read():
    ok = set(json.loads((P.parent / "data" / "private_form_ok.json").read_text())["keys"])
    rows = [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]
    found = {quote_act.settled_key(o) for o in rows if vo.private_form(o)}
    assert found, "the check lists nothing"
    # a new law's sentence waits in the validator's soft list, so only the share is held here
    assert len(found - ok) <= 10, len(found - ok)


def test_removed():
    ov = json.loads((P / "record_overrides.json").read_text())
    gone = {(m, quote_act.alnum(e["quote_prefix"]), e["agency"]) for m, v in ov.items() for e in v.get("remove", []) if "X-20 widened" in e.get("source", "")}
    assert len(gone) >= 71, len(gone)
    rows = [o for f in ("obligations", "powers") for o in json.loads((P.parent / "data" / (f + ".json")).read_text())[f]]
    assert not gone & {(str(o["matter_id"]), quote_act.alnum(o["quote"]), o["agency"]) for o in rows}


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)
