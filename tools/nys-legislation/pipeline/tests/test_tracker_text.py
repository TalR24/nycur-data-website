"""Dec 24 2026 (Tal): no tracker page or member email carries wording that goes stale. Run this file; it prints 'N passed, 0 failed'."""
import sys
from pathlib import Path
REPO = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
sys.path.insert(0, str(REPO / "pipeline"))
import tracker_text as tt

passed = failed = 0


def check(name, ok):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    if not ok:
        print("FAIL:", name)


probs, n = tt.check("nys")
for p in probs:
    print(p)
check("pages and emails were found", n > 5)
check("no wording goes stale", not probs)
check("a stale phrase is caught", tt.find("x/index.html", "The 2025 session has had one audit so far.") and tt.find("x/index.html", "Read in November 2026."))
check("build-filled text is skipped", not tt.find("x/index.html", tt.visible("<p><!-- static:a:start -->May 2026<!-- static:a:end --> laws</p>")))
check("an allowed phrase holds only on its own page", tt.find("x/index.html", "from January 2014 to the present"))
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
