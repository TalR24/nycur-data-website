"""Dec 24 2026: the current-law check and its label on the pages. Prints 'N passed, 0 failed'."""
import json, sys
from pathlib import Path
T = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(T / "pipeline"))
import build_site_data as b
import current_text as ct
passed = failed = 0
def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)
idx = ct.law_index([{"name": "Vehicle & Traffic", "lawId": "VAT"}, {"name": "Education", "lawId": "EDN"}, {"name": "Civil Practice Law & Rules", "lawId": "CVP"}])
check("a code is named with or without Law and &", ct.law_of("Vehicle and Traffic Law § 1111-a(2)", idx) == ("VAT", "1111-A") and ct.law_of("Education Law § 921-a(3)", idx) == ("EDN", "921-A"))
check("CPLR is the Civil Practice Law", ct.law_of("CPLR § 6340", idx)[0] == "CVP")
check("a city code and an act part have no law", not ct.law_of("Administrative Code of the City of New York § 11-243", idx)[0] and not ct.law_of("Part A § 3", idx)[0])
s = "the commissioner shall submit a report on the program to the governor and the legislature on or before december first two thousand %s"
def sec(i, t, **k):
    return dict({"docType": "SECTION", "locationId": i, "text": t}, **k)
law = ct.Law({"documents": {"docType": "CHAPTER", "documents": {"items": [sec("5", s % "twenty"), sec("99-n", "Nothing here."), sec("99-n*2", "The board shall meet four times a\\nyear and shall keep min-\\nutes of every meeting it holds."), sec("7", s % "ten", repealed=True)]}}})
check("word for word", law.find(s % "twenty", "5") == ("same", "5"))
check("a later date is a small change", law.find(s % "thirty", "5")[0] == "close")
check("a shared section number is searched in full, across line breaks", law.find("The board shall meet four times a year and shall keep minutes of every meeting it holds", "99-N") == ("same", "99-N*2"))
check("a sentence in another section", law.find(s % "twenty", "99-N")[0] == "moved")
check("a repealed section is not today's law", "7" not in law.sec)
check("nothing alike is gone", law.find("The department shall license every barber in the state each year", "5")[0] == "gone")
r = {"obligation_id": "2023-S1-01", "matter_id": "2023-S1", "quote": "The board shall meet."}
check("the label follows its sentence", b.compact(r, "obligations", None, ["same", "EDN", "5", ct.mark(r["quote"])])["t"] == 1)
check("no label when the id now holds another sentence", "t" not in b.compact(r, "obligations", None, ["same", "EDN", "5", ct.mark("Another.")]))
check("a law not yet in effect gets none", "t" not in b.compact(r, "obligations", None, ["future", "EDN", "5", ct.mark(r["quote"])]))
C = json.load(open(T / "data" / "current_text.json"))
check("the stored check covers most records", len(C["records"]) > 0.6 * C["records_total"])
for p in ("duties", "powers"):
    check(p + " shows the label", "todayText(r)" in (T / p / "index.html").read_text())
print("%d passed, %d failed" % (passed, failed)); sys.exit(1 if failed else 0)
