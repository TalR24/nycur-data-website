"""Plain test script: prints 'N passed, M failed', exit 1 on failure. Run: python3 pipeline/tests/test_site_freshness.py
Dec 2 2026: pages must not carry frozen numbers, must match the committed data, and the methodology must track the rules."""
import hashlib, os, re, shutil, subprocess, sys, tempfile
from html.parser import HTMLParser
from pathlib import Path

T = Path(__file__).resolve().parent.parent.parent
REPO = next(p for p in T.parents if (p / "CNAME").is_file())
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL:", name, detail)


# (page, number) pairs that are fixed by design, not data: methodology "250" is the re-ask cap (checked in c);
# alerts/ shows the Block Party count through its own <!--bp:...--> markers.
ALLOWLIST = {("methodology", "250")}
SKIP_TAGS = {"script", "style", "noscript", "head", "svg"}
VOID = {"br", "img", "input", "meta", "link", "hr"}
NUM = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+(?:\.\d+)?%|\d{3,}")


class Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.out, self.static = [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        d = dict(attrs)
        self.stack.append(tag in SKIP_TAGS or "id" in d or "hidden" in d)

    def handle_endtag(self, tag):
        if tag not in VOID and self.stack:
            self.stack.pop()

    def handle_comment(self, data):
        d = data.strip()
        if re.fullmatch(r"static:[\w-]+:start|bp:[\w-]+", d):
            self.static += 1
        elif re.fullmatch(r"static:[\w-]+:end|/bp:[\w-]+", d):
            self.static -= 1

    def handle_data(self, data):
        if not any(self.stack) and self.static <= 0:
            self.out.append(data)


def offenders(path, page):
    p = Visible()
    p.feed(path.read_text(encoding="utf-8"))
    text = " ".join(p.out)
    found = []
    for m in NUM.finditer(text):
        n = m.group(0)
        if re.fullmatch(r"(19|20)\d\d", n) or (page, n) in ALLOWLIST:
            continue
        if re.fullmatch(r"\d{4}", n) and re.match(r"[–\-]", text[m.end():m.end() + 1] or ""):
            continue
        found.append(n)
    return found


# a. no frozen numbers outside static markers
pages = [T / "index.html"] + sorted(T.glob("*/index.html"))
for pg in pages:
    name = pg.parent.name if pg.parent != T else "hub"
    off = offenders(pg, name)
    check("a. frozen numbers in %s" % name, not off, off)

# b. committed pages equal a fresh build from the committed data
if not (T / "data" / "site").is_dir():
    print("skip b: data/site absent")
else:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "seo").mkdir()
        shutil.copy(REPO / "CNAME", tmp / "CNAME")
        shutil.copy(REPO / "seo" / "static_snapshot.py", tmp / "seo" / "static_snapshot.py")
        t2 = tmp / "tools" / "nys-legislation"
        (t2 / "pipeline").mkdir(parents=True)
        for f in (T / "pipeline").glob("*.py"):
            shutil.copy(f, t2 / "pipeline" / f.name)
        for d in ("data", "quality"):
            os.symlink(T / d, t2 / d)
        for pg in pages:
            dest = t2 / pg.relative_to(T)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(pg, dest)
        r = subprocess.run([sys.executable, str(t2 / "pipeline" / "build_site_snapshots.py")], capture_output=True, text=True)
        check("b. snapshot build runs", r.returncode == 0, r.stderr[-300:])
        for pg in pages:
            same = (t2 / pg.relative_to(T)).read_bytes() == pg.read_bytes()
            check("b. %s matches a fresh build (run build_site_snapshots.py)" % pg.relative_to(T), same)

# c. methodology re-ask cap equals next_packet_batch's default
meth = (T / "methodology" / "index.html").read_text(encoding="utf-8")
src = (T / "pipeline" / "next_packet_batch.py").read_text(encoding="utf-8")
m = re.search(r"if a\.reask is None and a\.extract:\s*\n\s*a\.reask = (\d+)", src)
w = re.search(r"up to (\d+) a night", meth)
check("c. re-ask cap found in both", bool(m and w))
if m and w:
    check("c. methodology 'up to %s a night' equals next_packet_batch default %s" % (w.group(1), m.group(1)), m.group(1) == w.group(1))

# d. methodology review stamp
s = re.search(r"<!-- methodology-reviewed: criteria-sha=([0-9a-f]{12}) date=\d{4}-\d{2}-\d{2} -->", meth)
cur = hashlib.sha256((T / "quality" / "criteria.md").read_bytes()).hexdigest()[:12]
check("d. methodology stamp present", bool(s))
check("d. criteria.md changed: review the methodology page and update its stamp", bool(s) and s.group(1) == cur, "(stamp %s, now %s)" % (s and s.group(1), cur))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
