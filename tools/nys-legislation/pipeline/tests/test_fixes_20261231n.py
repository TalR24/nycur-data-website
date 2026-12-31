"""Night 20261231: one unit has one name, a cost that may be amortized is one duty, and close_not_real.py sees a not-real verdict behind a real twin (B316)."""
import os
import sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "quality"))
import extract_duties as ed
import close_not_real as cnr

ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = (ok + 1, bad) if cond else (ok, bad + 1)
    if not cond:
        print("FAIL", name)


r = {"agency": "DHSES", "jurisdiction": "state", "agency_unit": "State Fire Administrator"}
ed.merge_agency_names([r])
check("the fire administrator heads the office", r["agency_unit"] == "Office of Fire Prevention and Control")
r = {"agency": "DOS", "jurisdiction": "state", "agency_unit": "State Fire Administrator"}
ed.merge_agency_names([r])
check("a unit is renamed only under its own agency", r["agency_unit"] == "State Fire Administrator")

LAW = {"key": "2099-S1"}
Q = "All past service costs shall be borne by the village of Clayton, and may be amortized over a period of five years."


def rec(i, q=Q, agency="Villages", unit="Village of Clayton", kind="duty"):
    return {"obligation_id": "2099-S1-%02d" % i, "matter_id": "2099-S1", "quote": q, "agency": agency, "agency_unit": unit, "kind": kind, "citation": "Section 3 of the act"}


d, p = [rec(1)], [rec(2, kind="power")]
ed.cost_and_amortize(LAW, d, p)
check("the power copy goes, the duty stays", len(d) == 1 and not p)
d, p = [], [rec(2, kind="power")]
ed.cost_and_amortize(LAW, d, p)
check("a power with no duty beside it stays", len(p) == 1)
d, p = [rec(1)], [rec(2, unit="Village of Lyons", kind="power")]
ed.cost_and_amortize(LAW, d, p)
check("another payer keeps its record", len(p) == 1)
q = "The board may be asked to pay and shall report."
d, p = [rec(1, q)], [rec(2, q, kind="power")]
ed.cost_and_amortize(LAW, d, p)
check("another sentence keeps both", len(p) == 1)

S = "The board and the commissioner may adopt rules."


def gold(i, status, agency=None, kind=None, src=None):
    e = {k: v for k, v in (("agency", agency), ("kind", kind)) if v}
    return {"gold_id": "g%d" % i, "status": status, "quote": S, "expected_fields": e, "disputed": False, "source": {"obligation_id": src}}


two = [rec(1, S, "DOH", None, "power"), rec(2, S, "DTF", None, "power")]
hit = cnr.hidden_items(two, [gold(1, "real", "DOH", "power"), gold(2, "not_real")])
check("the co-holder behind its twin is found", [r["obligation_id"] for _, r in hit] == ["2099-S1-02"])
check("the order of the records does not matter", [r["agency"] for _, r in cnr.hidden_items(two[::-1], [gold(2, "not_real"), gold(1, "real", "DOH", "power")])] == ["DTF"])
check("a kept verdict is closed", not cnr.hidden_items(two, [gold(1, "real", "DOH", "power"), gold(2, "not_real")], {"g2"}))
check("two real items cover two records", not cnr.hidden_items(two, [gold(1, "real", "DOH"), gold(3, "real", "DTF"), gold(2, "not_real")]))
check("a dropped record leaves nothing open", not cnr.hidden_items(two[:1], [gold(1, "real", "DOH", "power"), gold(2, "not_real")]))
check("no verdict, no claim", not cnr.hidden_items(two, [gold(1, "real", "DOH")]))
print("%d passed, %d failed" % (ok, bad))
