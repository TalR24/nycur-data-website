"""Plain script: Dec 19 2026 kind fixes (B103, B86, B252, B59, B188, B38, B25, B248). Prints 'N passed, M failed'.
Skips the data-backed check when the text cache is absent."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
def kf(kind, quote, ctx="", lead=None, **o):
    rec = dict({"kind_list_item": bool(lead), "lead_in": lead or ""}, **o)
    return ed.kind_fixes_20261219(rec, kind, quote, ctx or quote, (0, 1) if lead else None, ""), rec
k, r = kf("power", "which in its discretion shall by regulation provide for the conversion", "the commission, which in its discretion [may] {{shall}} by regulation provide for the conversion")
check("B103 [may] {{shall}} makes a duty", k == "duty" and r.get("kind_fix") == "b103")
k, r = kf("power", "the commissioner may adopt rules", "the commissioner [may] {{shall}} adopt rules")
check("B103 needs shall in the quote", k == "power")
k, r = kf("power", "Each board must file a report with the governor by March first.")
check("B86 is off after its blind check (1/2, Dec 18 2026)", ed.APPLY_B86 is False)
check("B86 'if the board must' (subordinate) is left", kf("power", "The commissioner may waive the fee if the board must act first.")[0] == "power")
check("B86 'in the superintendent's judgment such refusal will' is left", kf("power", "in the superintendent's judgment such refusal will best promote the interests of the people")[0] == "power")
k, r = kf("power", "The provisions of this section shall be enforced concurrently by the director of a municipal consumer affairs office.")
check("B252 'shall be enforced concurrently by' is a duty", k == "duty" and r.get("kind_fix") == "b252")
k, r = kf("duty", "obligate the licensee to reimburse the adjoining owner for reasonable fees;", lead="5. The court, in granting a license, shall be authorized to:")
check("B59 'shall be authorized to:' lead keeps its item a power", k == "power" and r.get("kind_fix") == "b59")
k, r = kf("duty", "obligate the licensee to reimburse the adjoining owner;", lead="The court shall be authorized and directed to:")
check("B59 'authorized and directed' stays a duty", k == "duty")
k, r = kf("duty", "to accept gifts that the commission shall hold in trust;", lead="The commission shall have the following powers:")
check("B188 inner relative 'shall' under a power lead stays a power", k == "power" and r.get("kind_fix") == "b188")
k, r = kf("duty", "the commission shall publish the list;", lead="The commission shall have the following powers:")
check("B188 an item with its own shall is left", k == "duty")
k, r = kf("duty", "to file reports;", lead="The commission shall have the following powers and duties:")
check("B188 a powers-and-duties lead is left", k == "duty")
k, r = kf("power", "Such proposal shall be submitted in such a manner and form as may be prescribed by the conservation board of such town.")
check("B38 is off after its blind check (0/2, Dec 18 2026)", ed.APPLY_B38 is False)
check("B38 grant_only ignores 'as may be required'", not ed.grant_only("Otsego county shall fulfill its obligations as may be required by agreement"))
check("B38 a real may still grants", ed.grant_only("The board may adopt rules as may be required."))
check("B25 'may' inside a quoted requirement is not the grant", not ed.grant_only('include the following statement in prominent type "ONLY ENROLLED MEMBERS MAY VOTE'))
check("B25 a plain 'is hereby authorized to' is still a grant", ed.grant_only("The commissioner is hereby authorized to adopt rules."))
check("plain 'the commissioner may' power untouched", kf("power", "The commissioner may adopt rules.")[0] == "power")
check("plain 'shall' duty untouched", kf("duty", "The commissioner shall adopt rules.")[0] == "duty")
check("kept switches on, failed ones off (judge Dec 18 2026)", all(getattr(ed, n) for n in ("APPLY_B103", "APPLY_B252", "APPLY_B59", "APPLY_B188", "APPLY_B25")) and not any(getattr(ed, n) for n in ("APPLY_B86", "APPLY_B38", "APPLY_B248")))
cache = HERE.parent / "cache" / "text_marked" / "2025-A10698.txt"
if cache.exists():
    ed.EFFECTIVE.update(ed.effective_table([l for l in ed.signed_laws(sessions=[2025]) if l["key"] == "2025-A10698"]))
    d, p, _ = ed.build_records([l for l in ed.signed_laws(sessions=[2025]) if l["key"] == "2025-A10698"])
    r = {o["obligation_id"]: o for o in d + p}
    check("B248 2025-A10698 builds records", len(r) > 0)
    check("B248 powers carry no deadline", all(o.get("deadline_kind") in (None, "none") for o in p))
print(f"{P} passed, {F} failed")
