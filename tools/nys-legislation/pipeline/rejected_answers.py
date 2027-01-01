#!/usr/bin/env python3
"""Answers the ingest refuses because a field is malformed (night 20270101).
The ingest validates a law's whole answer, so one list where a word belongs ("recurrence": ["hemp growers"]) leaves every record of the law out. It only counted such a
law as "left", and the nightly draw saw the answer file and took the law for read: 10 laws of 2009 to 2021, among them the 2020 eviction moratorium, had no record from October 2026 on.
Usage: rejected_answers.py list        one line per refused answer
       rejected_answers.py requeue     move them to results_invalid/, so the next draw reads the law again (next_packet_batch.py --extract does this first)
       rejected_answers.py check       exit 1 while any is there (night_close.py runs it)
An answer whose law was read window by window since is left alone: the ingest no longer uses it."""
import argparse, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
PACKETS = HERE / "cache" / "packets"
FOLDERS = ("results", "results_reask", "long/results")


def rejected(root=PACKETS):
    import extract_duties as ed
    import next_packet_batch as nb
    valid, out = ed.eo.validate_against_schema, []
    for y in sorted(p for p in Path(root).glob("20??") if p.is_dir()):
        for sub in FOLDERS:
            for f in sorted((y / sub).glob("*.json")):
                if sub == "results" and nb.windows_all_answered(f.stem, y):
                    continue
                try:
                    raw = json.loads(f.read_text())
                    ok = valid(raw, ed.SCHEMA_V2) or valid(raw, ed.SCHEMA)
                except ValueError:
                    ok = False
                if not ok:
                    out.append(f)
    return out


def requeue(root=PACKETS):
    moved = []
    for f in rejected(root):
        to = f.parent.parent / (f.parent.name + "_invalid")
        to.mkdir(exist_ok=True)
        os.replace(f, to / f.name)
        moved.append(to / f.name)
    return moved


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("list", "requeue", "check"))
    a = ap.parse_args(argv)
    rows = requeue() if a.cmd == "requeue" else rejected()
    if a.cmd != "check":
        for f in rows:
            print(f.relative_to(PACKETS))
    print("rejected answers: %s" % ("%d %s" % (len(rows), "moved, to be read again" if a.cmd == "requeue" else "left out of the data: run pipeline/rejected_answers.py requeue") if rows else "none"))
    return 1 if rows and a.cmd == "check" else 0


if __name__ == "__main__":
    sys.exit(main())
