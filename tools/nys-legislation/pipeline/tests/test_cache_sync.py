"""Plain script: pipeline/cache_sync.py carries answers and their file times between machines (Dec 25 2026). Prints 'N passed, M failed'."""
import os, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cache_sync as cs  # noqa: E402

P = F = 0


def check(name, ok):
    global P, F
    P, F = P + bool(ok), F + (not ok)
    if not ok:
        print("FAIL", name)


def sh(*a, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org"] + list(a), cwd=cwd, check=True, capture_output=True)


os.environ.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
tmp = Path(tempfile.mkdtemp())
sh("init", "-q", "--bare", "remote.git", cwd=tmp)
one, two = tmp / "one", tmp / "two"


def write(root, rel, text, t):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.utime(p, (t, t))


write(one, "extracted/s.json", '{\n "extracted_at": "1",\n "x": 1\n}\n', 1700000000)
write(one, "extracted/r.json", '{\n "extracted_at": "1",\n "x": 1\n}\n', 1700000000)
for k in cs.KEEP:
    write(one, k + "/a.txt", k, 1700000000)
write(one, "html/x.html", "never travels", 1700000000)
(one / ".gitignore").write_text("html/\n")
(one / ".gitattributes").write_text("mtimes.tsv merge=union\n")
sh("init", "-q", "-b", cs.BRANCH, ".", cwd=one)
sh("remote", "add", "origin", str(tmp / "remote.git"), cwd=one)
quiet = open(os.devnull, "w")
stdout, sys.stdout = sys.stdout, quiet
try:
    cs.CACHE = str(one)
    cs.push("first")
    cs.CACHE = str(two)
    cs.HERE = str(tmp)
    cs.pull(str(tmp / "remote.git"))
    clean = cs.problems(str(two))
    time_kept = int((two / "packets" / "a.txt").stat().st_mtime)
    html = (two / "html").exists()
    write(two, "packets/2025/results/L1.json", "{}", 1700000500)
    os.utime(two / "packets" / "a.txt", (1700009999, 1700009999))
    moved = cs.problems(str(two))
    cs.restore_times(str(two))
    write(two, "extracted/s.json", '{\n "extracted_at": "2",\n "x": 1\n}\n', 1700000900)
    write(two, "extracted/r.json", '{\n "extracted_at": "2",\n "x": 2\n}\n', 1700000900)
    cs.push("a night")
    sent = cs.git("show", "--name-only", "--format=", "HEAD").stdout.split()
    s_time = int((two / "extracted/s.json").stat().st_mtime)
    cs.CACHE = str(one)
    behind = cs.behind()
    write(one, "packets/2025/results/L2.json", "{}", 1700000700)
    refused = False
    try:
        cs.pull()
    except SystemExit:
        refused = True
    cs.push("both machines")
    after = cs.problems(str(one))
    t1 = int((one / "packets/2025/results/L1.json").stat().st_mtime)
finally:
    sys.stdout = stdout
check("a fresh copy has every folder and time", clean == [])
check("the answer's time survives the trip", time_kept == 1700000000)
check("folders outside the list stay home", not html)
check("a new file and a changed time are both reported", len(moved) == 2)
check("an answer with only a new save stamp is not sent, a changed one is", "extracted/s.json" not in sent and "extracted/r.json" in sent)
check("the unsent answer keeps its old time", s_time == 1700000000)
check("the other machine sees it is behind", behind == 1)
check("pull refuses while answers here were never pushed", refused)
check("two machines' answers merge with their own times", t1 == 1700000500 and (one / "packets/2025/results/L2.json").exists())
check("after the merge only this machine's list is checked", all("another time" not in p for p in after))
check("tokens never reach an error message", cs.redact("https://a:b@github.com/x") == "https://github.com/x")
print("%d passed, %d failed" % (P, F))
sys.exit(1 if F else 0)
