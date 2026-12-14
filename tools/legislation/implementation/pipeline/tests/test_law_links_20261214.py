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
    # wider forms (audit Dec 14 2026)
    assert section_key("N.Y.C. Charter § 2204(b)") == ("charter", "2204")
    assert section_key("New York City Charter § 1133(d)") == ("charter", "1133")
    assert section_key("Section 2 (amending NYC Admin. Code § 3-131(a))") == ("admin-code", "3-131")
    assert section_key("Section 1, § 1133(d)(1) of the New York City Charter") == ("charter", "1133")
    assert section_key("§ 20-t of the New York City Charter") == ("charter", "20-t")
    # never linked: other codes, a bare Charter (could be the State's), the local law itself
    assert section_key("NYC Building Code § 1607.2") is None
    assert section_key("NYC Fire Code § FC 105.6") is None
    assert section_key("Charter § 2203") is None
    assert section_key("§ 2(a) of the local law") is None


def test_js_uses_same_patterns():
    import build_law_links as bl
    js = JS.read_text(encoding="utf-8")
    for pat in (bl.CITE.pattern, bl.CITE_AFTER.pattern):
        assert "/" + pat + "/;" in js, "assets/law-links.js and build_law_links.py must share the citation patterns"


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


def test_rebuild_keeps_built_at_and_survives_bad_data(tmp_path, monkeypatch):
    """A no-change run leaves the file byte-identical; unreadable tracker data keeps the last file."""
    import build_law_links as bl
    out = tmp_path / "law_links.json"
    out.write_text((DATA / "law_links.json").read_text(encoding="utf-8"), encoding="utf-8")
    before = out.read_text(encoding="utf-8")
    known = json.loads(before)
    fake_index = {"admin-code": set(known["sections"]["admin-code"]) | {f"x-{i}" for i in range(200)},
                  "charter": set(known["sections"]["charter"]) | {f"y-{i}" for i in range(200)}}
    for n in known["not_in_reader"]:
        fake_index[n.split("/")[0]].discard(n.split("/")[1])
    monkeypatch.setattr(bl, "OUT", out)
    monkeypatch.setattr(bl, "load_index", lambda fn, d: [{"citation": "§ " + n}
                                                          for n in fake_index["admin-code" if fn.startswith("admin") else "charter"]])
    monkeypatch.setattr(sys, "argv", ["build_law_links.py"])
    assert bl.main() == 0
    assert out.read_text(encoding="utf-8") == before, "a run with nothing new must not rewrite built_at"
    monkeypatch.setattr(bl, "DATA", tmp_path / "missing")   # obligations.json unreadable
    assert bl.main() == 0
    assert out.read_text(encoding="utf-8") == before
    monkeypatch.setattr(bl, "cited_keys", lambda: (set(), 0, 0))   # readable but empty tracker data
    assert bl.main() == 0
    assert out.read_text(encoding="utf-8") == before
