"""Plain script: Dec 12 2026 fixes (B224 window-answered laws stay out of the new-law draw). Prints 'N passed, M failed'."""
import sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import next_packet_batch as nb  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
d = Path(tempfile.mkdtemp())
(d / "long" / "results").mkdir(parents=True)
for i in (1, 2):
    (d / "long" / f"2019-S1__w{i}.txt").write_text("x")
(d / "long" / "results" / "2019-S1__w1.json").write_text("{}")
check("B224 a law with an unanswered window is not answered", not nb.windows_all_answered("2019-S1", d))
(d / "long" / "results" / "2019-S1__w2.json").write_text("{}")
check("B224 a law with every window answered is answered", nb.windows_all_answered("2019-S1", d))
check("B224 a law with no windows is not window-answered", not nb.windows_all_answered("2019-S2", d))
print(f"{P} passed, {F} failed")
