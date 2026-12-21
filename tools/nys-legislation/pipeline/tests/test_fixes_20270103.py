"""Night 20261221 (N0103_1 .. N0103_6): catch-all clause, county treasurer under N1231_8, cross-section duplicate_provision restore,
officer 'nothing herein shall preclude', 'shall remain liable ... prior to', 'may be amended annually thereafter'. One hit and one near-miss each."""
import sys, json
from pathlib import Path
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
if not (HERE / "cache" / "text_marked").is_dir():
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); sys.exit(0)
import extract_duties as ed
passed = failed = 0
def check(name, ok):
    global passed, failed
    if ok: passed += 1
    else: failed += 1; print("FAIL", name)

def rec(oid, quote, **kw):
    o = {"obligation_id": oid, "matter_id": "T-1", "quote": quote, "agency": "X", "kind": "duty", "recurrence": "ongoing", "deadline_kind": "none", "actor_raw": "the trust"}
    o.update(kw); return o

LAW = {"key": "T-1", "enactment_date": "2020-01-01"}

# N0103_1 catch-all
def run1(q):
    d = [rec("T-1-01", q)]; p = []
    ed.post_pass_n0103(LAW, d, p, ""); return d
check("1 hit: 'do any and all things necessary or convenient to carry out its functions'", run1("do any and all things necessary or convenient to carry out its functions, powers and duties under this article") == [])
check("1 hit: numbered list item", run1("17. to do any and all things necessary or convenient to carry out and exercise the powers given and granted by this article.") == [])
check("1 near-miss: a concrete duty kept", len(run1("the trust shall do all things required by section 5 of this article, including issuing permits")) == 1)
ed.APPLY_N0103_1 = False
check("1 switch off keeps the catch-all", len(run1("do any and all things necessary or convenient to carry out its functions")) == 1)
ed.APPLY_N0103_1 = True

# N0103_2 county treasurer under N1231_8
def run2(actor):
    o = rec("T-1-02", "each participant in the plan shall pay its respective share of the cost to the county treasurer, who shall pay the public group self-insurer", agency="Counties", actor_raw=actor)
    ed.EFFECTIVE.setdefault("T-1", {})
    ed.post_pass_20261231(LAW, [o], [], "")
    return o["agency"]
check("2 hit: county treasurer stays Counties", run2("the county treasurer") == "Counties")
check("2 near-miss: plan participant still Municipalities (all)", run2("each participant in the plan") == "Municipalities (all)")
ed.APPLY_N0103_2 = False
check("2 switch off relabels the treasurer", run2("the county treasurer") == "Municipalities (all)")
ed.APPLY_N0103_2 = True

# N0103_3 duplicate_provision restore across act sections
TEXT = "Section 1. The opening paragraph of paragraph (b-6).\n\nQ-ONE shall allow the existing corporation to become a professional corporation for geology.\n\n§ 2. The opening paragraph of paragraph (b-7).\n\nQ-ONE shall allow the existing corporation to become a design professional corporation for geology.\n\n§ 3. This act shall take effect immediately.\n"
Q1 = "the department shall allow the existing corporation to become a professional corporation for geology"
Q2 = "the department shall allow the existing corporation to become a design professional corporation for geology"
TEXT = TEXT.replace("Q-ONE", "the department", 2)
def run3(text, q_drop, q_keep):
    ed.DROPPED.clear(); ed.DROPPED_OBJS.clear()
    keep = rec("T-1-03", q_keep); lose = rec("T-1-01", q_drop)
    ed.drop(lose, "duplicate_provision", "overlaps T-1-03")
    d = [keep]
    ed.n0103_3_restore(LAW, d, [], text)
    return sorted(r["obligation_id"] for r in d), [x for x in ed.DROPPED if x["rule"] == "duplicate_provision"]
