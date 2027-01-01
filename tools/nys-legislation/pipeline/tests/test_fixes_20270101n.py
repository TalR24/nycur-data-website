"""Night 20270101. B320: an act clause that ends in a colon keeps its lettered list, and nothing behind it. B321: a quote that stops before the verb carries the law's words for the act."""
import glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.dirname(HERE)
T = os.path.dirname(P)
sys.path.insert(0, P)
import effective_date as ed
import extract_duties as xd
import text_markup as tm

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


C = "§ 2. This act shall take effect immediately provided, however that:"
A, B = "(a) this act shall expire and be deemed repealed 10 years after such date; and", "(b) a supplier may treat the address as the place of use."
body = "\n\n".join(["Section 1. The county shall report.", C, A, B, "Fiscal note follows here.", "(a) a line of the note"])
check("the list is kept and the note is not", tm.trim_after_effective(body) == "\n\n".join(["Section 1. The county shall report.", C, A, B]))
mid = "\n\n".join([C, "(a) section one of this act shall take effect May 1, 2027;", "(b) section two of this act shall expire November 1, 2029.", "NOTE"])
check("an item after the last 'take effect' is kept", tm.trim_after_effective(mid).endswith("November 1, 2029."))
check("no colon, no list", tm.trim_after_effective("§ 2. This act shall take effect immediately.\n\n(a) a note") == "§ 2. This act shall take effect immediately.")
plain = "  S 2. This act shall take effect immediately provided, however that:\n  (a)  this  act shall expire and be deemed repealed 10 years after such\ndate; and\n  (b) a supplier may treat the address as the place of use.\n  FISCAL NOTE.--Pursuant to law:\n  (c) a line of the note\n"
check("the plain text gives the list back", tm.clause_list_from_plain("§ 1. X.\n\n" + C, plain) == "§ 1. X.\n\n" + "\n\n".join([C, A, B]))
whole = "§ 1. X.\n\n" + "\n\n".join([C, A, B])
check("a whole clause is unchanged", tm.clause_list_from_plain(whole, plain) == whole)
S = "2013-07-31"
p = lambda c, s=S: ed.parse_effective(c, s)
check("'beyond D, when upon such date this act shall expire' is the act's end", p(C + "\n\n(a) nothing contained in this act shall be construed so as to extend the provisions of this act beyond October 1, 2016, when upon such date this act shall expire and the provisions contained herein shall be deemed repealed.")["expires_date"] == "2016-10-01")
check("an end that depends on a condition has no date", p("§ 2. This act shall take effect immediately; and provided further that, if the lease has not been yet executed, this act shall expire and be deemed repealed either:\n\n(a) ten years after the effective date of this act; or\n\n(b) the date the university determines.")["expires_date"] is None)
r = p("§ 27. This act shall take effect immediately and shall be deemed to have been in full force and effect on and after June 1, 2012; provided, that:\n\n(a) sections fifteen, sixteen and seventeen of this act shall be deemed to have been in full force and effect on and after December 28, 2010.")
check("a date for a list of sections is not the act's: %s" % r["retroactive_to"], r["retroactive_to"] == "2012-06-01" and any(x.get("retroactive_to") == "2010-12-28" and "fifteen, sixteen and seventeen" in x["applies_to"] for x in r["section_dates"]))
r = p("§ 7. This act shall take effect immediately, provided that sections one and two of this act shall take effect on the ninetieth day after it shall have become a law and sections four and five of this act shall be deemed to have been in full force and effect on and after April 1, 2013.")
check("only the nearest list of sections takes the date", any(x.get("retroactive_to") == "2013-04-01" and x["applies_to"].startswith("sections four and five") for x in r["section_dates"]))
cut = []
for f in glob.glob(os.path.join(T, "data", "effective_dates", "20??.json")):
    cut += [k for k, v in json.load(open(f)).items() if isinstance(v, dict) and (v.get("raw_clause") or "").rstrip().endswith(":")]
check("no stored act clause ends at a colon: %s" % cut[:5], not cut)
eff = json.load(open(os.path.join(T, "data", "effective_dates", "2009.json")))
check("2009-S2861 expires ten years after it took effect: %s" % eff["2009-S2861"]["expires_date"], eff["2009-S2861"]["expires_date"] == "20%d%s" % (int(eff["2009-S2861"]["effective_date"][2:4]) + 10, eff["2009-S2861"]["effective_date"][4:]))

