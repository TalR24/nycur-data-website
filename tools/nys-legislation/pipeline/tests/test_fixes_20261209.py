"""Plain script: Dec 9 2026 fixes (B214 partial-clause connectors). Prints 'N passed, M failed'."""
import json, glob, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import extract_duties as ed  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
for t, want in [
    ("§ 3. This act shall take effect immediately, except that section one of this act shall take effect on the same date and in the same manner as chapter 426", "section one of this act"),
    ("§ 6. This act shall take effect immediately and sections one and two of this act shall take effect on the same date and in the same manner as a chapter", "sections one and two of this act"),
    ("§ 12. This act shall take effect immediately, provided, however, that: (a) section one of this act shall take effect on the same date and", "section one of this act"),
    ("§ 3. This act shall take effect immediately, provided that section one of this act shall take effect on the same date", "section one of this act")]:
    m = ed.B202_PARTIAL.match(t)
    check("B214 partial connector: " + t[30:70], bool(m) and m.group(1) == want)
check("B214 a plain 'same date as' clause is not partial", not ed.B202_PARTIAL.match("§ 2. This act shall take effect on the same date and in the same manner as chapter 4"))
eds = {}
for f in glob.glob(str(HERE.parent.parent / "data" / "effective_dates" / "2025.json")):
    d = json.load(open(f)); L = d.get("laws", d) if isinstance(d, dict) else d
    eds.update(L if isinstance(L, dict) else {x["key"]: x for x in L})
if "2025-S8827" in eds:
    e = eds["2025-S8827"]
    check("B214 2025-S8827 takes its signing date, sections one and two the chapter's", e["effective_date"] == "2026-02-13"
          and any(x.get("applies_to") == "sections one and two of this act" for x in e.get("section_dates") or []))
else:
    print("skipped: data absent")
check("B215 'the provisions of sections one, two and four' is a whole-section entry", ed._section_set("the provisions of sections one, two and four of this act") == {1, 2, 4})
check("B215 'the amendments to X made by section two' dates one provision, not the act section", ed._section_set("the amendments to subdivision 2 of section 212 of the judiciary law made by section two of this act") == set())
print(f"{P} passed, {F} failed")
