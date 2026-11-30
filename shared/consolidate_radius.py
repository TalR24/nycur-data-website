#!/usr/bin/env python3
"""Collapse ad-hoc border-radius values onto the three brand tokens
(--b-radius-sm 6px, --b-radius 10px, --b-radius-pill 999px) from assets/brand.css.

    python3 shared/consolidate_radius.py --dry-run
    python3 shared/consolidate_radius.py --apply

Idempotent: values already var(--b-...) are left alone. Per-component mapping:
0-3px, %, em/rem/cqw/vw, inherit, page-local vars stay; 4-8px -> sm; 9-18px -> radius;
>=99px -> pill; 19-98px -> pill when the selector (or inline element class) matches
pill|chip|tag|badge|btn|button|toggle|filter|tab|switch|dot|avatar (plus chart-nav, the pill nav), else radius (reported).
"""
import re, subprocess, sys, pathlib, collections

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / 'CNAME').is_file())
EXCL_PREFIX = ('assets/brand/', 'seo/', 'state_capacity_ecosystem/',
               'tools/community-boards/block_party_july2026/', 'tools/community-boards/school-of-data-2026/')
# assets/chart.js holds the embed snippet people paste into other sites, where brand tokens do not exist.
EXCL_FILES = {'assets/chart.js', 'assets/brand.css',
              'tools/community-boards/cb_member_guide/handout.html',
              'tools/community-boards/member-guide/handout.html'}
PROP = re.compile(r'(border(?:-(?:top|bottom)-(?:left|right))?-radius\s*:\s*)([^;}"\'\n<]*)', re.I)
NUM = re.compile(r'^(-?\d*\.?\d+)px$', re.I)
PILLISH = re.compile(r'pill|chip|tag|badge|btn|button|toggle|filter|tab|switch|dot|avatar|chart-nav', re.I)


def files():
    out = subprocess.run(['git', 'ls-files', '*.html', '*.css', 'assets/*.js', 'assets/**/*.js'],
                         cwd=ROOT, capture_output=True, text=True).stdout.split()
    for f in sorted(set(out)):
        if f in EXCL_FILES or f.startswith(EXCL_PREFIX):
            continue
        p = ROOT / f
        if not p.is_file() or p.stat().st_size == 0:
            continue
        if f.endswith('.css') and not f.startswith('assets/'):
            continue
        if f.endswith('.js') and not f.startswith('assets/'):
            continue
        yield f, p


def context(text, pos):
    """Return selector/class text for the declaration at pos."""
    lb, rb = text.rfind('{', 0, pos), text.rfind('}', 0, pos)
    attr = max(text.rfind('style="', 0, pos), text.rfind("style='", 0, pos))
    if attr > max(lb, rb):  # inline style attribute
        tag = text.rfind('<', 0, attr)
        m = re.search(r'class\s*=\s*["\']([^"\']*)', text[tag:pos + 400] if tag >= 0 else '')
        return ('inline:' + (m.group(1) if m else '')), True
    # walk back to the unmatched '{'
    depth, i = 0, pos
    while i > 0:
        i -= 1
        c = text[i]
        if c == '}': depth += 1
        elif c == '{':
            if depth == 0: break
            depth -= 1
    start = max(text.rfind('}', 0, i), text.rfind('{', 0, i), text.rfind(';', 0, i), text.rfind('>', 0, i) if False else -1)
    return ' '.join(text[start + 1:i].split())[:120], False


def convert(tok, ctx, stats, large):
    m = NUM.match(tok)
    if not m:
        return tok
    v = float(m.group(1))
    if v < 4: return tok
    if v < 9: new = 'var(--b-radius-sm)'
    elif v < 19: new = 'var(--b-radius)'
    elif v < 99:
        if PILLISH.search(ctx): new = 'var(--b-radius-pill)'
        else:
            new = 'var(--b-radius)'; large.append((ctx, tok))
    else: new = 'var(--b-radius-pill)'
    stats[(tok, new)] += 1
    return new


def process(f, text, stats, large, localvars):
    n = 0
    def sub(m):
        nonlocal n
        pre, val = m.group(1), m.group(2)
        ctx, _ = context(text, m.start())
        imp = ''
        mi = re.search(r'\s*!important\s*$', val, re.I)
        if mi: imp, val = mi.group(0), val[:mi.start()]
        for lv in re.findall(r'var\(\s*(--(?!b-)[\w-]+)', val): localvars.add(lv)
        toks = re.split(r'(\s+|/)', val)
        new = ''.join(convert(t, ctx, stats, [] if False else large_f) if t.strip() and t != '/' else t for t in toks)
        if new != val: n += 1
        return pre + new + imp
    large_f = []
    out = PROP.sub(sub, text)
    for ctx, tok in large_f: large.append((f, ctx, tok))
    return out, n


def main():
    if '--apply' not in sys.argv and '--dry-run' not in sys.argv:
        sys.exit(__doc__)
    apply = '--apply' in sys.argv
    stats, large, localvars = collections.Counter(), [], set()
    perfile, skipped = {}, []
    defs = collections.defaultdict(set)
    for f, p in files():
        text = p.read_text(encoding='utf-8')
        if f.endswith('.html') and 'brand.css' not in text:
            skipped.append(f); continue
        if f.endswith('.html') and re.search(r'http-equiv=["\']refresh', text, re.I) and len(text) < 3000:
            skipped.append(f); continue
        if 'border' not in text.lower() or 'radius' not in text.lower():
            continue
        s0 = collections.Counter()
        lv = set()
        new, n = process(f, text, s0, large, lv)
        localvars |= lv
        for m in re.finditer(r'(--(?:radius|r|[\w-]*radius[\w-]*))\s*:\s*([^;}\n]+)', text):
            defs[m.group(1)].add(m.group(2).strip())
        if n:
            perfile[f] = sum(s0.values()); stats.update(s0)
            if apply: p.write_text(new, encoding='utf-8')
    print(f'files changed: {len(perfile)}  declarations (components) changed: {sum(stats.values())}')
    for (old, new), c in sorted(stats.items(), key=lambda x: -x[1]):
        print(f'  {old:>8} -> {new}: {c}')
    if '--per-file' in sys.argv:
        for f, c in sorted(perfile.items()): print(f'  {c:4d} {f}')
    print('local radius vars:')
    for v in sorted(localvars): print(f'  {v}: {sorted(defs.get(v, []))}')
    print(f'skipped html (no brand.css / stub): {len(skipped)}')
    print(f'large radius reduced to card radius: {len(large)}')
    seen = collections.Counter((f, c, t) for f, c, t in large)
    for (f, c, t), k in sorted(seen.items()): print(f'  {f} | {c} | {t} x{k}')


if __name__ == '__main__':
    main()
