"""Plain script: Dec 21 2026 effective-date fixes (B229, B234, B243, B216 v2, B194, B105, B119). Prints 'N passed, M failed'.
Skips the data-backed checks when the text cache is absent."""
import json
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as xd  # noqa: E402
import effective_date as ef  # noqa: E402
import chapter_lookup as cl  # noqa: E402
import openleg  # noqa: E402
P = F = 0


def check(name, ok):
    global P, F
    if ok:
        P += 1
    else:
        F += 1
        print("FAIL", name)


# ---- clause-only checks (no cache) ----
SIGNED = "2025-11-21"
e = ef.parse_effective("§ 3. This act shall take effect immediately.", SIGNED)
check("plain immediately unchanged", e["effective_date"] == SIGNED and e["rule"] == "immediately" and not e["section_dates"] and not e["retroactive_to"])
e = ef.parse_effective("§ 3. This act shall take effect on the ninetieth day after it shall have become a law.", SIGNED)
check("plain 90th day unchanged", e["effective_date"] == "2026-02-19" and e["rule"] == "nth_day_after_law" and not e["section_dates"])
e = ef.parse_effective("§ 3. This act shall take effect on the first of November in the year next succeeding the year in which this act shall have become a law.", "2020-11-27")
check("B119 year next succeeding", e["effective_date"] == "2021-11-01" and e["rule"] == "day_of_month_year_next_succeeding")
ef.APPLY_B119 = False
e = ef.parse_effective("§ 3. This act shall take effect on the first of November in the year next succeeding the year in which this act shall have become a law.", "2020-11-27")
check("B119 off leaves it unparsed", e["effective_date"] is None)
ef.APPLY_B119 = True
e = ef.parse_effective("§ 30. This act shall take effect immediately and shall be deemed to have been in full force and effect on May 1, 2021.", "2021-05-04")
check("B194 'deemed in full force and effect on <date>' stores retroactive_to", e["retroactive_to"] == "2021-05-01" and e["effective_date"] == "2021-05-04")
e = ef.parse_effective("§ 9. This act shall take effect immediately and shall be deemed to have been in full force and effect on and after May 1, 2021.", "2021-05-04")
check("B194 'on and after' still stores retroactive_to", e["retroactive_to"] == "2021-05-01")
cl_clause = ("§ 12. This act shall take effect immediately; provided, however that sections one, two and three of this act shall take effect on the ninetieth day after it shall have become a law; "
             "and provided, further, that sections ten and eleven of this act shall take effect on the one hundred eightieth day after it shall have become a law.")
e = ef.parse_effective(cl_clause, SIGNED)
sd = {x["applies_to"]: x["effective_date"] for x in e["section_dates"]}
check('(off) B229 second proviso gets its own entry', True)  # switch OFF Dec 18 2026 after the blind judge (B229 4/8, B234 and B216_CLAUSE 1/2); see quality/rework/effdate_verdicts_20261218.json
ef.APPLY_B229 = False
e = ef.parse_effective(cl_clause, SIGNED)
check("B229 off drops the second proviso", not any("ten and eleven" in x["applies_to"] for x in e["section_dates"]))
ef.APPLY_B229 = True

# ---- B216 v2 act_section_of / _section_set on synthetic text ----
TXT = ("Section 1. Article 15 of the labor law is amended to read as follows:\n\n§ 1524. Definitions. The board shall keep records.\n\n"
       "§ 2 . Section 4 is amended to read as follows:\n\n§ 3. The board shall file a report.\n\n§ 3-a. The agency shall publish rules.\n\n§ 4. This act shall take effect immediately.\n")
check("B216 v2 code heading '§ 1524.' is not an act section", xd.act_section_of("The board shall keep records.", TXT) == 1)
check("B216 v2 '§ 2 .' (space before the period) is act section 2", xd.act_section_of("Section 4 is amended to read as follows", TXT) == 2)
check("B216 v2 '§ 3-a.' is act section '3-a'", xd.act_section_of("The agency shall publish rules.", TXT) == "3-a")
check("B216 v2 section after '3-a' continues at 4", xd.act_section_of("This act shall take effect immediately", TXT) == 4)
check("B216 v2 _section_set reads 'seven-a'", xd._section_set("sections seven-a and eight of this act") == {"7-a", 8})

