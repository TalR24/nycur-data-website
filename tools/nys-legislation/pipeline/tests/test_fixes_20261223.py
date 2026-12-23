"""Plain script: Dec 23 2026 long-law fixes (B272 leftovers, B273). Prints 'N passed, M failed'."""
import glob, json, os, re, sys, tempfile
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import extract_duties as ed
import next_packet_batch as n

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

# B273: a per-session ingest keeps the other sessions' long laws
with tempfile.TemporaryDirectory() as t:
    p = Path(t) / "deferred_long.json"
    check("no file yet: only this run's laws", ed.merge_deferred_long([{"key": "2023-S1"}], [2023], p) == [{"key": "2023-S1"}])
    p.write_text(json.dumps({"laws": [{"key": "2021-S854"}, {"key": "2023-S1"}, {"key": "2023-S2"}]}))
    got = [x["key"] for x in ed.merge_deferred_long([{"key": "2023-S2"}], [2023], p)]
    check("other sessions kept, own session replaced", got == ["2021-S854", "2023-S2"])
    check("session given as text works", [x["key"] for x in ed.merge_deferred_long([], ["2023"], p)] == ["2021-S854"])
    check("full run replaces the file", ed.merge_deferred_long([{"key": "2009-A1"}], None, p) == [{"key": "2009-A1"}])

live = [x["key"] for x in json.load(open(ed.DATA / "deferred_long.json"))["laws"]]
check("live list spans more than one session", len({k[:4] for k in live}) > 1 or len(live) < 5)
check("live list has no duplicates", len(live) == len(set(live)))

# B272: a law deferred only because its re-ask is too long is never drawn by the long path unless long_reask is on
check("deferral reason is recognised", bool(n.LONG_REASK_ONLY.search("re-ask too long for one pass (over 60000 bytes): read window by window")))
check("a first read that was too long still draws", not n.LONG_REASK_ONLY.search("night 20261101: skipped as too long (90-120 KB); read window by window"))
if (n.PACKETS / "2025").is_dir():
    ds = {x["key"] for x in json.load(open(ed.DATA / "deferred_skipped.json"))["laws"] if n.LONG_REASK_ONLY.search(x.get("reason", ""))}
    check("no re-ask-only law among the long candidates", not ds & {c["key"] for c in n.long_candidates()})
    # standing check: window answers moved to results_prev are always replaced by a complete set (18 laws were not, Dec 21-23 2026)
    half = set()
    for f in glob.glob(str(n.PACKETS / "20*" / "long" / "results_prev" / "*" / "*__w*.json")):
        k = os.path.basename(f).split("__w")[0]
        d = n.PACKETS / k[:4] / "long"
        if len(list((d / "results").glob(k + "__w*.json"))) < len(list(d.glob(k + "__w*.txt"))):
            half.add(k)
    check("no law left half restarted: %s" % sorted(half)[:5], not half)

# N1223_1 and N1223_2
def rec(i, agency, actor, quote, **k):
    return dict({"obligation_id": "2023-S1-%02d" % i, "matter_id": "2023-S1", "agency": agency, "actor_raw": actor, "quote": quote, "kind": "duty", "extends_existing": False}, **k)
def run(*rs):
    d = [dict(r) for r in rs]; ed.post_pass_n1223({"key": rs[0]["matter_id"]}, d, [], ""); return d
r = run(rec(1, "Cities", "the district", "then the district shall not proceed", actor_resolved_model="city school district of the city of Buffalo", agency_unit="City of Buffalo"))[0]
check("the district of a named city is its school district", (r["agency"], r["agency_unit"]) == ("School districts", "Buffalo City School District"))
r = run(rec(1, "Cities", "a city school district located in a city of one million or more inhabitants", "shall", actor_resolved_model="city school district of the city of new york"))[0]
check("New York City's school district is NYCPS", r["agency"] == "NYCPS")
check("a mixed list of local governments stays", run(rec(1, "Cities", "a city, county or school district", "shall not"))[0]["agency"] == "Cities")
check("a bare district with no school named stays", run(rec(1, "Cities", "the district", "the district shall", actor_resolved_model="improvement district"))[0]["agency"] == "Cities")
r = run(rec(1, "County Treasurer of Such County", "the county treasurer of such county", "with respect to the county of Chenango, to the county treasurer of such county"))[0]
check("a county officer is the county", (r["agency"], r["agency_unit"]) == ("Counties", "County of Chenango"))
ed.DROPPED[:] = []
check("a passive clause as its own actor is dropped", run(rec(1, "Unspecified", "Guidance shall be issued", "Guidance shall be issued for state agencies"), rec(2, "DOH", "the department", "the department shall"))[0]["obligation_id"].endswith("02"))
check("an extended passive sentence stays", len(run(rec(1, "Unspecified", "All such lands shall be ceded", "All such lands shall be ceded", extends_existing=True))) == 1)
check("an unnamed but real actor stays", len(run(rec(1, "Unspecified", "the hearing officer", "the hearing officer shall be guided"))) == 1)
r = rec(1, "Unspecified", "he or she shall be brought before the appropriate court", "he or she shall be brought before the appropriate court within seventy-two hours or the next day the court is in session, whichever is sooner"); r["matter_id"] = "2011-A55"
check("the gold-confirmed clause stays", len(run(r)) == 1)
stored = [r for y in range(2009, 2027, 2) for k, kk in (("duties", "obligations"), ("powers", "powers")) for r in json.load(open(ed.DATA / k / ("%d.json" % y)))[kk]]
check("no city school district is stored under Cities", not [r["obligation_id"] for r in stored if r["agency"] == "Cities" and (r.get("actor_raw") or "").lower() in ("the city school district", "city school district")])
check("no county officer is its own agency", not [r["obligation_id"] for r in stored if ed.N1223_COUNTY_OFFICER.match(r["agency"] or "")])

# a restored record receives its own correction, and moves lists on a kind fix
ed.RECHECK_LOADED[0] = True
ed.RECHECK_BY_LAW["1999-S1"] = [("t", {"law": "1999-S1", "quote": "To adopt and use a seal.", "actor_raw": "the partnership", "drop": False, "fixes": {"kind": "power"}})]
d = [rec(1, "Unspecified", "the partnership", "To adopt and use a seal.", restored_by="audit_confirmed_miss"), rec(2, "DOH", "the department", "The department shall report.")]; pw = []
ed.apply_fixes_to_restored({"key": "1999-S1"}, "", d, pw)
check("restored record fixed and moved to powers", [o["obligation_id"][-2:] for o in d] == ["02"] and len(pw) == 1 and pw[0]["kind"] == "power")
del ed.RECHECK_BY_LAW["1999-S1"]

# rulings are pinned to the sentence they were made about
Q = HERE.parent / "quality"
pins = json.load(open(Q / "override_quotes.json")); ov = json.load(open(Q / "gold_overrides.json"))
n_rul = sum(len(ov.get(k) or {}) for k in ("records", "kept_not_real", "ruled_out_gold_ids", "recheck_field_fixes", "recheck_links"))
check("at least 9 in 10 rulings are pinned (%d of %d)" % (len(pins), n_rul), len(pins) >= 0.9 * n_rul)
gi = {i["gold_id"]: i for l in json.load(open(Q / "gold.json"))["laws"].values() for i in l["items"]}
check("a slipped ruling no longer applies (2021-S4323-03)", "2021-S4323-03" not in gi or "minority leader" not in gi["2021-S4323-03"]["quote"] or gi["2021-S4323-03"]["status"] == "real")

print("%d passed, %d failed" % (passed, failed))
