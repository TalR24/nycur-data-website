"""Dec 14 2026 (B240): a duty moved to another body in amended text is a record (Tal ruling 2); a reprint whose only new matter is gender-neutral
wording, a conforming term or a renumbered citation is dropped. Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
if not (HERE.parent / "cache" / "text_marked").exists():
    print("skipped: cache absent")
    print("0 passed, 0 failed")
    sys.exit(0)
import extract_duties as ed  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

def gate(sent, quote=None):
    import re
    q = quote or re.sub(r"\[[^\[\]]*\]", " ", sent).replace("{{", "").replace("}}", "")
    q = " ".join(q.split())
    o = {"quote": q, "quote_verified": True, "agency": "X", "actor_raw": "the board", "kind_model": "duty"}
    g = ed.gate_record(o, sent, True)
    return g, o

old = ed.APPLY_B240
ed.APPLY_B240 = True
try:
    t1 = "The [commissioner] {{board}} shall issue a license to each qualified applicant within the county."
    g, o = gate(t1)
    check("transfer [commissioner] {{board}} kept", not g or g[0] not in ("reprinted_gender_neutral", "reprinted_name_swap", "reprinted_term_swap"))
    check("transfer recorded as holder_moved_b240", o.get("record_source") == "holder_moved_b240")
    check("transfer detector", ed.b240_transfer_in(t1) and not ed.b240_term_only(t1))
    t2 = "The commissioner shall notify [his] {{his or her}} designee of the decision."
    g, _ = gate(t2)
    check("his -> his or her dropped", bool(g) and g[0].startswith("reprinted"))
    check("his -> his or her term rule", ed.b240_term_only(t2))
    t3 = "The commissioner shall file the report required by [section 14] {{section 15}} of this article with the governor."
    check("citation renumber dropped", ed.b240_term_only(t3))
    g, _ = gate(t3)
    check("citation renumber gate drops", bool(g) and g[0].startswith("reprinted"))
    t4 = "The [department of motor vehicles] {{department}} shall issue each registration to the applicant."
    check("same-body rename is no transfer", not ed.b240_transfer_in(t4))
    g, _ = gate(t4)
    check("same-body rename stays dropped", bool(g) and g[0].startswith("reprinted"))
    t5 = "The commissioner shall inspect each facility {{and each school}} on a regular basis."
    check("braced new class not dropped by rule 2", not ed.b240_term_only(t5))
    t6 = "The commissioner shall report to the legislature [annually] {{by December 31, 2027}} on the program."
    check("braced new date not dropped by rule 2", not ed.b240_term_only(t6))
    ed.APPLY_B240 = False
    check("flag off: rule 2 gate silent", not (gate(t3)[0] and gate(t3)[0][0] == "reprinted_term_swap"))
finally:
    ed.APPLY_B240 = old
check("flag left off", ed.APPLY_B240 is False)

# B239: content sentences of a stored parent (Dec 14 2026)
old239 = ed.APPLY_B239
ed.APPLY_B239 = True
try:
    parent = "The department shall prepare and issue a report on the program."
    ctxq = lambda *qs: ed.B163_CTX.__setitem__("quotes", list(qs))
    c1 = "Such report shall include whether the program met its goals and the number of participants served."
    ctxq(parent, c1)
    g, _ = gate(c1)
    check("B239 content sentence dropped with stored report", bool(g) and g[0] == "content_of_parent")
    ctxq(c1)
    g, _ = gate(c1)
    check("B239 kept with no stored parent duty", not g or g[0] != "content_of_parent")
    c3 = "The report shall include the number of participants and shall be submitted to the governor by June 1."
    ctxq(parent, c3)
    g, _ = gate(c3)
    check("B239 kept with deadline and recipient", not g or g[0] != "content_of_parent")
    c4 = "The commissioner shall include in the report the number of participants served."
    ctxq(parent, c4)
    g, _ = gate(c4)
    check("B239 kept with official subject", not g or g[0] != "content_of_parent")
    ed.APPLY_B239 = False
    ctxq(parent, c1)
    g, _ = gate(c1)
    check("B239 flag off: silent", not g or g[0] != "content_of_parent")
finally:
    ed.APPLY_B239 = old239
    ed.B163_CTX["quotes"] = []
check("B239 flag left off", ed.APPLY_B239 is False)
_t = "The commission shall conduct a study of deaths in custody. Such study shall:\n1. Determine the number and causes of deaths;\n2. Assess the adequacy of services;\n3. Within one year the commission shall issue a report."
check("B241 a study topic under 'Such study shall:' is one record", ed.b241_study_topic("Determine the number and causes of deaths;", _t))
check("B241 an item with its own 'shall' stays", not ed.b241_study_topic("Within one year the commission shall issue a report.", _t))
check("B241 an official's list stays", not ed.b241_study_topic("Determine the fees;", "The commissioner shall:\n1. Determine the fees;"))
import json as _json, glob as _glob
_recs = []
for _f in _glob.glob(str(HERE.parent.parent / "data" / "duties" / "2025.json")):
    _recs = next(v for v in _json.load(open(_f)).values() if isinstance(v, list))
if _recs:
    _k = {}
    for _r in _recs:
        if _r["matter_id"] == "2025-S8394":
            _key = (_r["quote"], _r.get("agency"), _r.get("agency_unit"), _r.get("citation"))
            _k[_key] = _k.get(_key, 0) + 1
    check("B236 widened: 2025-S8394 has no duplicate records", _k and max(_k.values()) == 1)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
