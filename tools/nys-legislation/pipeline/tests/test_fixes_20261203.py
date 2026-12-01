"""Dec 1 2026: B160 (duty moved to another body), B159 (ex officio official), B163 (study topics are one record). Prints 'N passed, M failed'."""
import os as _os, sys as _sys
if not _os.path.isdir(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "cache", "text_marked")):      # CI has no cached law texts (not committed)
    print("0 passed, 0 failed (skipped: cache/text_marked is not present here)"); _sys.exit(0)
import sys
from pathlib import Path
HERE = Path(_os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(HERE))
import extract_duties as ed  # noqa: E402

P = F = 0
def check(name, ok):
    global P, F
    if ok: P += 1
    else: F += 1; print("FAIL", name)

def flag(name, val):
    old = getattr(ed, name); setattr(ed, name, val); return old

# B160
sw = "[the council] {{the commissioner}} shall issue a report each year."
old = flag("APPLY_B160", False)
check("B160 off: transfer still a reprint", ed.reprinted_name_swap(sw))
flag("APPLY_B160", True)
check("B160 council -> commissioner kept", not ed.reprinted_name_swap(sw) and not ed.af3_trivial_reprint(sw))
check("B160 department of health -> department dropped", ed.reprinted_name_swap("[the department of health] {{the department}} shall issue a report."))
check("B160 he -> she dropped", ed.reprinted_name_swap("The commissioner shall notify the person and [he] {{she}} shall file a report."))
flag("APPLY_B160", old)

# B159
q_ok = "The commissioner of health, or his or her designee, shall serve as a member of the council."
q_neg = "Each appointed member shall be a resident of the state."
q_term = "The commissioner of health shall be at least eighteen years of age."
old = flag("APPLY_B159", False)
check("B159 off: nothing kept", not ed.b159_keep(q_ok))
flag("APPLY_B159", True)
check("B159 commissioner ex officio kept", ed.b159_keep(q_ok) and ed.v_quote_rule(q_ok) is None)
check("B159 appointee qualification dropped", not ed.b159_keep(q_neg))
check("B159 age qualification of an official not rescued", not ed.b159_keep(q_term))
flag("APPLY_B159", old)

# B163
lead = "The study shall examine the following:"
old = flag("APPLY_B163", False)
check("B163 off: item stays", not ed.b163_item("the cost of the program;", lead))
flag("APPLY_B163", True)
check("B163 study topic item dropped", ed.b163_item("the cost of the program;", lead))
check("B163 item with own modal for another actor kept", not ed.b163_item("the commissioner shall provide the data to the study;", lead))
check("B163 non-study lead untouched", not ed.b163_item("the cost of the program;", "The commissioner shall:"))
flag("APPLY_B163", old)

print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
