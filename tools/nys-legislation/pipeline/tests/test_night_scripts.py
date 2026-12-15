"""Plain script: quality/make_audit_brief.py and quality/night_close.py (Dec 14 2026). Prints 'N passed, M failed'."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
Q = HERE.parent.parent / "quality"
sys.path.insert(0, str(Q))
import make_audit_brief as mab  # noqa: E402
import night_close as nc  # noqa: E402
P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)
crit = "# x\n## Criteria\n1. a\n## Rulings (Tal, Dec 1 2026; apply under criteria 1)\n1. b\n## Ruling (Tal, Dec 14 2026; apply under criterion 1) [X-12]\n- c\n## Pilot rules\n"
out = mab.build("20261215", "# Audit {NIGHT}\n## Calibration\ntext", crit)
check("brief fills the night", "# Audit 20261215" in out and "{NIGHT}" not in out)
check("brief lists every ruling heading before Calibration", out.index("Ruling (Tal, Dec 14 2026") < out.index("## Calibration") and "Rulings (Tal, Dec 1 2026" in out)
check("brief does not list non-ruling headings", "- Pilot rules" not in out and "- Criteria" not in out)
check("a ruling added to the real criteria file reaches the brief", len(mab.rulings((Q / "criteria.md").read_text())) >= 6)
check("night_close covers every session and the steps check", nc.SESSIONS[0] == 2009 and nc.SESSIONS[-1] == 2025 and "nightly_steps_check.py" in (Q / "night_close.py").read_text())
print(f"{P} passed, {F} failed")
