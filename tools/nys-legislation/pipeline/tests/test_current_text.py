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
STAR = ("  1. The board shall publish the yearly list of licensed ferries by June first.\\n* 2. The board shall report each year to the governor on ferry safety.\\n* NB Repealed September 1, 2027\\n"
        "* 3. The board shall post the fares of each ferry line on its website.\\n* NB Effective until April 1, 2029\\n")
check("the State's note ends the passage it closes", ct.note_end(STAR, "The board shall report each year to the governor on ferry safety") == "2027-09-01")
check("and not the passage before it", ct.note_end(STAR, "The board shall publish the yearly list of licensed ferries by June first") is None)
check("a passage another version replaces has no end", ct.note_end(STAR, "The board shall post the fares of each ferry line on its website") is None)
check("a whole section under one note", ct.note_end("* \u00a7 5. Reports. 1. The board shall report each year to the governor on ferry safety.\\n* NB Expires June 30, 2029\\n", "The board shall report each year to the governor on ferry safety") == "2029-06-30")
TW = ct.Law({"documents": {"documents": {"items": [{"docType": "SECTION", "locationId": n, "text": "* The county shall report on its cameras to the governor each year.\\n* NB Repealed December 1, %d\\n" % y} for n, y in (("9", 2029), ("9*2", 2024))]}}})
check("twin sections with different notes give the day that has passed, for a reader", TW.end("The county shall report on its cameras to the governor each year", "9") == "2024-12-01")
TV = "* 3. The board shall report each year to the governor on ferry safety. * NB Repealed\\n* NB Repealed July 1, 2027\\n* 3. The board shall report each year to the governor on ferry safety and to the senate.\\n* NB Effective July 1, 2027\\n"
check("a second version that goes on means no end", ct.note_end(TV, "The board shall report each year to the governor on ferry safety") is None)
Q9 = "The clerk shall pay over the tax by the tenth day of each month"
check("two notes in a row speak of one passage", ct.note_end("* \u00a7 9. Tax. " + Q9 + ".\\n* NB There are 3 \u00a7 9's\\n* NB Repealed December 1, 2027\\n", Q9) == "2027-12-01")
check("an inner note and an outer note in a row end their own passages", ct.note_end("* \u00a7 9. Tax. " + Q9 + ".\\n* 3. The board shall meet twice a year.\\n* NB Repealed July 1, 2026\\n* NB Repealed December 1, 2027\\n", Q9) == "2027-12-01")
BUS = "2. (a) No later than July first, two thousand forty, every district shall:\\n(b) only operate and maintain zero-emission school buses"
check("a moved date in the lead is seen", ct.date_words_stand(BUS, "No later than July first, two thousand forty") and not ct.date_words_stand(BUS, "No later than July first, two thousand thirty-five"))
check("a longer year or day is another date", not ct.date_words_stand("no later than July first, two thousand twenty-five, the", "no later than July first, two thousand twenty") and not ct.date_words_stand("by June 15 of", "by June 1") and ct.date_words_stand("by June 1 of", "by June 1") and ct.date_words_stand("July first, two thousand twenty\\nthe", "July first, two thousand twenty"))
LONG = "the commissioner of motor vehicles in consultation with the superintendent of state police shall report no later than July first, two thousand thirty"
check("a date after a long lead is compared", ct.date_words_stand(LONG, LONG) and not ct.date_words_stand(LONG.replace("thirty", "forty"), LONG))
check("a version note inside leaves the outer end to the outer passage", ct.note_end("* \u00a7 9. Tax. " + Q9 + ".\\n* 3. The board shall meet twice a year.\\n* NB Effective until July 1, 2027\\n* NB Repealed December 1, 2028\\n", Q9) == "2028-12-01")
check("a start note and an end note speak of one passage", ct.note_end("* \u00a7 9. Tax. " + Q9 + ".\\n* 3. The board shall meet twice a year.\\n* NB Effective February 22, 2024\\n* NB Repealed February 22, 2034\\n4. More.\\n* NB Effective until June 30, 2028\\n", Q9) is None)
check("a passage marked with two stars closes itself", ct.note_end("* \u00a7 9. Tax. The fee is due.\\n** 3. The board shall meet twice a year.\\n** NB Effective May 26, 2027\\n4. " + Q9 + ".\\n* NB Repealed July 1, 2030\\n", Q9) == "2030-07-01" and ct.note_end("* \u00a7 9. " + Q9 + ".\\n** 3. The board shall meet twice.\\n** NB Effective May 26, 2027\\n4. More.\\n* NB Repealed July 1, 2030\\n", Q9) == "2030-07-01")
C = json.load(open(T / "data" / "current_text.json"))
check("many records carry an end from a note", sum(len(v) > 4 for v in C["records"].values()) > 1000)
check("the stored check covers most records", len(C["records"]) > 0.6 * C["records_total"])
for p in ("duties", "powers"):
    check(p + " shows the label", "todayText(r)" in (T / p / "index.html").read_text())
print("%d passed, %d failed" % (passed, failed)); sys.exit(1 if failed else 0)
