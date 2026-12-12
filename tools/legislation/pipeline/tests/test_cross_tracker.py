"""Cross-tracker ledger check (Dec 11 2026).

tools/legislation/quality/cross_tracker.md lists the rules and lessons the NYC
Council and New York State trackers share. This test keeps it honest and small:
- every [X-nn] tag in either criteria file has a ledger row, and every rule row
  is tagged in each criteria file its scope names (both, NYC, NYS; differs = both);
- every status cell starts with a known status word;
- the ledger stays short: at most 30 rows, each under 400 characters.
Exit 1 on any failure. Run: python3 tools/legislation/pipeline/tests/test_cross_tracker.py
"""
import re
import sys
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "CNAME").is_file())
LEDGER = ROOT / "tools/legislation/quality/cross_tracker.md"
CRITERIA = {"NYC": ROOT / "tools/legislation/quality/criteria.md",
            "NYS": ROOT / "tools/nys-legislation/quality/criteria.md"}
STATUS = ("live", "criteria", "gate off", "open", "n/a", "differs")
MAX_ROWS, MAX_CHARS = 30, 400

fails = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f" {detail}"))
    if not ok:
        fails.append(name)


rows = []
for line in LEDGER.read_text().splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if line.startswith("|") and re.fullmatch(r"[XL]-\d{2}", cells[0]):
        rows.append((line, cells))

ids = [c[0] for _, c in rows]
check("ledger ids are unique", len(ids) == len(set(ids)), str([i for i in ids if ids.count(i) > 1]))
check(f"ledger has at most {MAX_ROWS} rows (delete rows live or n/a on both sides for 90 days)", len(rows) <= MAX_ROWS, f"({len(rows)})")
long_rows = [c[0] for line, c in rows if len(line) > MAX_CHARS]
check(f"every ledger row is under {MAX_CHARS} characters (detail belongs in the criteria files)", not long_rows, str(long_rows))

for line, c in rows:
    if len(c) != 5:
        check(f"{c[0]} has 5 cells", False, f"({len(c)})")
        continue
    for side, cell in (("NYC", c[3]), ("NYS", c[4])):
        word = "gate off" if cell.lower().startswith("gate off") else re.split(r"[\s:(]", cell.lower(), 1)[0]
        check(f"{c[0]} {side} status starts with a status word", word in STATUS, f"({cell[:40]!r})")

texts = {k: p.read_text() for k, p in CRITERIA.items()}
for k, t in texts.items():
    for tag in sorted(set(re.findall(r"\[(X-\d{2})\]", t))):
        check(f"{k} criteria tag {tag} has a ledger row", tag in ids)

for _, c in rows:
    if not c[0].startswith("X-") or len(c) != 5:
        continue
    scope = c[2].lower()
    sides = ["NYC", "NYS"] if scope in ("both", "differs") else [scope.upper()]
    for side in sides:
        check(f"{c[0]} ({scope}) is tagged in the {side} criteria", f"[{c[0]}]" in texts.get(side, ""))

print(f"\n{len(fails)} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
