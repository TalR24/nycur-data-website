"""Copy on the Legislation Tracker pages and in their member emails that will go stale (Tal, Dec 24 2026).
Build-filled spans (static:...) are skipped, because the build keeps them current. Everything else is hand-written, so it may not lean on the day it was
written: "so far", "currently", "last month", a month and year, or "hand-verified" (the auditors are AI agents). A phrase that is right for good goes in ALLOW
with its reason. Usage: tracker_text.py [nyc|nys]"""
import ast, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import methodology_guard as mg

REPO = HERE.parent
TRACKERS = {"nyc": ("tools/legislation", ["pipeline/send_alerts.py"]), "nys": ("tools/nys-legislation", ["pipeline/send_bill_alerts.py"])}
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
STALE = re.compile(r"\b(so far|currently|recently|lately|at the moment|for now|coming soon|will be added|newly (?:added|launched)|(?:this|last) (?:year|month|week)|today|hand-verified|"
                   r"(?:%s) (?:\d{1,2}, )?20\d\d)\b" % MONTHS, re.I)
# (page or script ending, words around the phrase, why it stays true)
ALLOW = [
    ("tools/nys-legislation/index.html", "session to today", "the coverage runs to the present day"),
    ("nys-legislation/methodology/index.html", "were first read between October and November 2026", "a finished event"),
    ("implementation/alerts/index.html", "from the last month, the last 90 days", "a time window the member picks"),
    ("implementation/methodology/index.html", "from January 2014 to the present", "the start of coverage"),
    ("implementation/methodology/index.html", "as it reads today", "a live link to the current code"),
    ("implementation/methodology/index.html", "no later than May 1, 2025", "a quoted example"),
    ("implementation/methodology/index.html", "repealed on December 31, 2024", "a quoted example"),
]


def visible(page):
    s = re.sub(r"(?s)<!-- ?static:([\w-]+):start ?-->.*?<!-- ?static:\1:end ?-->", " # ", page)
    s = re.sub(r"(?s)<table\b.*?</table>", "", s)
    return mg.plain(s)


def strings(src):
    """The sentences in a script's string constants (docstrings left out)."""
    tree = ast.parse(src)
    doc = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    return " | ".join(re.sub(r"\s+", " ", n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in doc and " " in n.value)


def find(name, text, allow=ALLOW):
    out = []
    for m in STALE.finditer(text):
        around = text[max(0, m.start() - 60):m.end() + 60]
        if not any(name.endswith(p) and w in around for p, w, _ in allow):
            out.append("%s: '%s' will go stale: ...%s..." % (name, m.group(0), around.strip()))
    return out


def check(which=None):
    probs, n = [], 0
    for k, (root, scripts) in TRACKERS.items():
        if which and k != which:
            continue
        for p in sorted((REPO / root).rglob("index.html")):
            page = mg.read(p)
            if 'http-equiv="refresh"' in page:
                continue
            n += 1
            probs += find(str(p.relative_to(REPO)), visible(page))
        for s in scripts:
            n += 1
            probs += find("%s/%s" % (root, s), re.sub(r"(?i)\b(this|last) (month|week)\b", "", strings(mg.read(REPO / root / s))))          # an email is sent for its month
    return probs, n


if __name__ == "__main__":
    P, N = check(sys.argv[1] if len(sys.argv) > 1 else None)
    print("\n".join("FAIL " + p for p in P) + ("\n" if P else "") + "tracker text: %d pages and emails, %s" % (N, "%d to fix" % len(P) if P else "OK"))
    sys.exit(1 if P else 0)
