"""Carry pipeline/cache between machines (Tal, Dec 25 2026: the nightly cycle moved from the Mac to a cloud routine).

pipeline/cache is git-ignored here. It is its own checkout of the branch `nys-cache` of the private premium repo, so a night's new answers
travel as a small commit. The branch never deploys. File times matter: next_packet_batch.py and the re-ask history compare an answer's mtime with the
recorded one, and git does not keep mtimes, so mtimes.tsv holds them.

Usage: cache_sync.py pull [--remote URL]   clone (or update) pipeline/cache, then restore every file time
       cache_sync.py push [-m TEXT]        record file times, commit the kept folders, push
       cache_sync.py behind                exit 1 when another machine pushed answers this cache lacks (night_close.py runs it first)
       cache_sync.py check                 exit 1 unless the kept folders are present and every file time matches mtimes.tsv
The remote URL defaults to the origin of a nycur-data-premium checkout beside this repo. No model calls."""
import argparse, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
BRANCH = "nys-cache"
# html, memo and bills_full stay out: they only feed the conversion to text_marked, and the fetch workflow gets them again
KEEP = ("packets", "extracted", "text_marked", "text", "passages", "agency_sources")
TIMES = "mtimes.tsv"


def git(*args, cwd=None, check=True):
    r = subprocess.run(["git"] + list(args), cwd=cwd or CACHE, capture_output=True, text=True)
    if check and r.returncode:
        raise SystemExit("cache sync: git %s failed: %s" % (args[0], redact(r.stderr.strip()[-400:])))
    return r


def redact(s):
    return re.sub(r"://[^/@\s]+@", "://", s)


def default_remote():
    for d in (os.path.join(os.path.dirname(REPO), "nycur-data-premium"), "/tmp/premium"):
        if os.path.isdir(os.path.join(d, ".git")):
            return git("remote", "get-url", "origin", cwd=d).stdout.strip()
    raise SystemExit("cache sync: no nycur-data-premium checkout beside this repo; pass --remote")


def files(cache=None):
    cache = cache or CACHE
    out = []
    for k in KEEP:
        for root, dirs, names in os.walk(os.path.join(cache, k)):
            dirs.sort()
            out += [os.path.relpath(os.path.join(root, n), cache) for n in names if n != ".DS_Store"]
    return sorted(out)


def write_times(cache=None):
    cache = cache or CACHE
    fs = files(cache)
    with open(os.path.join(cache, TIMES), "w") as f:
        f.writelines("%s\t%d\n" % (p, int(os.stat(os.path.join(cache, p)).st_mtime)) for p in fs)
    return len(fs)


def read_times(cache=None):
    """A union merge can leave two lines for one file; the later time wins."""
    cache = cache or CACHE
    out = {}
    with open(os.path.join(cache, TIMES)) as f:
        for line in f:
            p, t = line.rstrip("\n").rsplit("\t", 1)
            out[p] = max(int(t), out.get(p, 0))
    return out


def restore_times(cache=None):
    cache = cache or CACHE
    n = 0
    for p, t in read_times(cache).items():
        fp = os.path.join(cache, p)
        if os.path.exists(fp):
            os.utime(fp, (t, t))
            n += 1
    return n


def problems(cache=None):
    cache = cache or CACHE
    if not os.path.exists(os.path.join(cache, TIMES)):
        return ["mtimes.tsv is missing"]
    probs = ["folder %s is missing" % k for k in KEEP if not os.path.isdir(os.path.join(cache, k))]
    want = read_times(cache)
    have = {p: int(os.stat(os.path.join(cache, p)).st_mtime) for p in files(cache)}
    for name, s in (("missing", set(want) - set(have)), ("not listed", set(have) - set(want)), ("with another time", {p for p in want if p in have and want[p] != have[p]})):
        if s:
            probs.append("%d files %s, first %s" % (len(s), name, sorted(s)[0]))
    return probs


