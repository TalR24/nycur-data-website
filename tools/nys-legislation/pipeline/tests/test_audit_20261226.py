"""Night 20261226: appointers dropped from membership lists, local opt-ins dropped as exemptions, a name cut at its own 'and', the Public Advocate,
and 'immediately except that sections N shall take effect D'."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import agency_resolve_nys as R  # noqa: E402
import effective_date as E  # noqa: E402
import extract_duties as N  # noqa: E402

DATA = HERE.parents[1] / "data"
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


MEMBERS = "The task force shall consist of eleven members as follows:"
check("superintendent keeps the seat", not N.q1_item("two non-voting members appointed by the superintendent from among the elected student leadership", MEMBERS))
check("an office keeps the seat", not N.q1_item("(vi) two members appointed by the office of fire prevention and control; and", MEMBERS))
check("a seat with no appointer is still part of the parent", N.q1_item("(vi) two members with experience in nursing; and", MEMBERS))

check("local option is a power", bool(N.V1_ADOPT_POWER.search("may be exempt from taxation by a municipality only if the governing body of such municipality, after public hearing, adopts a local law, ordinance or resolution providing therefor")))
check("a plain exemption is not", not N.V1_ADOPT_POWER.search("Real property owned by a corporation shall be exempt from taxation"))

o = {"agency": "Unspecified", "actor_raw": "the public advocate"}
check("public advocate", R.fix_resolvable_actor(o, N.NYC_BY) == "public_advocate" and o["jurisdiction"] == "nyc")
check("the utility advocate is someone else", R.fix_resolvable_actor({"agency": "Unspecified", "actor_raw": "the utility consumer advocate"}, N.NYC_BY) is None)

CL = "Section 1. Text.\n\n§ 7. This act shall take effect immediately except that the provisions of sections one, two, three, and four of this act shall take effect January 1, 2028."
e = E.parse_effective(CL, "2026-12-19")
check("the act takes its signing date", str(e["effective_date"]) == "2026-12-19")
check("the named sections wait", [x["effective_date"] for x in e["section_dates"]] == ["2028-01-01"])
e = E.parse_effective("§ 2. This act shall take effect January 1, 2028.", "2026-12-19")
check("a plain date is unchanged", str(e["effective_date"]) == "2028-01-01")

check("stored: 2017-S565 dates subdivision 2 apart from subdivision 1", {(r["citation"][-3:], r["effective_date"]) for d, k in (("duties", "obligations"), ("powers", "powers"))
      for r in json.load(open(DATA / d / "2017.json"))[k] if r["matter_id"] == "2017-S565" and "3556" in r["citation"]} == {("(1)", "2018-12-21"), ("(2)", "2019-04-20")})
stored = [r for d, k in (("duties", "obligations"), ("powers", "powers")) for y in (2009, 2021, 2025) for r in json.load(open(DATA / d / ("%d.json" % y)))[k]]
check("stored: no 'Office of Children'", not [r for r in stored if r["agency"] in ("Office of Children", "Family Services and the Department")])
check("stored: the public advocate is named", not [r for r in stored if r["actor_raw"].lower() == "the public advocate" and r["agency"] == "Unspecified"])
check("stored: 2025-S10626 is in force from its signing", json.load(open(DATA / "effective_dates" / "2025.json"))["2025-S10626"]["effective_date"] == "2026-12-19")
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
