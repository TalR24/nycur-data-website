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
import extract_duties as ed  # noqa: E402
for q in ["The use of an artificial intelligence system shall not alter the rights or benefits, and privileges, including but not limited to terms and conditions of employment",
          "The use of artificial intelligence systems, as defined by section one hundred three-e of the state technology law, shall not affect the: (i) existing rights of employees",
          "The collective bargaining unit membership status of all existing employees of the board of education shall be preserved and protected."]:
    check("B231 savings clause dropped: " + q[:40], (ed.gate_record({"quote": q, "quote_verified": True}, q, True) or ("",))[0] == "savings_clause_labor")
check("B231 a real duty stays", (ed.gate_record({"quote": "The commissioner shall adopt rules governing the use of artificial intelligence systems.", "quote_verified": True}, "x", True) or ("",))[0] != "savings_clause_labor")
print(f"{P} passed, {F} failed")
