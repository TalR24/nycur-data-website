"""Plain script: quality/nightly_steps_check.py catches a skipped gold rebuild and a growing not-real list (injected failures). Prints 'N passed, M failed'."""
import json, os, shutil, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
Q = HERE.parent.parent / "quality"
sys.path.insert(0, str(Q))
import nightly_steps_check as nsc  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
tmp = Path(tempfile.mkdtemp())
try:
    (tmp / "nightly").mkdir()
    (tmp / "gold.json").write_text("{}")
    time.sleep(1.2)
    (tmp / "nightly" / "20261213_A.json").write_text("{}")
    check("a nightly audit newer than gold.json is caught", nsc.gold_stale(str(tmp)) == ["20261213_A.json"])
    time.sleep(1.2)
    (tmp / "gold.json").write_text("{}")
    check("a rebuilt gold.json clears it", nsc.gold_stale(str(tmp)) == [])
    # a growing open count fails; level or falling passes
    real_open = nsc.open_count
    nsc.open_count = lambda q, d, since=None: (5, 0)
    (tmp / "not_real_open.json").write_text(json.dumps({"open": 4, "date": "2026-12-12"}))
    check("open not-real count rising fails", nsc.main(["--quality-dir", str(tmp), "--data-dir", str(tmp), "--no-record"]) == 1)
    (tmp / "not_real_open.json").write_text(json.dumps({"open": 5, "date": "2026-12-12"}))
    check("level open count passes", nsc.main(["--quality-dir", str(tmp), "--data-dir", str(tmp), "--no-record"]) == 0)
    nsc.open_count = lambda q, d, since=None: (5, 3)
    check("new records from tonight's audits do not fail the check", nsc.main(["--quality-dir", str(tmp), "--data-dir", str(tmp), "--no-record"]) == 0)
    nsc.open_count = real_open
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print(f"{P} passed, {F} failed")
