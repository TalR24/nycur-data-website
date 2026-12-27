"""Tal, Dec 27 2026: a parkland dedication stated as a condition is a duty of the town; a benefit increase that names no payer is no record."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402
from parkland_conditions import conditions  # noqa: E402

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


HEAD = "\n  Section 1. The town of Malta is authorized to discontinue parkland.\n  \u00a7 2. The authorization provided in section one of this act shall be effective only upon the condition that "
MONEY = HEAD + "the town of Malta,  county of Sara-\ntoga, dedicate an amount equal to the fair market value of the parklands to the acquisition of new parklands.\n  \u00a7 3. Next."
LANDS = HEAD + "Acme Corp. convey to the town of Malta, and that the town of Malta acquire and dedicate the lands described in section four of this act as parklands.\n"
r = conditions(MONEY, [])
check("the town owes the money %s" % r, len(r) == 1 and r[0]["actor_raw"] == "the town of Malta" and r[0]["citation"] == "Section 2 of the act" and r[0]["recurrence"] == "one-time")
check("the quote is one clean clause", r and r[0]["quote"].endswith("acquisition of new parklands") and "Saratoga" in r[0]["quote"])
check("a record already held is not repeated", conditions(MONEY, [{"quote": r[0]["quote"], "kind": "duty"}]) == [])
check("a shortfall duty is a different act", len(conditions(MONEY, [{"quote": "the town of Malta shall dedicate the difference of the fair market value", "actor_raw": "the town of Malta"}])) == 1)
check("the public body is named, not the company", [x["actor_raw"] for x in conditions(LANDS, [])] == ["the town of Malta"])
check("lands a later section orders dedicated are one act", conditions(LANDS, [{"quote": "the town of Malta shall acquire and dedicate as parklands such land described as follows", "actor_raw": "the town of Malta"}]) == [])
check("a condition about equal value alone is no dedication duty", conditions(HEAD + "the lands to be acquired and dedicated as parkland by the town of Malta are of equal value.\n", []) == [])
check("a condition outside parkland is left alone", conditions(HEAD.replace("parkland", "land") + "the town of Malta dedicate a street.\n", []) == [])

two = conditions(HEAD + "the town of Malta dedicate all proceeds from the sale to park improvements and, in addition, the town of Malta shall dedicate the lands described in section four as parklands.\n", [])
check("money and land are two duties, and a sale is once %s" % two, len(two) == 2 and two[0]["recurrence"] == "one-time" and "replacement land" in two[1]["action_summary"])
short = conditions(HEAD + "the town of Malta shall dedicate the difference in such fair market value to additional parklands.\n", [{"quote": "the town of Malta shall dedicate lands for park use", "actor_raw": "the town of Malta"}])
check("a shortfall condition survives a land duty", len(short) == 1 and "difference" in short[0]["action_summary"])
check("acquires ... and dedicates", len(conditions(HEAD + "the county of Westchester acquires additional land that has never been used as parkland and which is of equal or greater fair market value to the parkland to be discontinued and dedicates such land as parkland.\n", [])) == 1)
check("old law taken out is no duty", conditions(HEAD + "[the town of Malta dedicate the lands as parkland] {{the board approve the sale}}.\n", []) == [])
check("a stored power does not hide the duty", len(conditions(MONEY, [{"quote": r[0]["quote"], "kind_rule": "power", "kind_model": "power"}])) == 1)
check("the city is the nearest one named", conditions("\n Section 1. The city of Yonkers may sell parkland held by the city of New York in 1950. The city of Yonkers shall report." + HEAD + "the city dedicate the lands as parkland.\n", [])[0]["actor_raw"].lower() == "the city of yonkers")
check("two bodies joined by and", [x["actor_raw"] for x in conditions(HEAD + "the town of Malta and the county of Saratoga dedicate the lands as parkland.\n", [])] == ["the town of Malta", "the county of Saratoga"])
new = conditions("\n Section 1. Sale of parkland.\n {{\u00a7 2. The authorization shall be effective only upon the condition that the village of Rye dedicate lands as parkland of the village.}} {{\u00a7 3. The lands are described.}}", [])
check("a new section keeps its own number and end %s" % new, len(new) == 1 and new[0]["citation"] == "Section 2 of the act" and new[0]["quote"].endswith("of the village"))
page = conditions(HEAD + "the town of Malta dedicate the fair market value of the parkland in section three of this act and the S. 7086--c 2 A. 10198--c interest being sold to parks.\n", [])
check("no page header in the quote %s" % page, len(page) == 1 and page[0]["quote"].endswith("of this act"))

OLD = "\n \u00a7 2. Section 2 of chapter 420 of the laws of 2013, relating to parkland, is amended to read as follows:\n \u00a7 2. The authorization shall take effect only upon the condition that the town of Malta dedicate an amount equal to the fair market %s of the parklands to new parklands.\n"
check("a reprinted condition adds nothing", conditions(OLD % "value", []) == [] and conditions(OLD % "{{value}}", []) == [])
check("a condition the amendment adds counts", len(conditions(OLD.replace("the town of Malta dedicate", "{{the town of Malta dedicate}}") % "value", [])) == 1)
check("a stored quote that starts at the act is the same duty", conditions(MONEY, [{"quote": "dedicate an amount equal to the fair market value of the parklands to the acquisition of new parklands", "actor_raw": "the town of Malta"}]) == [])

check("a judged condition does not hide another one", len(conditions(LANDS, [{"quote": "the town of Malta shall dedicate waterfront land", "actor_raw": "the town of Malta", "tag": "parkland condition"}])) == 1)


def pay(q):
    d = [{"quote": q}]
    keep, N.drop = N.drop, lambda *a, **k: None
    try:
        N.benefit_increase_no_payer({"key": "T"}, d)
    finally:
        N.drop = keep
    return len(d)


check("a benefit increase without a payer is no record", pay("the special accidental death benefit shall be escalated by adding thereto an additional percentage") == 0)
check("a named payer keeps the duty", pay("shall be paid by the county and shall be escalated by adding thereto an additional percentage") == 1)

D = [x for f in sorted((N.DATA / "duties").glob("*.json")) for x in json.load(open(f))["obligations"]]
check("no stored benefit increase without a payer", not [x["obligation_id"] for x in D if N.BENEFIT_ESCALATED.search(x["quote"]) and not N.BENEFIT_PAYER.search(x["quote"])])
have = {(x["matter_id"], x["agency_unit"]) for x in D if x.get("passage_reread") == "parkland condition"}
check("the conditions reached the stored data", {("2009-S5873", "Town of Malta"), ("2021-S9310", "City of Troy"), ("2013-A7699", "Village of Ossining")} <= have)
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
