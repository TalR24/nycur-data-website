"""Dec 24 2026 (Tal): the two Council methodology pages stay true to their pipelines. Run: python3 tools/legislation/pipeline/tests/test_methodology_current.py
The age of the last whole-page review is not a CI failure: the monthly quality report and the State night close report it."""
import copy, sys, tempfile
from datetime import date
from pathlib import Path
L = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(L / "quality"))
import methodology_check as mc
import methodology_guard as mg

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)


check("both pages reviewed since the last pipeline change", mc.main(["check", "--no-age"]) == 0)
for k, (fn, sections) in mc.PAGES.items():
    facts, claims = fn()
    check(k + ": every section's fact is read from the code", set(facts) == set(sections) and all(facts.values()))
    check(k + ": the page agrees with the code: %s" % claims, not claims)
    g = copy.deepcopy(facts); mod = next(n for n in g if n.endswith(".py")); g[mod]["a_new_rule"] = "x"
    d = mg.diff(facts, g, sections)
    check(k + ": a new function is named with its section", len(d) == 1 and "a_new_rule added" in d[0] and sections[mod] in d[0])
check("hand-verified never returns", mc.common("a hand-verified set", {"schedules": {"refresh": ["1 1 1 * *"]}}))
check("a moved refresh day is caught", mc.common("", {"schedules": {"refresh": ["1 1 5 * *"]}}))

with tempfile.TemporaryDirectory() as t:
    p = Path(t) / "m.py"
    p.write_text('X = 1\ndef f():\n    """Doc."""\n    # note\n    return 1\n'); a = mg.code_units(p)
    p.write_text('X = 1  # why\n\ndef f():\n    """Other doc."""\n    return 1\n'); b = mg.code_units(p)
    p.write_text('X = 1\ndef f():\n    return 2\n'); c = mg.code_units(p)
    check("comments and docstrings are not changes", a == b)
    check("a changed rule is", a["f"] != c["f"] and a["X"] == c["X"])
    st = Path(t) / "s.json"
    check("a review needs a real note", mg.stamp(st, {"m": 1}, {"m": "x"}, [], "ok", True) and not st.exists())
    check("a review is recorded", mg.stamp(st, {"m": 1}, {"m": "x"}, [], "read the whole page today", True) == [])
    s = mg.load_state(st)
    check("current after a review", mg.check(s, {"m": 1}, {"m": "x"}, []) == [])
    s["last_full_review"] = "2026-01-01"
    check("an old whole-page review is due", len(mg.check(s, {"m": 1}, {"m": "x"}, [], today=date(2026, 2, 5))) == 1)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
