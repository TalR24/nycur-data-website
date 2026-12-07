"""Dec 6 2026 (B202): 'same date as chapter N' follows chapter N's amended effective-date clause when the same act amends it (criteria.md criterion 8)."""
import sys, json
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
from effective_date import parse_effective  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

def sec_date(e):
    return {s["applies_to"]: s["effective_date"] for s in e["section_dates"]}

REF = {"bill": "2023-S1", "chapter": 373, "year": 2024, "signed_date": "2024-09-27", "effective_date": "2024-09-27", "rule": "immediately"}
base = lambda bills=None, chapter=None, year=None: dict(REF)
TAIL = ("§ 5. This act shall take effect immediately; provided however, that sections one, two and three of this act shall take effect on the same date "
        "and in the same manner as a chapter of the laws of 2024 amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A.")
def act(amend):
    return "Section 1. Text.\n\n" + (("§ 4. Section 4 of a chapter of the laws of 2024 amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A, "
            "is amended to read as follows:\n\n§ 4. This act shall take effect " + amend + ".\n\n") if amend else "") + TAIL

# synthetic cases (no cache needed)
t = act("[immediately] {{on the one hundred twentieth day after it shall have become a law}}")
e = parse_effective(t, "2025-02-14", resolver=ed.b202_resolver(t, base))
check("amended 120th day from the chapter's signing date", sec_date(e).get("sections one, two and three of this act") == "2025-01-25")
t = act("")
e = parse_effective(t, "2025-02-14", resolver=ed.b202_resolver(t, base))
check("no amendment: unchanged", sec_date(e).get("sections one, two and three of this act") == "2024-09-27")
e0 = parse_effective(t, "2025-02-14", resolver=base)
check("no amendment: identical to plain resolver", e0["section_dates"] == e["section_dates"] and e0["effective_date"] == e["effective_date"])
base2 = lambda bills=None, chapter=None, year=None: {**REF, "effective_date": "2025-01-25", "rule": "nth_day"}
t = act("[on the one hundred twentieth day after it shall have become a law] {{immediately}}")
e = parse_effective(t, "2025-02-14", resolver=ed.b202_resolver(t, base2))
check("amendment to immediately: signing date of the chapter", sec_date(e).get("sections one, two and three of this act") == "2024-09-27")
ed.APPLY_B202 = False
t = act("[immediately] {{on the one hundred twentieth day after it shall have become a law}}")
e = parse_effective(t, "2025-02-14", resolver=ed.b202_resolver(t, base))
check("flag off: old behaviour", sec_date(e).get("sections one, two and three of this act") == "2024-09-27")
ed.APPLY_B202 = True

# the "immediately; provided that section X ... same date as chapter N" shape: top level keeps the signing date, only section X moves
t = ("Section 1. Text.\n\n§ 2. Section 4 of a chapter of the laws of 2024 amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A, "
     "is amended to read as follows:\n\n§ 4. This act shall take effect [immediately] {{on the one hundred twentieth day after it shall have become a law}}.\n\n"
     "§ 3. This act shall take effect immediately, provided that section one of this act shall take effect on the same date and in the same manner as a chapter of the laws of 2024 "
     "amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A, takes effect.")
e = ed.b202_parse(t, "2025-02-14", base)
check("partial: top level keeps the signing date", e["effective_date"] == "2025-02-14" and e["rule"] == "immediately")
check("partial: only section one carries the amended date (B208: earlier than signing, so signing date + retroactive_to)", sec_date(e) == {"section one of this act": "2025-02-14"} and e["section_dates"][0].get("retroactive_to") == "2025-01-25")

t2 = t.replace("This act shall take effect immediately, provided that section one of this act shall take effect on the same date and in the same manner as",
               "This act shall take effect immediately and shall be deemed to have been in full force and effect on the same date and in the same manner as")
e = ed.b202_parse(t2, "2025-02-14", base)
check("retroactive shape: signing date at top, chapter date in retroactive_to", e["effective_date"] == "2025-02-14" and e["rule"] == "immediately" and e["retroactive_to"] == "2025-01-25")

# B203: the same shape with no amendment to chapter N: the act still keeps the signing date, section one keeps the chapter's date
t3 = ("Section 1. Text.\n\n§ 3. This act shall take effect immediately, provided, however section one of this act shall take effect on the same date and in the same manner as "
      "a chapter of the laws of 2024 amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A, takes effect.")
e = ed.b202_parse(t3, "2025-02-14", base)
check("B203 partial without amendment: signing date at top, section one on the chapter's date",
      e["effective_date"] == "2025-02-14" and e["rule"] == "immediately" and sec_date(e) == {"section one of this act": "2025-02-14"} and e["section_dates"][0].get("retroactive_to") == "2024-09-27")

# the two known laws (skipped when the cache is absent)
import chapter_lookup  # noqa: E402
for key, sec, want in (("2025-S741", "sections one, two and three of this act", "2025-01-25"), ("2025-S8824", "section one of this act", "2026-06-17")):
    tp = HERE.parent / "cache" / "text_marked" / (key + ".txt")
    sp = HERE.parent.parent / "data" / "signed" / "2025.json"
    if not tp.exists() or not sp.exists():
        print("skip", key, "(cache absent)"); continue
    signed = next(l["signed_date"] for l in json.load(open(sp)) if l["key"] == key)
    text = tp.read_text()
    e = parse_effective(text, signed, resolver=ed.b202_resolver(text))
    check(key + " section date " + want, sec_date(e).get(sec) == want)
check("B204 stipend amount is an entitlement", ed.benefit_entitlement({"actor_raw": "x"}, "The minimum stipend for academic year 2023-2024 shall increase by three percent to $11,102 annually for employees on full assistantships"))
check("B204 leaves an agency's pay duty alone", not ed.B204_PAY.search("the comptroller shall pay the salary of each member"))
_dd = ed.dated_deadline("by April 15, 2011", "2010-08-03")
check("B205 helper parses a stated deadline", bool(_dd) and _dd[0] == "2011-04-15")
# B208: chapter already in force at signing -> signing date, earlier date in retroactive_to
t4 = ("Section 1. Text.\n\n§ 2. This act shall take effect on the same date and in the same manner as a chapter of the laws of 2024 "
      "amending the tax law, as proposed in legislative bills numbers S. 3604-A and A. 7813-A, takes effect.")
e = ed.b202_parse(t4, "2025-02-14", base)
check("B208 chapter in force at signing: signing date, chapter date in retroactive_to", e["effective_date"] == "2025-02-14" and e.get("retroactive_to") == "2024-09-27")
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
