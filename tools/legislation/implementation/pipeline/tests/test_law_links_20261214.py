"""Law Reader citation links (Dec 14 2026): the parsing rule and the committed law_links.json.

The pages link "NYC Admin. Code § 21-955(j)" to law.beta.nyc/admin-code/sections/21-955
only when data/law_links.json lists the section. This pins the citation rule (shared by
build_law_links.py, build_static_snapshots.py and assets/law-links.js) and checks the file
covers what the trackers cite, so a broken build never ships a half-empty link list.
"""
import json
import re
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPE))
from build_law_links import section_key  # noqa: E402

DATA = PIPE.parent / "data"
JS = PIPE.parents[1] / "assets" / "law-links.js"


def test_section_key_rule():
    assert section_key("NYC Admin. Code § 21-955(j)") == ("admin-code", "21-955")
    assert section_key("NYC Admin. Code § 3-181.1(b)(1)") == ("admin-code", "3-181.1")
    assert section_key("NYC Admin. Code § 26-860") == ("admin-code", "26-860")
    assert section_key("NYC Charter § 2204(c)(1)") == ("charter", "2204")
    assert section_key("NYC Charter § 3-601(b)") == ("charter", "3-601")
    assert section_key("Section 23 of the local law") is None
    assert section_key("") is None and section_key(None) is None


def test_js_uses_same_pattern():
    py = r"^NYC (Admin\. Code|Charter) §\s*([0-9][0-9A-Za-z.\-]*?)(?=\(|\s|$|,|;)"
    assert py in JS.read_text(encoding="utf-8"), "assets/law-links.js and build_law_links.py must share the citation pattern"


def test_links_file_covers_citations():
    d = json.loads((DATA / "law_links.json").read_text(encoding="utf-8"))
    known = {(b, n) for b, ns in d["sections"].items() for n in ns}
    assert d["base_url"] == "https://law.beta.nyc"
    assert all(re.match(r"^[0-9a-z][0-9a-z.\-]*$", n) for _, n in known)
    cited = set()
    for name in ("obligations", "powers"):
        for r in json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))[name]:
            k = section_key(r.get("citation"))
            if k:
                cited.add(k)
    covered = len(cited & known) / len(cited)
    # 98.5% on Dec 14 2026; a drop means a truncated index or a changed citation format
    assert covered >= 0.95, f"only {covered:.1%} of cited sections link to Law Reader"
