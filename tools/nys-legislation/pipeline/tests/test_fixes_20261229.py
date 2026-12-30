"""Plain script: Dec 18 2026 date and deadline fixes (B27 B30 B32 B42 B96 B136 B219, leftovers L1 L2), one hit and one near-miss each.
Prints 'N passed, M failed'."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import os, sys
from datetime import date
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "quality"))
import effective_date as eff
import extract_duties as ed

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

check("switches on", all(getattr(eff, "APPLY_" + k) is True for k in ("B27", "B96", "B219")) and all(getattr(ed, n) is True for n in ("APPLY_B136", "APPLY_B42")))
check("B32 and B30 off since the Dec 18 2026 blind judge (date_verdicts_20261218.json)", eff.APPLY_B32 is False and ed.APPLY_B30_DLTEXT is False)
S = "2021-03-12"

# B27: 'the provisions of this act shall expire and be deemed repealed <date>' is the act's own sunset
C27 = "§ 14. This act shall take effect immediately and shall be deemed to have been in full force and effect on and after March 1, 2020; provided that the provisions of this act shall expire and be deemed repealed on December 31, 2022."
check("B27 hit", eff.parse_effective(C27, S)["expires_date"] == "2022-12-31")
eff.APPLY_B27 = False; check("B27 switch matters", eff.parse_effective(C27, S)["expires_date"] is None); eff.APPLY_B27 = True
check("B27 near-miss (a named section)", eff.parse_effective(C27.replace("the provisions of this act", "the provisions of section three of this act"), S)["expires_date"] is None)

# B32: a comma-joined section proviso keeps the main rule
eff.APPLY_B32 = True          # off in production; tested on
C32 = "§ 3. This act shall take effect immediately, provided, however, sections one and two of this act shall take effect on the ninetieth day after it shall have become a law."
r = eff.parse_effective(C32, S)
check("B32 hit (act immediate)", r["effective_date"] == S and r["rule"] == "immediately")
check("B32 hit (section date)", any(x["applies_to"].startswith("sections one and two") and x["effective_date"] == "2021-06-10" for x in r["section_dates"]))
eff.APPLY_B32 = eff.APPLY_LATER_PROVISO = eff.APPLY_IMMEDIATE_EXCEPT = False; check("B32 switch matters", eff.parse_effective(C32, S)["effective_date"] != S); eff.APPLY_B32 = eff.APPLY_LATER_PROVISO = eff.APPLY_IMMEDIATE_EXCEPT = True          # Dec 30 2026: IMMEDIATE_EXCEPT reads this clause too
r = eff.parse_effective("§ 3. This act shall take effect immediately, provided, however, that the commissioner may adopt rules.", S)
check("B32 near-miss (no section proviso)", r["effective_date"] == S and not r["section_dates"])
eff.APPLY_B32 = False

# B96: a retroactive date conditioned on 'on or after D' holds only when signed on or after D
C96 = "§ 2. This act shall take effect immediately; provided, however, that if this act shall have become a law on or after August 31, 2019 this act shall take effect immediately and shall be deemed to have been in full force and effect on and after August 31, 2019."
check("B96 hit (signed before the date)", eff.parse_effective(C96, "2019-08-14")["retroactive_to"] is None)
check("B96 near-miss (signed after the date)", eff.parse_effective(C96, "2019-09-05")["retroactive_to"] == "2019-08-31")
eff.APPLY_B96 = False; check("B96 switch matters", eff.parse_effective(C96, "2019-08-14")["retroactive_to"] == "2019-08-31"); eff.APPLY_B96 = True

# B219: forms the main rule left unparsed
d = date(2020, 1, 5)
check("B219 hit (day next succeeding)", eff._single("This act shall take effect on the one hundred eightieth day next succeeding the date on which it shall have become a law and shall apply to all policies.", d)[:2] == (date(2020, 7, 3), "nth_day_after_law"))
check("B219 hit (word-form year)", eff._single("§ 3. This act shall take effect on January first, two thousand twenty-two.", d)[:2] == (date(2022, 1, 1), "fixed_date"))
check("B219 hit (immediately, then a following-date applicability)", eff._single("This act shall take effect immediately and shall apply to all policies on or after the sixtieth day following the effective date of this act.", d)[:2] == (d, "immediately"))
res = lambda **k: {"signed_date": "2012-06-01", "effective_date": "2012-07-01", "chapter": 503, "year": 2012}
r = eff.parse_effective("§ 3. This act shall take effect on the same date as chapter 503 of the laws of 2012 relating to a research institute, took effect.", "2013-05-01", resolver=res)
check("B219 hit (same date as chapter N)", r["rule"] == "same_as_chapter" and r["effective_date"] is not None)
eff.APPLY_B219 = False; check("B219 switch matters", eff._single("§ 3. This act shall take effect on January first, two thousand twenty-two.", d)[1] == "unparsed"); eff.APPLY_B219 = True
check("B219 near-miss (event-keyed date)", eff._single("§ 2. This act shall take effect upon the receipt by the commissioner of notice from the municipalities.", d)[1] == "unparsed")
check("B219 near-miss (a part of a chapter)", eff._single("§ 2. This act shall take effect on the same date as part K of a chapter of the laws of 2016 amending the labor law, takes effect.", d)[1] == "unparsed")

# B30: the next-sentence 'on or before <date>' carries its phrase
ed.APPLY_B30_DLTEXT = True          # off in production; tested on
q = "Such report shall be submitted on or before March 31, 2027."
res30 = ed._x1_deadline(q, "2026-01-01", "2026-01-01")
check("B30 hit", bool(res30) and res30[1] == "fixed_date" and res30[2] == "on or before March 31, 2027")
ed.APPLY_B30_DLTEXT = False; check("B30 switch matters", ed._x1_deadline(q, "2026-01-01", "2026-01-01")[2] is None); ed.APPLY_B30_DLTEXT = True
check("B30 near-miss (a period keeps its own text)", (ed._x1_deadline("Such report shall be submitted within six months after the effective date.", "2026-01-01", "2026-01-01") or (0, 0, ""))[2] != "on or before March 31, 2027")
ed.APPLY_B30_DLTEXT = False

# B136: a deadline 'from the enactment of this act' reprinted in an amended earlier chapter
T136 = "Section 11 of chapter 89 of the laws of 2016, as amended, is amended to read as follows:\n\n(b) The board shall develop a plan within 6 months from the enactment of this act and shall annually revise it.\n"
o136 = {"citation": "Chapter 89 of the Laws of 2016 § 11(b)", "deadline_text": "within 6 months from the enactment of this act", "deadline_kind": "days_after_effective"}
check("B136 hit", ed.b136_reprinted_this_act(o136, T136, "2021"))
check("B136 near-miss (the law's own section)", not ed.b136_reprinted_this_act({**o136, "citation": "Section 1 of the act"}, T136, "2021"))
check("B136 near-miss (new matter)", not ed.b136_reprinted_this_act(o136, T136.replace("within 6 months from the enactment of this act", "{{within 6 months from the enactment of this act}}"), "2021"))

# B42: a subparagraph-scoped effective date reaches the record cited at that subparagraph
T42 = "§ 2. Paragraph (i) of subdivision 1 of section 440.10 is amended to read as follows:\n\n(ii) A motion under this paragraph shall be confidential and may not be made available to any person.\n"
E42 = {"effective_date": "2021-11-16", "section_dates": [{"applies_to": "subparagraph (ii) of paragraph (i) of subdivision 1 of section 440.10 of the criminal procedure law, as added by section two of this act,", "effective_date": "2022-01-15", "rule": "nth_day_after_law"}]}
o42 = {"citation": "Criminal Procedure Law § 440.10(1)(i)(ii)", "quote": "A motion under this paragraph shall be confidential and may not be made available to any person."}
check("B42 hit", ed.section_effective(o42, T42, E42)[0] == "2022-01-15")
check("B42 near-miss (another subparagraph)", ed.section_effective({**o42, "citation": "Criminal Procedure Law § 440.10(1)(i)(iii)"}, T42, E42)[0] == "2021-11-16")

# L2: a public group self-insurer with no agency is Municipalities (all)
o = {"actor_raw": "the public group self-insurer", "agency": "Unspecified"}
check("L2 hit", ed.b157_agency(o) and o["agency"] == "Municipalities (all)" and o["jurisdiction"] == "local")
check("L2 near-miss (agency already found)", not ed.b157_agency({"actor_raw": "the public group self-insurer", "agency": "WCB"}))
check("L2 near-miss (other actor)", not ed.b157_agency({"actor_raw": "the chair", "agency": "Unspecified"}))

# L1: a moratorium sunset extension is summarised as the moratorium (2021-S1453 amends a chapter 'relating to moratoriums')
import json
law1 = next(l for l in json.load(open(HERE.parent / "data" / "signed" / "2021.json")) if l["key"] == "2021-S1453")
T1 = (HERE / "cache" / "text_marked" / "2021-S1453.txt").read_text()
E1 = {"effective_date": "2021-01-01", "rule": "immediately", "expires_date": None, "section_dates": []}
try:
    recs, _ = ed.sunset_extension_records(law1, T1, E1, [], {"obligations": []})
    check("L1 hit", bool(recs) and recs[0]["action_summary"].startswith("Continue the moratorium set by an earlier chapter"))
    recs2, _ = ed.sunset_extension_records(law1, T1.replace("moratori", "xxxxxxx"), E1, [], {"obligations": []})
    check("L1 near-miss (no moratorium)", bool(recs2) and recs2[0]["action_summary"].startswith("Continue the authority granted by an earlier chapter"))
except Exception as e:
    check("L1 ran: %r" % e, False)

print("%d passed, %d failed" % (passed, failed))
