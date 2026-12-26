"""Dec 25 2026, second backlog pass: sibling swap in the scorer (B19), later-section provisos in effective dates (B229), appointers (B121)."""
import datetime as dt, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "quality")]
import score_gold as S

Q = "the applicable retirement system shall adopt rules to administer this benefit"
item = lambda g, ag: {"gold_id": g, "quote": Q, "status": "real", "source": {}, "expected_fields": {"agency": ag}}
rec = lambda i, ag: {"obligation_id": i, "agency": ag, "agency_full": ag, "kind": "duty", "quote": Q}


def test_siblings_swap_to_their_own_agency():
    a, b = item("g1", "TRS"), item("g2", "NYCERS")
    out = S.swap_siblings([[rec("r1", "NYCERS"), a], [rec("r2", "TRS"), b]])
    assert [p[1]["gold_id"] for p in out] == ["g2", "g1"]


def test_a_wrong_agency_is_never_credited():
    a, b = item("g1", "TRS"), item("g2", "NYCERS")
    out = S.swap_siblings([[rec("r1", "TRS"), a], [rec("r2", "MTA"), b]])
    assert [p[1]["gold_id"] for p in out] == ["g1", "g2"]


import effective_date as D
import extract_duties as E


def dates(clause, signed):
    r = D.parse_effective(clause, signed)
    return r["effective_date"], sorted(z["effective_date"] for z in r.get("section_dates") or [])


def test_law_starts_at_signing_when_only_named_sections_wait():
    law, secs = dates("This act shall take effect immediately provided that sections one and two of this act shall take effect three years after it shall have become a law.", "2013-10-21")
    assert law == "2013-10-21" and secs == ["2016-10-21"], (law, secs)


def test_fixed_date_for_one_section():
    law, secs = dates("This act shall take effect immediately, provided that the provisions of section four of this act shall take effect January 1, 2013.", "2012-08-01")
    assert law == "2012-08-01" and secs == ["2013-01-01"], (law, secs)


def test_lettered_sections_keep_their_own_days():
    law, secs = dates("This act shall take effect immediately, provided, however: (a) Sections one of this act shall take effect on the one hundred eightieth day after it shall have become a law. "
                      "(b) Sections one-a, two and three of this act shall take effect on the sixtieth day after it shall have become a law.", "2019-08-12")
    assert law == "2019-08-12" and "2020-02-08" in secs and "2019-10-11" in secs, (law, secs)


CHAPTER = """§ 3. Section 4 of a chapter of the laws of 2025 amending the social services law relating to a register is amended to read as follows:

§ 4. This act shall take effect immediately; provided, however, that
[section] {{sections}} one {{and two}} of this act shall take effect on the one hundred eightieth day after it shall have become a law.

§ 4. This act shall take effect immediately; provided however, that sections %s of this act shall take effect on the same date and in the same manner as a chapter of the laws of 2025"""


def test_partial_chapter_clause_needs_the_same_sections():
    ref = {"year": 2025, "chapter": 700, "signed_date": "2025-12-19"}
    assert D._amended_partial_date(CHAPTER % "one and two", ref) == "2026-06-17"
    assert D._amended_partial_date(CHAPTER % "one and three", ref) is None


def body(agency, unit, actor, citation="Public Authorities Law § 1500", jurisdiction="local"):
    o = {"agency": agency, "agency_unit": unit, "actor_raw": actor, "citation": citation, "jurisdiction": jurisdiction}
    return E.local_bodies(o), o


def test_a_named_body_is_its_own_agency():
    h, o = body("Cities", "City of Buffalo Parking Authority", "The authority")
    assert h == "unit_is_body" and o["agency"] == "City of Buffalo Parking Authority" and o["agency_unit"] is None
    assert body("Cities", "City of Yonkers Industrial Development Agency", "the mayor of the city of Yonkers")[0] is None
    assert body("Cities", "City of Buffalo", "the common council")[0] is None


