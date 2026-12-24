"""Dec 24 2026 (Tal): the methodology page stays true to the pipeline. The age of the last whole-page review is checked only in night_close."""
import copy, sys
from pathlib import Path
T = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(T / "quality"))
import methodology_check as mc

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)


f, page = mc.facts(), mc.PAGE.read_text(encoding="utf-8")
check("every fact is found in the code", "NOT FOUND" not in str(f) and len(f["drop_rules"]) > 40 and len(f["rule_switches"]) > 100)
check("the page states the current settings: %s" % mc.claims(f, page), not mc.claims(f, page))
check("nothing changed since the last review (run methodology_check.py check)", mc.main(["check", "--no-age"]) == 0)
g = copy.deepcopy(f); g["drop_rules"].append("new_rule"); g["settings"]["re-asks a night"] = "300"
d = mc.mg.diff(f, g, mc.SECTION)
check("a new rule and a new setting are both reported", len(d) == 2 and "new_rule" in d[0] and "300" in d[1])
check("a setting the page contradicts is caught", any(w == "re-ask cap" for w, _ in mc.claims(g, page)))
check("hand-verified never returns", any(w == "audited set" for w, _ in mc.claims(f, page + "a hand-verified set")))
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
