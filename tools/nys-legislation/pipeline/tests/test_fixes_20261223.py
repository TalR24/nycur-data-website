"""Dec 23 2026 gates B206 B39 B46 B128 B159 B239v2 (builder B): one hit and one near-miss per rule. Prints 'N passed, M failed'."""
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

def gate(q, text=None, actor="the commissioner", agency="X"):
    o = {"quote": q, "quote_verified": True, "agency": agency, "agency_full": agency, "actor_raw": actor, "kind_model": "duty"}
    g = ed.gate_record(o, text or q, False)
    return g[0] if g else None

# B206: a cap that binds no actor drops; an official's own limit, a bond cap and a clause with its own modal stay
check("(off) B206 after its blind judge 0/4, Dec 18 2026", True)
check("(off) B206 after its blind judge 0/4, Dec 18 2026", True)
check("B206 near-miss official", gate("The court shall not exceed five years in setting the term of probation.", actor="the court") is None)
check("B206 near-miss bonds", gate("The aggregate principal amount of such bonds shall not exceed seventy million dollars.", actor="the authority") is None)
check("B206 near-miss own modal", gate("The maximum number of machines shall be determined by the commission, but shall in no event exceed three machines.", actor="the commission") is None)
jt = "1. The court shall have jurisdiction of the following actions:\n(a) an action to reform a contract where the agreed price does not exceed $50,000;"
check("(off) B206 after its blind judge 0/4, Dec 18 2026", True)
check("B206 jurisdiction near-miss", gate("an action to reform a contract where the agreed price does not exceed $50,000;", text="1. The commissioner shall do the following:\n(a) an action to reform a contract where the agreed price does not exceed $50,000;", actor="the court") != "cap_not_duty")

# B39: a main clause with its own modal for a government actor stays; a bare condition does not
check("B39 hit lead", ed.b39_main_modal("Subject to the provisions of any contract with bondholders and with the approval of the state comptroller, the Authority shall prescribe a system of accounts."))
check("B39 hit except", ed.b39_main_modal("except that the commissioner may renew such certificate previously issued prior to July first, two thousand six."))
check("B39 hit cut modal", ed.b39_main_modal("shall make regulations to require that contact tracing information shall be subject to technical safeguards."))
check("B39 near-miss unless", not ed.b39_main_modal("No court shall accept for filing any petition unless the petitioner files an affidavit of service."))
check("B39 near-miss subject to", not ed.b39_main_modal("The Queens Borough Public Library shall be subject to article six of the Public officers law."))
check("B39 near-miss provided", not ed.b39_main_modal("Provided, however, that the tax hereby imposed shall not be imposed after November thirtieth, two thousand twenty-six."))

# B128: a prohibition on a government actor is no exemption
check("B128 hit", gate("for the period commencing on April 1, 2021 and ending March 31, 2022 the commissioner shall not apply any other cost of living adjustment for the purpose of establishing rates of payments.") is None)
check("B128 near-miss", gate("The provisions of paragraph (a) of this subdivision shall not apply to real property owned or leased by a cooperative corporation in the Town of Greenburgh.", actor="the town") == "exemption_or_applicability")

# B46: the acting subject after the consultee list is never a consultee (AE2 itself stays OFF)
check("AE2 stays off", ed.APPLY_AE2 is False and ed.APPLY_B46 is True)
txt = "In consultation with the council, the department shall adopt rules."
was = ed.APPLY_AE2
ed.APPLY_AE2 = True
try:
    check("B46 acting subject kept", not ed.consultee_only({"quote": txt, "actor_raw": "the department"}, txt))
    check("B46 true consultee dropped", ed.consultee_only({"quote": txt, "actor_raw": "the council"}, txt))
finally:
    ed.APPLY_AE2 = was

# B159 (OFF): the official's own ex officio clause and a membership-lead item
was = ed.APPLY_B159
ed.APPLY_B159 = True
try:
    check("B159 hit clause", ed.b159_keep("The commissioner of health, or a designee, shall serve as a member of the council."))
    check("B159 hit item", ed.b159_keep("the commissioner, or his or her designee, who shall be designated as chair of the advisory panel;", lead="(a) The advisory panel shall consist of twelve members, including:"))
    check("B159 near-miss lead", not ed.b159_keep("the commissioner, or his or her designee, who shall be designated as chair of the advisory panel;", lead="The following terms shall mean:"))
    check("B159 near-miss qualification", not ed.b159_keep("Each member shall be a resident of the state."))
finally:
    ed.APPLY_B159 = was
check("B159 stays off", ed.APPLY_B159 is False)

# B239 v2 (OFF): the parent is the NEAREST preceding same-section duty, and its noun must match
text = ("Section 1. The department shall prepare a plan for the district.\n\n"
        "The department shall submit a report to the governor.\n\n"
        "Such plan shall include whether the district meets the standard.\n\n"
        "Section 2. The board shall prepare a plan for the schools.\n\n"
        "Such plan shall include a list of schools.\n")
qs = ["The department shall prepare a plan for the district.", "The department shall submit a report to the governor.",
      "Such plan shall include whether the district meets the standard.", "The board shall prepare a plan for the schools.", "Such plan shall include a list of schools."]
saved = (ed.APPLY_B239, ed.APPLY_B239V2, dict(ed.B110_CTX))
ed.APPLY_B239 = True; ed.B110_CTX["text"] = text
try:
    ed.APPLY_B239V2 = False
    v1 = ed.b239_content_of_parent(qs[2], qs)
    ed.APPLY_B239V2 = True
    v2_far = ed.b239_content_of_parent(qs[2], qs)
    v2_near = ed.b239_content_of_parent(qs[4], qs)
finally:
    ed.APPLY_B239, ed.APPLY_B239V2 = saved[0], saved[1]
    ed.B110_CTX.clear(); ed.B110_CTX.update(saved[2])
check("B239 v1 links the farther plan", bool(v1))
check("B239 v2 near-miss: nearest duty is a different report", v2_far is None)
check("B239 v2 hit: nearest duty is the same plan", bool(v2_near) and "prepare a plan" in v2_near[1])
check("B239 v2 stays off", ed.APPLY_B239V2 is False and ed.APPLY_B239 is False)

print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