def test_tax_department_is_not_a_town():
    h, o = body("Municipalities (all)", None, "the commissioner or the department", "Tax Law § 1138")
    assert h == "tax_department" and o["agency"] == "DTF"
    assert body("Counties", None, "the commissioner", "Social Services Law § 131")[0] is None
    assert body("Counties", None, "the county commissioner of finance", "Tax Law § 1138")[0] is None


def test_city_of_one_million():
    assert body("Cities", "City of One Million", "any city of one million or more")[1]["agency"] == "New York City"
    assert body("Cities", None, "any municipal corporation outside of a city with a population of one million")[0] is None


def test_district_attorneys_and_units():
    assert body("Counties", "District attorney", "the district attorney")[1]["agency"] == "District Attorneys"
    assert body("Counties", None, "the assistant to the district attorney")[0] is None
    assert body("Municipalities (all)", "City of Auburn; City of Buffalo; City of Rome; City of Troy; City of Utica", "the city")[1]["agency_unit"] is None
    assert body("Middletown Parking Authority", None, "the authority", jurisdiction="state")[1]["jurisdiction"] == "local"
    assert body("Nassau County Interim Finance Authority", None, "the authority", jurisdiction="state")[1]["jurisdiction"] == "state"


def test_two_reader_additions_are_not_undone():
    law = "Two members appointed by the speaker of the assembly;"
    a = {"obligation_id": "x-02", "quote": law, "citation": "Executive Law § 159(2)", "passage_reread": "B121 appointer"}
    b = dict(a, obligation_id="x-01", quote="One member appointed by the minority leader of the senate; " + law, passage_reread=None)
    assert E.merge_key(a, law) != E.merge_key(b, law)
    assert E.judged_passage({"passage_reread": "B251 appropriation acts"}) and not E.judged_passage({"passage_reread": "passage reread 20261225"})
    assert not E.judged_appointer({"passage_reread": "B251 appropriation acts"})


def test_a_pilot_law_without_an_answer_is_still_drawn():
    """2025-S10544 was on the pilot list, never had an answer, and the drawer never offered it."""
    import inspect, next_packet_batch as nb
    src = inspect.getsource(nb.unanswered)
    assert 'in pilot and (extracted / f"{key}.json").exists()' in src


def test_a_section_that_waits_for_an_event_has_no_date():
    c = "§ 8. This act shall take effect immediately, provided that sections four, five and six of this act shall take effect upon the appointment of a majority of public directors of the board."
    r = D.parse_effective(c, "2012-09-28")
    x = [z for z in r["section_dates"] if z["applies_to"].startswith("sections four")]
    assert r["effective_date"] == "2012-09-28" and [(z["effective_date"], z["rule"]) for z in x] == [(None, "on_event")], x


def test_no_module_name_is_defined_twice():
    """A rule block that reuses a module-level name silently replaces it (Dec 25 2026: LOCAL_GROUPS broke every session's ingest)."""
    import ast, collections
    tree = ast.parse(open(os.path.join(HERE, "..", "extract_duties.py")).read())
    names = collections.Counter(t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name))
    names.update(n.name for n in tree.body if isinstance(n, ast.FunctionDef))
    assert {k for k, v in names.items() if v > 1} <= {"SUNSET_WORDS"}, names.most_common(3)


def test_additions_quote_their_law():
    T = os.path.join(HERE, "..", "..")
    al = lambda s: "".join(c.lower() for c in s if c.isalnum())
    laws = json.load(open(os.path.join(T, "data", "passage_additions.json")))["laws"]
    for law, items in laws.items():
        p = os.path.join(T, "pipeline", "cache", "text", law + ".txt")
        if not os.path.exists(p):
            continue
        for o in items:
            if o.get("tag") == "B121 appointer":
                assert al(o["quote"]) in al(open(p).read()), (law, o["quote"])


if __name__ == "__main__":
    n = 0
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); n += 1
    print("%d passed, 0 failed" % n)
