"""Dec 25 2026: raised caps, undated-event clocks, Public Health Law 207 topics, line-break hyphens."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import extract_duties as N
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok += bool(cond); bad += not cond
    if not cond:
        print("FAIL: " + name)


up = "The rates of such tax shall not exceed [three] {{five}} percent of the per diem rental rate for each room in the county."
cap = "The rates of such tax shall not exceed five percent of the per diem rental rate for each room"
check("a raised cap", N.raised_cap(cap, up))
check("a lowered cap", not N.raised_cap(cap, up.replace("three", "seven")))
check("a new cap", not N.raised_cap(cap, up.replace("[three] {{five}}", "five")))
check("dollars and fractions", N._cap_value("$30,000,000") < N._cap_value("$45,000,000") and N._cap_value("three-fourths of one") < N._cap_value("three"))
check("hundreds", N._cap_value("one hundred twenty-five") == 125 and N._cap_value("five and seven-eighths") == 5)


def clock(t, q="The board shall issue a final report"):
    return N.event_clock_only({"deadline_kind": "on_effective_date", "deadline_text": t, "quote": q})


check("a clock from an undated event", clock("within eighteen months of convening") and clock("within sixty days of their appointment"))
check("a clock from the effective date stays", not clock("within ninety days after the effective date of this act") and not clock("within one year of enactment"))
check("posting an earlier report", clock("", "The board shall post a copy of such report on the department's website."))
check("a setup duty stays", not clock("", "The department shall develop a form for such report") and not clock("", "The office shall establish a program"))
T207 = "Section 1. Subdivision 1 of section 207 of the public health law is amended by adding a new paragraph (s) to read as follows: {{(s) The importance of good oral health, including its impact.}}"
topic = {"kind_list_item": True, "citation": "Public Health Law \u00a7 207(1)(s)", "quote": "The importance of good oral health, including its impact."}
check("a 207(1) topic is a power", N.phl207_topic(topic, T207))
check("its own shall decides", not N.phl207_topic({**topic, "quote": "The department shall consult the council on the program."}, T207))
r = [{"quote": "report to the speaker of the assem- bly and to the pre- and post-natal council"}]
N.join_line_break_hyphens(r, "shall report to the speaker of the assem- bly and to the pre- and post-natal council")
check("one word again, a hung hyphen kept", r[0]["quote"] == "report to the speaker of the assembly and to the pre- and post-natal council")
data = Path(__file__).resolve().parents[2] / "data"
stored = {x["matter_id"] for y in (2009, 2017, 2019, 2023, 2025) for x in json.load(open(data / "powers" / ("%d.json" % y)))["powers"] + json.load(open(data / "duties" / ("%d.json" % y)))["obligations"]}
missing = {"2009-A8666", "2017-A10074", "2019-A10016", "2019-A7450", "2023-A2137", "2023-S9263", "2025-A8011"} - stored
check("the seven laws that only raise a cap have a record %s" % sorted(missing), not missing)
kinds = {x["matter_id"]: x["kind"] for x in json.load(open(data / "duties" / "2023.json"))["obligations"] if x["matter_id"] == "2023-A2137"}
check("a raised bond cap is the issuer's duty", kinds == {"2023-A2137": "duty"})
print("%d passed, %d failed" % (ok, bad))
