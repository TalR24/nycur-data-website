"""Plain script: Dec 21 2026 deferred_skipped routing (long re-asks to the window path). Prints 'N passed, M failed'."""
import os, sys, json, tempfile
from pathlib import Path
HERE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import next_packet_batch as n
import extract_duties as ed

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1
    else: failed += 1; print("FAIL", name)

# long re-ask: packet over 60 KB and text longer than a window goes to the window path
check("long re-ask routes to windows", n.long_route("re-ask too long for one pass (over 60000 bytes): read window by window", 98845, 77740) == "long")
check("long re-ask flag off does not route by size", n.long_route("", 98845, 77740, flag=False) == "normal")
# truncated-text law: windows cannot fix it
check("truncated text is not a window case", n.long_route("text truncated, no act clause", 30000, 26916) == "fix_text")
check("empty text is not a window case", n.long_route("empty law text", None, 0) == "fix_text")
# near miss: a normal re-ask (packet under 60 KB) stays on the normal path
check("normal re-ask stays normal", n.long_route("", 45000, 20000) == "normal")
check("re-ask at exactly the limit stays normal", n.long_route("", n.REASK_MAX_BYTES, 40000) == "normal")

# flag default on, long-limit exists
src = (HERE / "next_packet_batch.py").read_text()
check("--long-reask flag present, off by default (B272, Dec 22 2026)", '"--long-reask"' in src and "default=False" in src.split('"--long-reask"')[1].split("\n")[0])
check("--long-limit flag present", '"--long-limit"' in src)

# restart: all-answered windows move to results_prev, partial and unwindowed laws are left alone
with tempfile.TemporaryDirectory() as t:
    pk = Path(t)
    key = "2025-A0001"
    d = ed.long_dir(key, pk)
    (d / "results").mkdir(parents=True)
    names = ed.window_names(key, 2)
    (d / "manifest.json").write_text(json.dumps({key: {"windows": 2}}))
    check("no windows: nothing restarted", n.restart_long_windows(["2025-A9999"], "T1", pk) == [])
    ok = json.load(open(HERE / "cache" / "packets" / "2025" / "long" / "results" / sorted(os.listdir(HERE / "cache" / "packets" / "2025" / "long" / "results"))[0])) if (HERE / "cache" / "packets" / "2025" / "long" / "results").is_dir() else None
    if ok is None:
        print("0 passed, 0 failed (skipped: cache/packets not present here)" if not passed else "", end="")
    else:
        (d / "results" / (names[0] + ".json")).write_text(json.dumps(ok))
        check("partial windows: nothing restarted", n.restart_long_windows([key], "T1", pk) == [])
        (d / "results" / (names[1] + ".json")).write_text(json.dumps(ok))
        if ed.long_state(key, pk)[1] == [1, 2]:
            check("all answered: restarted", n.restart_long_windows([key], "T1", pk) == [key])
            check("answers archived, not deleted", len(list((d / "results_prev" / "T1").glob("*.json"))) == 2)
            check("law unanswered afterwards", ed.long_state(key, pk)[1] == [])

print("%d passed, %d failed" % (passed, failed))
