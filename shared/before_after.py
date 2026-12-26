#!/usr/bin/env python3
"""Before/after gallery for a multi-page design pass (site-design §0; Tal approved 94 pairs in one reply, Dec 26 2026).

Give it two folders of screenshots with matching file names (for example two runs of verify_page.py --out,
one on origin/main and one on the working tree). It writes one side-by-side image per pair and an
index.html that shows them all, before on the left.

Usage:
  python3 before_after.py <before dir> <after dir> <out dir> [--title "Pass name"] [--max-height 2200]

Files present in only one folder are listed at the end and skipped. Nothing is uploaded; open the
index.html locally. Delete the out dir once the pass is live.
"""
import html
import pathlib
import site
import sys

site.addsitedir(site.getusersitepackages())
from PIL import Image  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = sys.argv[1:]
    if len(args) < 3:
        print(__doc__)
        return 2
    title = opts[opts.index("--title") + 1] if "--title" in opts else "Before and after"
    max_h = int(opts[opts.index("--max-height") + 1]) if "--max-height" in opts else 2200
    if "--title" in opts:
        args = [a for a in args if a != title]
    if "--max-height" in opts:
        args = [a for a in args if a != str(max_h)]
    before, after, out = (pathlib.Path(a) for a in args[:3])
    out.mkdir(parents=True, exist_ok=True)
    names_b = {p.name for p in before.glob("*.png")}
    names_a = {p.name for p in after.glob("*.png")}
    rows = []
    for name in sorted(names_b & names_a):
        b = Image.open(before / name).convert("RGB")
        a = Image.open(after / name).convert("RGB")
        b = b.crop((0, 0, b.width, min(b.height, max_h)))
        a = a.crop((0, 0, a.width, min(a.height, max_h)))
        gap = 24
        sheet = Image.new("RGB", (b.width + a.width + gap, max(b.height, a.height)), "white")
        sheet.paste(b, (0, 0))
        sheet.paste(a, (b.width + gap, 0))
        sheet.save(out / name)
        rows.append(name)
    only = sorted(names_b ^ names_a)
    page = ["<!doctype html><meta charset='utf-8'><title>%s</title>" % html.escape(title),
            "<style>body{font:15px/1.5 -apple-system,Helvetica,Arial,sans-serif;margin:32px;color:#1a1208;background:#faf6f1}"
            "h1{font-size:24px}h2{font-size:14px;margin:28px 0 6px;font-weight:600}img{max-width:100%;border:1px solid #d9cdbb;background:#fff;display:block}</style>",
            "<h1>%s: before on the left, after on the right</h1>" % html.escape(title),
            "<p>%d pairs, local renders, top %d pixels of each page.</p>" % (len(rows), max_h)]
    for name in rows:
        page.append("<h2>%s</h2><img loading='lazy' src='%s'>" % (html.escape(name[:-4]), html.escape(name)))
    (out / "index.html").write_text("\n".join(page), encoding="utf-8")
    print("%d pairs -> %s" % (len(rows), out / "index.html"))
    if only:
        print("%d files in only one folder, skipped: %s" % (len(only), ", ".join(only[:8])))
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
