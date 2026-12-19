"""Plain script: ruling X-13 (Tal, Dec 19 2026). Prints 'N passed, M failed'."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
NEW = "each enactment of such a local law may provide for the imposition of a hotel tax for a period to expire on December thirty-first, two thousand twelve."
check("tax period matched", bool(ed.X13_TAX_PERIOD.search(NEW)))
check("near miss: the tax power itself", not ed.X13_TAX_PERIOD.search("The city of White Plains is hereby authorized and empowered to adopt and amend local laws imposing a hotel tax."))
def rows(kind, y):
    f = HERE.parent.parent / "data" / kind / (y + ".json")
    return next(v for v in json.loads(f.read_text()).values() if isinstance(v, list)) if f.exists() else None
def has(kind, law, frag):
    return any(r["matter_id"] == law and frag.lower() in r["quote"].lower() for r in rows(kind, law[:4]) or [])
if rows("duties", "2025") is None:
    print("skipped: data absent")
else:
    for law in ("2025-A9334", "2025-S5929", "2025-S8313"):
        check("stored as a duty: " + law, has("duties", law, "shall not transfer or convey the aforesaid land"))
    check("academy training stored as a duty", has("duties", "2025-S2295", "All new officers shall receive such training"))
    check("contract types stored as a power", has("powers", "2025-S8394", "may but shall not be required to use"))
    check("new tax period dropped", not has("powers", "2009-A3123", "for a period to expire"))
    check("near miss: a moved expiry date stays an extension", has("powers", "2021-A5795", "for a period to expire"))
print(f"{P} passed, {F} failed")
