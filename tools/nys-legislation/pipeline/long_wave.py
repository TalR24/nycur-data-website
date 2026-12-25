"""One wave of never-read long laws, outside the nightly draw (Tal, Dec 24 2026: read the rest of the long laws).
A window packet is about 45 KB, of which 22 KB is the same rules and answer schema. A wave writes those once and gives each window only its own text, so an agent
reads them once per chunk. Answer paths, manifest and ingest are the ordinary ones.
Usage: long_wave.py --max-windows N [--per-chunk 15] [--limit LAWS]   prints {"tag","rules","chunks","laws","windows"}; run nys-extract-session.js with
       {"session","rules","chunks"}. Warn Tal before waves that add up to more than about 5M subagent tokens."""
import argparse, json, re, sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import next_packet_batch as nb

META = "LAW METADATA (for context only):\n"
FOOT = re.compile(r"\nANSWER FORMAT: write ONLY a JSON object matching this schema to the exact path (\S+\.json) \(never any other folder\):\n")


def split_packet(text):
    """(rules, this window's own part, answer path, schema) of a full window packet."""
    i = text.index(META)
    m = FOOT.search(text, i)
    return text[:i], text[i:m.start()], m.group(1), text[m.end():].strip()


def compact(files, out):
    """Write out/rules.txt once and out/<window>.txt for each packet; every packet must carry the same rules and schema."""
    out.mkdir(parents=True, exist_ok=True)
    shared, made = None, []
    for f in files:
        rules, own, path, schema = split_packet(Path(f).read_text())
        if shared is None:
            shared = (rules, schema)
        if (rules, schema) != shared:
            raise SystemExit("rules differ in %s: re-emit its packets" % f)
        p = out / Path(f).name
        p.write_text(own.rstrip() + "\n\nANSWER: follow rules.txt and write ONLY the JSON object to the exact path %s\n" % path)
        made.append(p)
    r = out / "rules.txt"
    r.write_text(shared[0] + "\nANSWER FORMAT, for every packet: ONLY a JSON object matching this schema, written to the exact path the packet's last line names (never any other folder):\n" + shared[1] + "\n")
    return r, made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-windows", type=int, required=True); ap.add_argument("--per-chunk", type=int, default=15); ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--again", default="", help="law keys whose answers were set aside for a second reading")
    a = ap.parse_args()
    picks = nb.draw_long(a.limit, max_windows=a.max_windows)
    if a.again:
        want = a.again.split(",")          # a law already ingested has left the deferred lists, so it is built from its text
        signed = {l["key"]: l for y in {k[:4] for k in want} for l in json.load(open(nb.DATA / "signed" / (y + ".json")))}
        picks = [{"key": k, "law": signed[k], "text": (nb.TEXT_MARKED / (k + ".txt")).read_text()} for k in want] + [c for c in picks if c["key"] not in want]
    if not picks:
        print(json.dumps({"laws": 0, "windows": 0, "chunks": []})); return
    tag = datetime.now().strftime("%Y%m%d-%H%M")
    out = nb.PACKETS / "batches" / tag / "wave"
    rules, made = compact(nb.write_long_packets(picks), out)
    lists = []
    for i in range(0, len(made), a.per_chunk):
        l = out / ("%03d.lst" % (i // a.per_chunk)); l.write_text("\n".join(map(str, made[i:i + a.per_chunk])) + "\n"); lists.append(str(l))
    nb.record_long_draws([c["key"] for c in picks], tag)
    print(json.dumps({"tag": tag, "rules": str(rules), "chunks": lists, "laws": [c["key"] for c in picks], "windows": len(made), "bytes": sum(p.stat().st_size for p in made)}))


if __name__ == "__main__":
    main()