r = {"agency": "Unspecified", "actor_raw": "The state fire administrator", "actor_unresolved": True, "enactment_date": "2013-10-23"}
check("the state fire administrator is the division's fire office", xd.state_fire_office(r) and (r["agency"], r["agency_unit"]) == ("DHSES", xd.OFPC) and "actor_unresolved" not in r)
r = {"agency": xd.OFPC, "actor_raw": "The task force", "agency_unit": "Volunteer Task Force", "enactment_date": "2022-12-28"}
check("a body inside the office keeps its name", xd.state_fire_office(r) and (r["agency"], r["agency_unit"]) == ("DHSES", "Volunteer Task Force"))
check("before 2010 the office was in the Department of State", not xd.state_fire_office({"agency": "DOS", "actor_raw": "state fire administrator", "enactment_date": "2009-07-28"}))
check("another holder is left alone", not xd.state_fire_office({"agency": "Fire districts", "actor_raw": "the state Fire administrator", "enactment_date": "2010-06-22"}))
r = {"agency": "Prosecutorial Agency", "actor_raw": "prosecutorial agency", "jurisdiction": "state"}
check("a class of prosecutors is no named body", xd.bl1229_holder(r) == "police_class" and r["agency"] == "Unspecified")
r = {"agency": "Designated Lead Agency", "actor_raw": "the designated lead agency", "jurisdiction": "state"}
check("the lead agency for diversion is the county's", xd.bl1229_holder(r) and (r["agency"], r["jurisdiction"]) == ("Counties", "local"))
check("generic words are no unit", all(xd.CLASS_UNIT.match(u) for u in ("Designated School District", "No School District", "Superintendent Eligible School District", "Of Trustees of Each Participating Library")))
check("a named district stays a unit", not any(xd.CLASS_UNIT.match(u) for u in ("East Ramapo Central School District", "Special Act School District", "City School District of the City of Albany")))
CT = {"agency": "Unified Court System", "agency_unit": None}
ban = {**CT, "obligation_id": "x-2", "quote": "No court shall accept for filing any petition to commence an eviction proceeding unless the petitioner files an affidavit of service"}
main = {**CT, "obligation_id": "x-1", "quote": "the court shall stay the eviction proceeding when the petitioner files no affidavit of service"}
check("a ban on accepting a filing orders the court", len(xd.drop_conditions([dict(main), dict(ban)])) == 2)
import tempfile
from pathlib import Path
import rejected_answers as ra
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / "2019" / "results"
    d.mkdir(parents=True)
    (d / "2019-S1.json").write_text("{")
    (d / "2019-S2.json").write_text(json.dumps({"obligations": [{"recurrence": ["hemp growers"]}]}))
    check("an answer the ingest refuses is found and set aside", [f.name for f in ra.requeue(tmp)] == ["2019-S1.json", "2019-S2.json"] and not list(d.glob("*.json")) and ra.rejected(tmp) == [])
import agency_resolve_nys as an
T2 = "Section 1. The court shall translate the form for the city of New York.\n\n§ 2. The assessor shall extend the exemption."
r = {"agency": "Assessors (local)", "actor_raw": "the assessor", "quote": "The assessor shall extend the exemption.", "law_title": "Relates to evictions"}
check("a city named in another section is not the assessor's", not an.fix_local_assessor_r20(dict(r), T2) and an.fix_local_assessor_r20(dict(r, quote="The court shall translate the form"), T2))
names = {r["obligation_id"] for kind, name in (("duties", "obligations"), ("powers", "powers")) for f in glob.glob(os.path.join(T, "data", kind, "20??.json")) for r in json.load(open(f))[name] if r["agency"] == xd.OFPC}
check("one name in the data: %s" % sorted(names)[:5], not names)

stop = []
for kind, name in (("duties", "obligations"), ("powers", "powers")):
    for f in glob.glob(os.path.join(T, "data", kind, "20??.json")):
        for r in json.load(open(f))[name]:
            q = " ".join(r["quote"].split())
            m = re.search(r"\b(?:shall|may), (?:in the case of|unless|upon|subject to|notwithstanding|within|after|if|where)\b(?! written notice)([^,.;:]*):?$", q)
            m = m if m and not re.search(r"\b(?:shall|may) \w", q[:m.start()]) else None
            if (m or re.search(r"limitations on private sales of bonds(?: provided(?: by(?: law)?)?)?$", q)) and not r.get("quote_lead") and r.get("quote_lead_place") != "outside":
                stop.append(r["obligation_id"])
check("no quote stops before its verb without the law's words for the act: %s" % stop[:12], not stop)

print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
