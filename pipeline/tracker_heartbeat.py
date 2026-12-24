"""Fails when no State tracker night has closed in 48 hours (Tal, Dec 24 2026). The nightly job lives in a Claude session on Tal's Mac and dies quietly when
the session ends, the job expires or the Mac sleeps. Reads the newest record in gold_history.jsonl, which every close-out writes.
It fails on the first day past the limit and then once a week, so GitHub sends one email and not one a day. PAUSE.json silences it."""
import json, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

Q = Path(__file__).resolve().parents[1] / "tools" / "nys-legislation" / "quality"
LIMIT = 48          # recorded_at is the Mac's local (Central) time


def due(hours, limit=LIMIT):
    """True on the first daily run past the limit, then every seventh day."""
    return hours > limit and int((hours - limit) // 24) % 7 == 0


def main(q=Q, now=None):
    if any((d / "PAUSE.json").exists() for d in (q, q.parent, q.parent / "pipeline")):
        print("heartbeat: paused")
        return 0
    last = json.loads((q / "gold_history.jsonl").read_text().strip().splitlines()[-1])
    hours = ((now or datetime.now(ZoneInfo("America/Chicago")).replace(tzinfo=None)) - datetime.fromisoformat(last["recorded_at"])).total_seconds() / 3600
    print("heartbeat: night %s closed %d hours ago (limit %d)" % (last["night"], hours, LIMIT))
    if due(hours):
        print("::error::No State tracker night has closed in %d hours. Open the nightly Claude session, check the 2:17 AM job with CronList, and keep the Mac plugged in with the lid open." % hours)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
