"""Plain script: python3 tests/test_effdates_20261230.py  ->  'N passed, M failed'. B297, B300 and B305 (Dec 29 2026): dates that follow another chapter,
and sections a clause dates apart. Every case is read from the saved law text; nothing is written."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import glob, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import chapter_lookup as C
import effective_date as E
import extract_duties as X

C._save = lambda: None
DATA = os.path.join(HERE, "..", "..", "data")
SIGNED = {l["key"]: l["signed_date"] for f in glob.glob(os.path.join(DATA, "signed", "*.json")) for l in json.load(open(f))}
passed = failed = 0
_laws = {}


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, "got", got, "want", want)


def text(key):
    return open(os.path.join(C.TEXT_MARKED, key + ".txt")).read()


def law(key):
    if key not in _laws:
        _laws[key] = X.b202_parse(text(key), SIGNED[key], C.resolve)
    return _laws[key]


def entry(key, words, part=None):
    """The date of the section statement whose words match; a Part's own sections sit inside the Part's entry."""
    es = [x for x in law(key)["section_dates"] if x.get("part") == part]
    es += [y for x in es for y in x.get("sections") or []]
    return next((x["effective_date"] for x in es if words in x["applies_to"]), "no entry")


def record(rid):
    key = rid.rsplit("-", 1)[0]
    for kind, field in (("duties", "obligations"), ("powers", "powers")):
        for o in json.load(open(os.path.join(DATA, kind, key[:4] + ".json")))[field]:
            if o["obligation_id"] == rid:
                return X.section_effective(o, text(key), law(key))[0]
    return "not in the data"


for key, date, retro in [
    ("2021-A8744", "2022-12-22", None),            # B297: the section of the chapter that it amends starts one year later
    ("2021-S7827", "2022-06-08", None),
    ("2015-S4182", "2016-01-01", None),
    ("2017-S7323", "2018-04-18", "2018-03-18"),
    ("2011-A7150", "2011-08-03", None),            # B300: the chapter is named by its title
    ("2015-S6380", "2016-04-08", "2015-12-11"),
    ("2023-S8010", "2024-03-07", None),
    ("2025-A2643", "2025-12-22", None),
    ("2021-A6155", "2021-10-31", None),            # the chapter's date is the expiration, not the start
    ("2013-S6301", "2014-03-17", "2013-10-23"),    # B300: retroactive to the date a chapter took effect
    ("2015-S6699", "2016-03-21", "2016-01-10"),
    ("2011-S6755", "2012-03-27", "2012-03-15"),    # a date cached before the reader learned the form
    ("2017-A374", "2017-02-01", None),             # the act moves the chapter's date past its own signing: no reach back
    ("2019-A7463", "2021-03-31", None),            # B305: the act's rule ends where two sections are dated apart
]:
    check(key, (law(key)["effective_date"], law(key)["retroactive_to"]), (date, retro))

for key, part, words, date in [
    ("2017-S6782", None, "sections one and two", "2017-07-09"),
    ("2017-S6782", None, "sections four and five", "2017-10-07"),
    ("2017-S7320", None, "section two", "2020-06-18"),          # the act rewrites eighteen months to thirty
    ("2019-S7505", "XX/O", "sections three through seven", "2022-01-01"),
    ("2015-S6409", "Q", "section five", "2018-01-01"),
    ("2015-S6409", "Q", "Part Q", "2016-04-13"),
    ("2011-S2808", "AA", "Part AA", "2011-04-01"),              # "such chapter" is the one section 1 names
    ("2025-S820", None, "section 2 of", "2025-09-22"),
    ("2021-S7776", None, "section one", None),                  # waits for the end of the state disaster emergency
]:
    check(key + " " + words, entry(key, words, part), date)

# B297: sections 32, 33, 34, 41 and 42 of the chapter are effective only if the amendment fails, so the sections that amend them get no date from it
named = {x["applies_to"] for x in law("2013-A8112")["section_dates"]}
check("2013-A8112 contingent sections", ("section 10 of this act" in named, sorted(named & {"section %d of this act" % n for n in (13, 14, 15, 19)})), (True, []))

for rid, date in [
    ("2017-A3009-537", "2017-10-07"), ("2017-A3009-602", "2018-10-01"), ("2017-A3009-603", "2018-10-01"), ("2013-S2606-254", "2014-04-01"),
    ("2011-S2812-139", "2011-04-01"), ("2011-S2812-142", "2011-04-01"), ("2011-S2812-143", "2011-04-01"), ("2011-S2812-162", "2011-05-01"),
    ("2011-S2812-111", "2011-04-01"), ("2013-A8555-78", "2014-06-01"),      # the same words are printed twice: the cited provision decides
    ("2021-S2558-05", "2021-03-09"), ("2021-S2558-06", "2021-06-29"), ("2025-S820-01", "2025-09-22"),
]:
    check(rid, record(rid), date)

# B305: an act that starts at once is not left open because one of its provisions follows a chapter of 2004
check("2011-A3882 starts at signing", (law("2011-A3882")["effective_date"], entry("2011-A3882", "the amendments to paragraph (b)")), ("2011-08-03", None))

# a period "after the effective date of this article" counts from the act section's date, not from the subdivision the clause starts later
for text_, base in [("Within one year of the effective date of this article", "2015-10-05"), ("within one year of its adoption", "2016-07-07")]:
    o = {"quote": "", "citation": "Education Law § 6449(4)", "deadline_text": text_}
    o["quote"] = next(r["quote"] for r in json.load(open(os.path.join(DATA, "duties", "2015.json")))["obligations"] if r["obligation_id"] == "2015-S5965-05")
    check("deadline base: " + text_, X.deadline_unit_date(o, text("2015-S5965"), law("2015-S5965"), "2016-07-07"), base)

for switch, key, old in [("APPLY_B297", "2021-A8744", ("2022-02-24", "2021-12-22")), ("APPLY_B300", "2013-S6301", ("2014-03-17", None)), ("APPLY_B305", "2019-A7463", ("2021-04-01", None))]:
    setattr(E, switch, False)
    e = X.b202_parse(text(key), SIGNED[key], C.resolve)
    setattr(E, switch, True)
    check(switch + " off", (e["effective_date"], e["retroactive_to"]), old)

for key in ("2009-A6633", "2011-S2933", "2013-S4809"):
    check(key + " stays open", law(key)["effective_date"], None)

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