ids, left = run3(TEXT, Q1, Q2)
check("3 hit: spans in act sections 1 and 2 restore the drop", ids == ["T-1-01", "T-1-03"] and not left)
T2 = "Section 1. Heading.\n\nthe department shall allow the existing corporation to become a professional corporation for geology. The department shall allow the existing corporation to become a professional corporation for geology and nothing else.\n\n§ 2. This act shall take effect immediately.\n"
ids, left = run3(T2, "The department shall allow the existing corporation to become a professional corporation for geology and nothing else", "the department shall allow the existing corporation to become a professional corporation for geology")
check("3 near-miss: both spans in act section 1 stay dropped", ids == ["T-1-03"] and len(left) == 1)
ids, left = run3("", Q1, Q2)
check("3 near-miss: no section headings leaves the drop", ids == ["T-1-03"] and len(left) == 1)
check("3 act sections count only sequential headings", [n for _, n in ed.n0103_act_sections("§ 1. a\n§ 1503. b\n§ 2. c\n")] == [1, 2])
ed.APPLY_N0103_3 = False
d = [rec("T-1-03", Q2)]; ed.DROPPED.clear(); ed.DROPPED_OBJS.clear(); ed.drop(rec("T-1-01", Q1), "duplicate_provision", "x")
ed.post_pass_n0103(LAW, d, [], TEXT)
check("3 switch off keeps the drop", [r["obligation_id"] for r in d] == ["T-1-03"])
ed.APPLY_N0103_3 = True

# N0103_4 gate: officer directing
def gate(q):
    o = {"obligation_id": "T-1-04", "matter_id": "T-1", "quote": q, "quote_verified": True, "agency": "WCB", "kind": "power", "actor_raw": "the chair"}
    return ed.gate_record(o, q, False)
g = gate("nothing herein shall preclude the chair from directing that an underfunded public group self-insurer levy an assessment on its members as part of a plan for achieving fully funded status")
check("4 hit: chair directing an assessment is not dropped as savings_clause", not (g and g[0] == "savings_clause"))
g = gate("nothing herein shall preclude employees from receiving benefits under an existing collective bargaining agreement")
check("4 near-miss: employee clause is still savings_clause", bool(g) and g[0] == "savings_clause")
ed.APPLY_N0103_4 = False
g = gate("nothing herein shall preclude the chair from directing that an underfunded public group self-insurer levy an assessment on its members")
check("4 switch off drops it as savings_clause", bool(g) and g[0] == "savings_clause")
ed.APPLY_N0103_4 = True

# N0103_5 remain liable
def run5(q):
    d = [rec("T-1-05", q)]; ed.post_pass_n0103(LAW, d, [], ""); return d
check("5 hit: remain liable for claims made prior to", run5("the public group self-insurer, the county and each participant shall remain liable in the manner provided in the plan for claims made prior to the date on which the plan joins") == [])
check("5 near-miss: remain liable without a prior-claims limit is kept", len(run5("the contractor shall remain liable to the state for damage to the road")) == 1)
check("5 near-miss: claims made prior to without 'remain liable' is kept", len(run5("the comptroller shall pay claims made prior to the effective date of this act")) == 1)
ed.APPLY_N0103_5 = False
check("5 switch off keeps it", len(run5("the county shall remain liable for claims made prior to the date")) == 1)
ed.APPLY_N0103_5 = True

# N0103_6 annual amendment
def run6(q, rc="annual"):
    d = [rec("T-1-06", q, recurrence=rc)]; ed.post_pass_n0103(LAW, d, [], ""); return d[0]["recurrence"]
Q6 = "the committee shall establish, before the plan joins the group, a method, which may be amended annually thereafter, by which to apportion the cost"
check("6 hit: optional annual amendment is one-time", run6(Q6) == "one-time")
check("6 near-miss: 'shall be amended annually' stays annual", run6("the committee shall establish a method which shall be amended annually thereafter") == "annual")
check("6 near-miss: other recurrence untouched", run6(Q6, "ongoing") == "ongoing")
ed.APPLY_N0103_6 = False
check("6 switch off keeps annual", run6(Q6) == "annual")
ed.APPLY_N0103_6 = True

# real-law checks when the cache holds them
def txt(key):
    p = HERE / "cache" / "text_marked" / (key + ".txt")
    return p.read_text() if p.exists() else None
t = txt("2017-A10220")
if t is None: print("skip 2017-A10220 (no cached text)")
else:
    secs = ed.n0103_act_sections(t)
    check("2017-A10220 has act sections 1 to 4", [n for _, n in secs] == [1, 2, 3, 4])
t = txt("2023-S6410")
if t is None: print("skip 2023-S6410 (no cached text)")
else:
    check("2023-S6410 text holds the remain-liable clause", bool(ed.N0103_LIABLE.search(ed._plain_b(t))))
    check("2023-S6410 text holds the officer clause", bool(ed.N0103_4_OFFICER.search(ed._plain_b(t[t.find("nothing herein shall preclude"):]))))
print("%d passed, %d failed" % (passed, failed))
