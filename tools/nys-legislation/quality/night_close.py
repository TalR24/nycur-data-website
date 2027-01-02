"""Run the nightly close-out in order and stop on the first failure (Dec 14 2026: steps were skipped by hand from Nov 14 to Dec 13).

Steps: ingest every session, validate (HARD FAILURES: 0), build gold, score gold, gold history append + check, rebuild the public
pages, run every pipeline/tests/test_*.py (each must print 'N passed, 0 failed'), then quality/nightly_steps_check.py
and quality/backlog.py check (no item from an earlier night left without an outcome).
Usage: night_close.py --night YYYYMMDD[x] [--skip-ingest] [--no-record]
Prints one line per step and a final 'night close: OK' or 'night close: FAILED at <step>'. Exit 0 only when every step passed."""
import argparse, glob, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
T = os.path.dirname(HERE)
INGEST_WORKERS = 4
SESSIONS = (2009, 2011, 2013, 2015, 2017, 2019, 2021, 2023, 2025)


def run(args, timeout=None):
    r = subprocess.run([sys.executable] + args, cwd=T, capture_output=True, text=True, timeout=timeout)
    out = "\n".join(l for l in (r.stdout + r.stderr).splitlines() if "warn" not in l.lower())
    return r.returncode, out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--night", required=True)
    ap.add_argument("--skip-ingest", action="store_true", help="the data is already ingested with the current code")
    ap.add_argument("--no-record", action="store_true", help="pass --no-record to nightly_steps_check.py")
    a = ap.parse_args(argv)

    def fail(step, detail=""):
        print("  " + detail.strip().splitlines()[-1][:300] if detail.strip() else "")
        print("night close: FAILED at " + step)
        return 1

    rc, out = run(["pipeline/cache_sync.py", "behind"])          # Dec 25 2026: nights run in the cloud, so a local cache can be a night old
    if rc:
        return fail("cache", out)

    rc, out = run(["pipeline/rejected_answers.py", "check"])          # night 20270101: 10 laws had no records for two months because one field of their answer was malformed
    print(out.strip().splitlines()[-1] if out.strip() else "rejected answers: no output")
    if rc:
        return fail("rejected answers", out)

    if not a.skip_ingest:
        rc, out = run(["quality/build_gold.py"])          # Dec 19 2026: the ingest pins audited not-real records from gold.json, so a ruling in gold_overrides.json must reach it first
        if rc:
            return fail("build gold (before the ingest)", out)
        # Dec 23 2026: sessions run in parallel; the lists they share are locked and every output is moved into place whole
        with ThreadPoolExecutor(max_workers=INGEST_WORKERS) as ex:
            jobs = {y: ex.submit(run, ["pipeline/extract_duties.py", "--ingest", "pipeline/cache/packets/%d" % y, "--session", str(y), "--per-session"])
                    for y in sorted(SESSIONS, key=lambda y: -sum(os.path.getsize(os.path.join(T, "data", k, "%d.json" % y)) for k in ("duties", "powers")))}          # largest first, so the last one does not run alone
        for y, j in jobs.items():
            rc, out = j.result()
            if rc != 0:
                return fail("ingest %d" % y, out)
        print("ingest: %d sessions" % len(SESSIONS))
    pool = ThreadPoolExecutor(max_workers=1)          # Dec 24 2026: the current-law check waits on the State API, so it runs beside the scoring
    current = pool.submit(run, ["pipeline/current_text.py"])
    rc, out = run(["pipeline/validate_duties.py", "--per-session", "--strict"])
    hard = re.search(r"HARD FAILURES:\s*(\d+)", out)
    recs = re.search(r"^records:.*$", out, re.M)
    print("validate: %s, HARD FAILURES %s" % (recs.group(0) if recs else "?", hard.group(1) if hard else "?"))
    if not hard or hard.group(1) != "0":
        return fail("validate", out)
    for step, args in (("build gold", ["quality/build_gold.py"]), ("score gold", ["quality/score_gold.py"])):
        rc, out = run(args)
        if rc != 0:
            return fail(step, out)
        if step == "score gold":
            print("gold: " + (out.strip().splitlines() or ["?"])[0][:260])
    run(["quality/gold_history.py", "append", "--night", a.night])
    rc, out = run(["quality/gold_history.py", "check"])
    print("gold check: " + (out.strip().splitlines() or ["?"])[-1][:200])
    if rc != 0 or not out.strip().splitlines()[-1].startswith("OK"):
        return fail("gold check", out)
    rc, out = current.result()          # reported, not blocking: labels are tied to their sentence, so an older check never lands on a new record
    print((out.strip().splitlines() or ["current text: no output"])[-1][:200] if rc == 0 else "current text: NOT REFRESHED, the last check stays on the pages")
    for step, args in (("site data", ["pipeline/build_site_data.py"]), ("site pages", ["pipeline/build_site_snapshots.py"])):
        rc, out = run(args)
        if rc != 0:
            return fail(step, out)
    print("pages: rebuilt")
    bad = []
    rc, out = run(["quality/quote_act_check.py", "check", "--night", a.night])          # Dec 30 2026 (B307): before the tests, so a law that brings many quotes without the act has its backlog item
    print((out.strip().splitlines() or ["quote act: no output"])[-1])
    if rc != 0:
        return fail("quote act check", out)
    rc, out = run(["quality/deadline_check.py", "check", "--night", a.night])          # Dec 30 2026: the same for a deadline no reader has settled
    print((out.strip().splitlines() or ["deadlines: no output"])[-1])
    if rc != 0:
        return fail("deadline check", out)
    rc, out = run(["quality/joint_holder_check.py", "check", "--night", a.night])          # Dec 30 2026: the same for "each county, city, town and village shall" stored for one of them
    print((out.strip().splitlines() or ["joint holders: no output"])[-1])
    if rc != 0:
        return fail("joint holder check", out)
    for step, script in (("copies check", "quality/copies_check.py"), ("overlap check", "quality/overlap_check.py"), ("payout check", "quality/payout_check.py"), ("bare reference check", "quality/bare_reference_check.py")):          # night 20261230: a sentence stored more often than printed, and a payout clause with no record; 20261231: a record that rests on a deletion or a reference
        rc, out = run([script, "check", "--night", a.night])
        print((out.strip().splitlines() or [step + ": no output"])[-1])
        if rc != 0:
            return fail(step, out)
    tests = sorted(glob.glob(os.path.join(T, "pipeline", "tests", "test_*.py")))
    # six at a time (Dec 24 2026: one by one took over half an hour); a script that fails in the crowd is run once more alone, so a clash over a file never decides
    with ThreadPoolExecutor(max_workers=6) as ex:
        first = dict(zip(tests, ex.map(lambda t: run([os.path.relpath(t, T)]), tests)))
    for t in tests:
        rc, out = first[t]
        if not re.search(r"\d+ passed, 0 failed", out):
            rc, out = run([os.path.relpath(t, T)])
        m = re.findall(r"(\d+) passed, (\d+) failed", out)
        if not m or m[-1][1] != "0":
            bad.append("%s: %s" % (os.path.basename(t), "%s passed, %s failed" % m[-1] if m else "NO RESULT LINE"))
    print("tests: %d scripts, %d with failures" % (len(tests), len(bad)))
    if bad:
        print("\n".join("  " + b for b in bad))
        return fail("tests", "\n".join(bad))
    rc, out = run(["quality/methodology_check.py", "check"])          # Dec 24 2026 (Tal): the public methodology page follows every change
    print(out.strip().splitlines()[-1] if out.strip() else "methodology: no output")
    if rc != 0:
        print(out)
        return fail("methodology page", out)
    r = subprocess.run([sys.executable, os.path.join(T, "..", "legislation", "quality", "methodology_check.py"), "check"], capture_output=True, text=True)
    print((r.stdout.strip().splitlines() or ["Council methodology: no output"])[-1][:200])          # reported, not blocking
    r = subprocess.run([sys.executable, os.path.join(T, "..", "legislation", "pipeline", "tests", "test_cross_tracker.py")], capture_output=True, text=True)          # Dec 25 2026: two new rulings had no ledger row and failed CI after the push
    print("shared rulings ledger: " + ("OK" if r.returncode == 0 else "FAIL"))
    if r.returncode != 0:
        return fail("shared rulings ledger", "\n".join(l for l in r.stdout.splitlines() if l.startswith("FAIL")))
    print(run(["quality/random_audit.py", "due"])[1].strip().splitlines()[-1])          # Dec 24 2026: reported, not blocking
    rc, out = run(["quality/nightly_steps_check.py"] + (["--no-record"] if a.no_record else []))
    print(out.strip().splitlines()[-1] if out.strip() else "steps check: no output")
    if rc != 0:
        return fail("nightly steps check", out)
    r = subprocess.run([sys.executable, "quality/backlog.py", "check", "--night", a.night], cwd=T, capture_output=True, text=True)
    rc, out = r.returncode, r.stdout + (r.stderr if r.returncode else "")          # not run(): it drops lines holding "warn", and these carry free text
    # Dec 28 2026 (Tal): an item an earlier night found is fixed, carried with a reason, or put to Tal
    print(out.strip() or "backlog: no output")
    if rc != 0:
        return fail("backlog", out)
    print("night close: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