def pull(remote=None):
    if not os.path.isdir(os.path.join(CACHE, ".git")):
        if os.path.isdir(CACHE) and os.listdir(CACHE):
            raise SystemExit("cache sync: %s holds files but is not a checkout; nothing was touched" % CACHE)
        git("clone", "-q", "--depth", "1", "--single-branch", "--branch", BRANCH, remote or default_remote(), CACHE, cwd=HERE)
    else:
        if git("status", "--porcelain", "--", *KEEP).stdout.strip():
            raise SystemExit("cache sync: this cache has answers that were never pushed; run push first")
        git("fetch", "-q", "origin", BRANCH)
        git("checkout", "-q", "--", TIMES)
        git("merge", "-q", "--ff-only", "FETCH_HEAD")
    print("cache pull: %d file times restored" % restore_times())


def behind():
    """Commits on the branch that this cache lacks. Rebuilding the database from an old cache would drop another machine's answers."""
    if not os.path.isdir(os.path.join(CACHE, ".git")):
        return 0
    if git("fetch", "-q", "origin", BRANCH, check=False).returncode:
        print("cache sync: the branch could not be reached, not compared")
        return 0
    return int(git("rev-list", "--count", "HEAD..FETCH_HEAD").stdout.strip() or 0)


def drop_restamped():
    """Every ingest rewrites `extracted_at` in about 11,000 saved answers. Put back the files where nothing else changed, with their old times."""
    if git("rev-parse", "-q", "--verify", "HEAD", check=False).returncode:
        return 0
    same, cur, only = [], None, True
    for line in git("diff", "-U0", "--no-renames", "--", "extracted").stdout.splitlines() + ["diff --git end"]:
        if line.startswith("diff --git"):
            if cur and only:
                same.append(cur)
            cur, only = None, True
        elif line.startswith("+++ "):
            cur = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif line[:1] in "+-" and not line.startswith("--- ") and '"extracted_at"' not in line[:24]:
            only = False
    if same:
        subprocess.run(["git", "checkout", "-q", "--pathspec-from-file=-"], cwd=CACHE, input="\n".join(same), text=True, check=True)
        old = read_times()
        for f in same:
            if f in old:
                os.utime(os.path.join(CACHE, f), (old[f], old[f]))
    return len(same)


def push(message):
    drop_restamped()
    n = write_times()
    git("add", "--", TIMES, ".gitignore", ".gitattributes", *[k for k in KEEP if os.path.isdir(os.path.join(CACHE, k))])
    if git("diff", "--cached", "--quiet", check=False).returncode:
        git("commit", "-q", "-m", message)
    for attempt in range(5):
        if git("push", "-q", "origin", "HEAD:" + BRANCH, check=False).returncode == 0:
            print("cache push: %d files, commit %s" % (n, git("rev-parse", "--short", "HEAD").stdout.strip()))
            return
        # another machine pushed first: file times merge by union, anything else that clashes stops here for a person
        r = git("pull", "-q", "--no-rebase", "--no-edit", "origin", BRANCH, check=False)
        if git("diff", "--name-only", "--diff-filter=U", check=False).stdout.strip():
            git("merge", "--abort", check=False)
            raise SystemExit("cache sync: the same answer changed on two machines; nothing was pushed")
        if r.returncode == 0:
            restore_times()
        time.sleep(5 * (attempt + 1))
    raise SystemExit("cache sync: push failed after 5 attempts")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("pull", "push", "behind", "check"))
    ap.add_argument("--remote")
    ap.add_argument("-m", default="NYS tracker cache: nightly answers")
    a = ap.parse_args()
    if a.cmd == "pull":
        pull(a.remote)
    elif a.cmd == "push":
        push(a.m)
    elif a.cmd == "behind":
        n = behind()
        print("cache sync: %d commits behind; run cache_sync.py pull" % n if n else "cache sync: up to date")
        sys.exit(1 if n else 0)
    else:
        probs = problems()
        print("\n".join("FAIL " + p for p in probs) or "cache check: OK, %d files" % len(read_times()))
        sys.exit(1 if probs else 0)


if __name__ == "__main__":
    main()
