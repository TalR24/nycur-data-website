"""Night 20261227: vacancy clauses with no deadline (B291), clipped quotes widened (B290), a fix tied to its citation (B292)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as N  # noqa: E402

DATA = HERE.parents[1] / "data"
ok = bad = 0


def check(name, cond):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    if not cond:
        print("FAIL", name)


V = N.b291_vacancy
check("a named appointer and no deadline", V("Where a vacancy occurs in a position appointed by a borough president, the borough president shall appoint a member to serve the remainder of the unexpired term."))
check("filled for the unexpired term", V("A vacancy shall be filled by the appointing officer for the remainder of the term."))
check("a deadline keeps the duty", not V("Any vacancy shall be filled by appointment by the appropriate appointing authority within ninety days of such vacancy."))
check("a process to run keeps the duty", not V("Where a vacancy occurs in a position elected by parents, the chancellor shall develop a process for parents to select a member to serve the remainder of the unexpired term."))
check("a special election keeps the duty", not V("the governor shall make proclamation of a special election to fill such office within ten days of the occurrence of a vacancy"))
check("hiring staff is not a board seat", not V("Any remaining vacancies shall be filled by the receiver in consultation with the staffing committee."))

W = "Vacancies shall be filled for an unexpired term by the city-wide council, pursuant to a process developed by the chancellor"
check("a council filling its own seats", V(W, "the city-wide council"))
check("the chancellor's process stays", not V(W, "the chancellor"))


def holder(actor, agency="Unspecified"):
    o = {"agency": agency, "actor_raw": actor, "jurisdiction": "state"}
    N.local_bodies(o)
    return o["agency"], o["jurisdiction"]


check("local board of elections", holder("the local board of elections", "Local Board of Elections") == ("Boards of elections", "local"))
check("each county or city board of elections", holder("each county or city board of elections") == ("Boards of elections", "local"))
check("the State board keeps its own name", holder("the state board of elections", "State Board of Elections")[0] == "State Board of Elections")
check("library district inspectors are someone else", holder("the chairperson, election inspectors and ballot clerks")[0] == "Unspecified")
for a in ("each borough president of the city of New York", "the Manhattan borough president", "the borough president where the Aqueduct property is located"):
    o = {"agency": "Unspecified", "actor_raw": a}
    check(a, N.agency_resolve_nys.fix_resolvable_actor(o, N.NYC_BY) == "m15_borough_president")

T = "§ 1. {{The county shall furnish the division and the national system, with copies of fingerprints and other identifying data.}}\n\n§ 2. Other text."
N.QUOTE_WIDEN.clear(); N.QUOTE_WIDEN.update({None: None, "2099-S1": {N._rc_key("with copies of fingerprints and other identifying data", "the county"): {
    "old": "with copies of fingerprints and other identifying data", "new": "The county shall furnish the division and the national system, with copies of fingerprints and other identifying data."}}})
r = [{"quote": "with copies of fingerprints and other identifying data", "actor_raw": "the county"}, {"quote": "with copies of fingerprints and other identifying data", "actor_raw": "the town"}]
N.widen_quotes({"key": "2099-S1"}, r, T)
check("the quote shows who must act", r[0]["quote"].startswith("The county shall furnish") and r[0]["quote_original"].startswith("with copies"))
check("another holder's record is left alone", "quote_widened" not in r[1])
r = [{"quote": "with copies of fingerprints and other identifying data", "actor_raw": "the county"}]
N.widen_quotes({"key": "2099-S1"}, r, "§ 1. {{The town may keep records.}}")
check("wording that is not in the law is refused", "quote_widened" not in r[0])
N.QUOTE_WIDEN.clear()

q = "The revenues so certified shall be deposited by the state comptroller"
N.RECHECK_LOADED[0] = True
N.RECHECK_BY_LAW["2099-S2"] = [("x", {"law": "2099-S2", "quote": q, "actor_raw": "the state comptroller", "citation": "§ 2", "drop": True, "fixes": {}})]
d = [{"obligation_id": "2099-S2-0%d" % i, "quote": q, "actor_raw": "the state comptroller", "citation": "§ %d" % i} for i in (1, 2)]
N.apply_recheck_fixes({"key": "2099-S2"}, "", (d, []))
check("a fix with a citation drops that section's record only", [o["obligation_id"] for o in d] == ["2099-S2-01"])

W = json.load(open(DATA / "quote_widen.json"))["records"]
check("every widened quote is new wording of 60 words at most", all(len(w["new"].split()) <= 60 and w["new"] != w["old"] for w in W))
D = [r for k, n in (("duties", "obligations"), ("powers", "powers")) for f in sorted((DATA / k).glob("20??.json")) for r in json.load(open(f))[n]]
left = [r["obligation_id"] for r in D if V(r["quote"], r["actor_raw"])]
check("no stored vacancy clause without a deadline %s" % left[:5], not left)
n = sum(1 for r in D if r.get("quote_widened"))
check("the judged quotes reached the stored records (%d of %d)" % (n, len(W)), n >= 0.95 * len(W))
print("%d passed, %d failed" % (ok, bad))
sys.exit(1 if bad else 0)
