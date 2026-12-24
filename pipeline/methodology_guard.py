"""Shared engine that keeps a public methodology page true to its pipeline (Tal, Dec 24 2026). Used by
tools/legislation/quality/methodology_check.py (Duties and Powers page, Fiscal Impacts page) and tools/nys-legislation/quality/methodology_check.py.

Each tracker supplies `facts` (what the code does now, read from the code), `sections` (which part of the page describes each fact) and `claims`
(statements on the page that a setting contradicts). The facts at the last review are stored in JSON. `check` fails when any fact differs, naming what
changed and what to reread, or when the last whole-page review is older than FULL_REVIEW_DAYS. `stamp` records a review and needs a note."""
import ast, hashlib, json, re
from datetime import date
from pathlib import Path

FULL_REVIEW_DAYS = 30


def read(p):
    return Path(p).read_text(encoding="utf-8")


def const(text, rx):
    m = re.search(rx, text, re.M | re.S)
    return m.group(1) if m else "NOT FOUND"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]


def crons(path):
    return sorted(re.findall(r"cron:\s*[\"']([^\"']+)", read(path)))


def plain(page):
    """Visible text of a page, one line."""
    s = re.sub(r"(?s)<!--.*?-->|<(script|style)\b.*?</\1>", "", page)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s))


def code_units(path):
    """{name: hash} for every top-level function, class and constant, without comments, docstrings or blank lines, so a comment edit is not a change.
    Hashes the source text, never an AST dump: dumps differ between the Python versions here and in CI."""
    src = read(path)
    lines, out = src.splitlines(), {}
    for n in ast.parse(src).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            names = [n.name]
        elif isinstance(n, ast.Assign):
            names = [t.id for t in n.targets if isinstance(t, ast.Name)]
        else:
            continue
        skip = set()
        for d in ast.walk(n):
            if isinstance(d, (ast.FunctionDef, ast.ClassDef)) and d.body and isinstance(d.body[0], ast.Expr) and isinstance(getattr(d.body[0], "value", None), ast.Constant) \
                    and isinstance(d.body[0].value.value, str):
                skip |= set(range(d.body[0].lineno, d.body[0].end_lineno + 1))
        body = [l.rstrip() for i, l in enumerate(lines[n.lineno - 1:n.end_lineno], n.lineno) if i not in skip and l.strip() and not l.strip().startswith("#")]
        body = [re.sub(r"\s{2,}#(?!.*[\"']).*$", "", l) for l in body]
        for name in names:
            out[name] = hashlib.sha256("\n".join(body).encode()).hexdigest()[:10]
    return out


def diff(old, new, sections):
    lines = []
    for k in sections:
        a, b = old.get(k), new.get(k)
        if a == b:
            continue
        if isinstance(b, list):
            a = a or []
            d = "added %s, removed %s" % ([x for x in b if x not in a] or "none", [x for x in a if x not in b] or "none")
        elif isinstance(b, dict):
            a = a or {}
            ch = [x for x in sorted(set(a) | set(b)) if a.get(x) != b.get(x)]
            if k.endswith(".py"):
                d = ", ".join("%s %s" % (x, "added" if x not in a else "removed" if x not in b else "changed") for x in ch)
            else:
                d = "; ".join("%s: %s -> %s" % (x, a.get(x), b.get(x)) for x in ch)
        else:
            d = "%s -> %s" % (a, b)
        lines.append("%s changed (%s). Reread: %s" % (k, d[:600], sections[k]))
    return lines


def load_state(path):
    return json.loads(read(path)) if Path(path).exists() else {"facts": {}, "last_full_review": None, "reviews": []}


def check(state, facts, sections, claims, age=True, today=None):
    """Problems, empty when the page is current."""
    today = today or date.today()
    probs = ["the page contradicts the code: %s" % c for c in claims] + diff(state["facts"], facts, sections)
    if len(probs) > len(claims):
        probs.append("reread too: hub cards, page notes and member emails that state any of the rules above")
    if age:
        last = state.get("last_full_review")
        if not last or (today - date.fromisoformat(last)).days > FULL_REVIEW_DAYS:
            probs.append("the last whole-page review was %s: read the page, and every other page and member email of the tracker, against the pipeline, then stamp --full" % (last or "never"))
    return probs


def stamp(path, facts, sections, claims, note, full):
    """Record a review; returns problems (nothing is written when there are any)."""
    if not note or len(note.split()) < 4:
        return ["--note must say what was checked or changed on the page"]
    if claims:
        return ["the page contradicts the code: %s" % c for c in claims]
    st, today = load_state(path), date.today().isoformat()
    st["reviews"] = ([{"date": today, "full": bool(full), "changed": diff(st["facts"], facts, sections) if st["facts"] else ["first record"], "note": note}] + st["reviews"])[:60]
    st["facts"] = facts
    if full:
        st["last_full_review"] = today
    Path(path).write_text(json.dumps(st, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return []