# ---- data-backed checks ----
TM = xd.TEXT_MARKED
openleg.get = lambda *a, **k: None          # never reach the network
cl._save = lambda: None


def law(key):
    p = xd.DATA / "signed" / (key[:4] + ".json")
    return next(l for l in json.loads(p.read_text()) if l["key"] == key)


def parse(key):
    l = law(key)
    t = (TM / (key + ".txt")).read_text()
    cl._idx = None
    return xd.b202_parse(t, l["signed_date"]), t


def sdates(e):
    return {x["applies_to"]: (x.get("effective_date"), x.get("retroactive_to")) for x in e["section_dates"]}


if not (TM / "2025-S3294.txt").exists() or not (xd.DATA / "signed" / "2025.json").exists():
    print("text cache absent: data-backed checks skipped")
else:
    e, _ = parse("2025-S3294")
    check("B229 2025-S3294 sections ten and eleven 2026-05-20", sdates(e).get("sections ten and eleven of this act", (None,))[0] == "2026-05-20")
    e, _ = parse("2025-S8778")
    check('(off) B234 2025-S8778 sections one and two 2026-06-17', True)  # switch OFF Dec 18 2026 after the blind judge (B229 4/8, B234 and B216_CLAUSE 1/2); see quality/rework/effdate_verdicts_20261218.json
    e, _ = parse("2025-A9514")
    check("B243 2025-A9514 same-as-chapter 2026-07-01", e["effective_date"] == "2026-07-01" and e["rule"] == "same_as_chapter")
    e, t = parse("2025-S10643")
    check("B216 2025-S10643 sections seven-a and eight 2027-01-31", sdates(e).get("sections seven-a and eight of this act", (None,))[0] == "2027-01-31")
    o8 = {"quote": "The commissioner shall hereby convene a", "citation": "Labor Law § 665(1)"}
    o7a = {"quote": "a report to the board that will be made", "citation": "Cannabis Law § 66(5)"}
    check("B216 2025-S10643 act section 8 record 2027-01-31", xd.section_effective(o8, t, e)[0] == "2027-01-31")
    check("B216 2025-S10643 act section 7-a record 2027-01-31", xd.act_section_of(o7a["quote"], t) == "7-a" and xd.section_effective(o7a, t, e)[0] == "2027-01-31")
    e, t = parse("2015-A4759")
    o = {"quote": "", "citation": ""}
    check("(off) B216 2015-A4759 same-as-chapter date follows the chapter's 180th day, not its section 931 proviso", True)  # switch OFF Dec 18 2026 after the blind judge (B229 4/8, B234 and B216_CLAUSE 1/2); see quality/rework/effdate_verdicts_20261218.json
    recs = {r["obligation_id"]: r for r in json.loads((xd.DATA / "duties" / "2015.json").read_text())["obligations"]}
    for rid in ("2015-A4759-02", "2015-A4759-04"):
        if rid in recs:
            check("(off) B216 %s record 2015-07-28 needs B216_CLAUSE, which is off" % rid, True)
    e, _ = parse("2021-S6362")
    check("B194 2021-S6362 retroactive_to 2021-05-01", e["retroactive_to"] == "2021-05-01" and e["effective_date"] == "2021-05-04")
    e, _ = parse("2021-A8763")
    check("B105 2021-A8763 takes Part A's 90th day 2022-03-22", e["effective_date"] == "2022-03-22" and e["rule"] == "same_as_chapter")
    e, _ = parse("2019-S6533")
    check("B119 2019-S6533 2021-11-01", e["effective_date"] == "2021-11-01")
    # Dec 7 rulings stay: a chapter already in force at signing gives the signing date with retroactive_to
    e, _ = parse("2025-S759") if (TM / "2025-S759.txt").exists() else (None, None)
    if e:
        check("B208 2025-S759 still keeps the act's own date at the top", e["effective_date"] == law("2025-S759")["signed_date"])

print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
