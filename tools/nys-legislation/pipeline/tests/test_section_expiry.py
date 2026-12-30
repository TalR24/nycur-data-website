"""Section-scoped expiry dates (Dec 30 2026): each record takes the date of its own act section, and sections the clause leaves out take none."""
import glob
import json
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import extract_duties as ed

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
ok = bad = 0


def check(name, cond, got=None):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name, got)


C1 = ("\u00a7 18. This act shall take effect immediately; provided, however, that sections three through ten, twelve, thirteen and fourteen of this act shall expire July 1, 2016 "
      "when upon such date the provisions of such sections shall be deemed repealed; except that the provisions of subdivisions 2 and 3 of section thirteen of this act shall expire "
      "and be deemed repealed February 15, 2016.")
x = ed.section_expiries(C1)
check("ranges and lists", x[0][0] == {3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14} and x[0][2] == "2016-07-01", x)
check("subdivision exception", ({13}, {2, 3}, "2016-02-15") in x, x)
C2 = C1.replace(" February 15, 2016.", " February 15, 2016, and, provided further that section fourteen of this act shall continue in full force and effect notwithstanding the expirations of law set forth in this section.")
check("a section that continues", 14 not in ed.section_expiries(C2)[0][0], ed.section_expiries(C2))
check("the whole act ends", ed.section_expiries("\u00a7 3. This act shall take effect immediately and shall expire July 1, 2016; provided that section two of this act shall expire July 1, 2015.") == [])
check("an amendment made by a section is not the section", ed.section_expiries("This act shall take effect immediately; provided that the amendments to section 5 made by section three of this act shall expire July 1, 2016.") == [])
check("no clause", ed.section_expiries(None) == [])

T = "Section 1. The board shall meet monthly to review the plan.\n\u00a7 2. The department shall report to the governor each year on spending.\n\u00a7 3. This act shall take effect immediately; provided that section two of this act shall expire July 1, 2016.\n"
E = {"expires_date": "2016-07-01", "raw_clause": T.split("\n")[2]}
check("record inside the expiring section", ed.record_expiry({"quote": "The department shall report to the governor each year on spending."}, T, E) == "2016-07-01")
check("record outside it", ed.record_expiry({"quote": "The board shall meet monthly to review the plan."}, T, E) is None)
check("a law that ends whole keeps its date", ed.record_expiry({"quote": "The board shall meet monthly to review the plan."}, T, {"expires_date": "2030-01-01", "raw_clause": "This act shall take effect immediately and shall expire January 1, 2030."}) == "2030-01-01")

R = {}
for kind, key in (("duties", "obligations"), ("powers", "powers")):
    for p in glob.glob(os.path.join(ROOT, "data", kind, "2013.json")):
        for r in json.load(open(p))[key]:
            R.setdefault(r["matter_id"], []).append(r)
if R.get("2013-A9033"):
    got = {r["citation"].split("(")[0].strip(): r["law_expires_date"] for r in R["2013-A9033"]}
    check("stored: 2013-A9033 section 11 does not expire", all(r["law_expires_date"] is None for r in R["2013-A9033"] if r["citation"].startswith("Section 11")), got)
    check("stored: 2013-A9033 section 13(2) ends in February", all(r["law_expires_date"] == "2016-02-15" for r in R["2013-A9033"] if r["citation"].startswith("Section 13(2)")), got)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
