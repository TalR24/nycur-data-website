"""X-18 (order contents) and X-19 (amount formulas), Tal, Dec 24 2026, and the compact long-law wave. Prints 'N passed, 0 failed'."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import extract_duties as ed
import long_wave as lw
passed = failed = 0
def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)
def rec(i, q, agency="Unified Court System", kind="duty"):
    return {"obligation_id": "2023-S1-%02d" % i, "matter_id": "2023-S1", "agency": agency, "actor_raw": "the court", "quote": q, "kind": kind}
def run(d, p=()):
    ed.DROPPED[:] = []
    d, p = list(d), list(p)
    ed.post_pass_x18_x19({"key": "2023-S1"}, d, p, "{{" + " ".join(r["quote"] for r in list(p) + d) + "}}")
    return [r["obligation_id"][-2:] for r in d]
make, has = "The court shall enter a final judgment in favor of the petitioner.", "Such judgment shall direct the administrator to apply the security."
check("contents go with the duty to make the judgment", run([rec(1, make), rec(2, has)]) == ["01"])
check("contents go with the power to make the order", run([rec(2, "Such order shall specify its effective date.")], [rec(1, "The court may issue an order of protection.", kind="power")]) == [])
check("contents alone are one record", run([rec(2, has)]) == ["02"])
check("another body's order is no parent", run([rec(1, make, agency="DOL"), rec(2, has)]) == ["01", "02"])
check("a mention of an earlier order is no parent", run([rec(1, "Upon the termination of any order issued under this section, the court shall return the license."), rec(2, "The order shall state that the license is revoked.")]) == ["01", "02"])
check("a share formula is no record", run([rec(1, "The state share shall be equal to eighty percent of the difference between the total cost and the federal aid.", "NYSDOT")]) == [])
check("a formula that names who computes it stays", run([rec(1, "The amount of aid shall be determined by the commissioner and shall equal the sum of the two payments.", "SED")]) == ["01"])
check("a limit on a body stays", run([rec(1, "The amount of the fee shall not exceed fifty dollars.", "DMV")]) == ["01"])
full = "RULES here.\n\n" + lw.META + "{\"print_no\": \"%s\"}\ntext of %s\n\nANSWER FORMAT: write ONLY a JSON object matching this schema to the exact path /x/results/%s.json (never any other folder):\n{\"type\": \"object\"}\n"
with tempfile.TemporaryDirectory() as t:
    t = Path(t); fs = []
    for n in ("A1__w1", "A1__w2"):
        (t / (n + ".txt")).write_text(full % (n, n, n)); fs.append(t / (n + ".txt"))
    r, made = lw.compact(fs, t / "out")
    a, b = r.read_text(), made[1].read_text()
    check("rules and schema are written once", a.startswith("RULES here.") and '{"type": "object"}' in a and "RULES here" not in b and "schema" not in b)
    check("a window keeps its law text and its own answer path", "text of A1__w2" in b and b.rstrip().endswith("/x/results/A1__w2.json"))
    (t / "A1__w3.txt").write_text((full % ("w3", "w3", "w3")).replace("RULES here.", "OLD rules."))
    try:
        lw.compact(fs + [t / "A1__w3.txt"], t / "o2"); check("packets with different rules are refused", False)
    except SystemExit:
        check("packets with different rules are refused", True)
S = [r for y in range(2009, 2027, 2) for r in json.load(open(ed.DATA / "duties" / ("%d.json" % y)))["obligations"]]
check("no amount formula is stored", not [r["obligation_id"] for r in S if ed.x19_formula(r)])
print("%d passed, %d failed" % (passed, failed)); sys.exit(1 if failed else 0)
