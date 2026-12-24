#!/usr/bin/env python3
"""Fail when a post chart changed but its preview images did not.

Why: on Dec 17 2026 a chart was redrawn and the hub's link preview kept showing the old one
until Tal noticed. For every post hub this pairs each chart page with the images made from it
(assets/og/<hub>.jpg, assets/og/<hub>--<chart>.jpg, assets/thumbs/...) and compares both with
the fingerprints in seo/preview_state.json. The chart fingerprint covers the .chart-card
markup, the page's own scripts and the hub's own data files the page names, so menu, footer
and head edits do not trigger it. It cannot see changes in data loaded from a tool's folder.

Run from data_website:
  python3 seo/check_previews.py                      # exit 1 if an image is out of date
  python3 seo/check_previews.py --record             # after rebuilding and LOOKING at the images
  python3 seo/check_previews.py --record --same <hub>  # the edit does not show in that hub's images
  python3 seo/check_previews.py --history            # compare with git: was the chart changed after the image?
Rebuild with: seo/make_thumbs.py --hub <hub>, and seo/build_og_images.py --only <hub> --refresh
"""
import argparse, hashlib, json, os, re, subprocess, sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_thumbs as mt  # noqa: E402
import build_og_images as og  # noqa: E402

ROOT = mt.ROOT
STATE = os.path.join(ROOT, 'seo', 'preview_state.json')


def disk(rel):
    p = os.path.join(ROOT, rel)
    return open(p, 'rb').read() if os.path.isfile(p) else None


def at(commit):
    def read(rel):
        r = subprocess.run(['git', 'show', f'{commit}:{rel}'], cwd=ROOT, capture_output=True)
        return r.stdout if r.returncode == 0 else None
    return read


def chart_hash(page, read=disk):
    raw = read(page)
    if raw is None:
        return None
    s = raw.decode('utf-8', 'replace')
    parts = re.findall(r'<figure[^>]*chart-card.*?</figure>', s, re.S)
    parts += re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', s, re.S)
    if not re.search(r'<figure[^>]*chart-card', s):
        body = re.search(r'<main.*?</main>', s, re.S)
        parts.append(body.group(0) if body else s)
    h = hashlib.sha256(re.sub(r'\s+', ' ', ' '.join(parts)).encode())
    here = os.path.dirname(page)
    for ref in sorted(set(re.findall(r'''["']([^"'\s]+\.(?:json|csv))["']''', ' '.join(parts)))):
        rel = ref.lstrip('/') if ref.startswith('/') else os.path.normpath(os.path.join(here, ref))
        if rel.startswith('/'.join(page.split('/')[:2]) + '/'):
            h.update(read(rel) or b'')
    return h.hexdigest()[:16]


def pairs():
    out = {}
    base = os.path.join(ROOT, 'posts')
    for hub in sorted(os.listdir(base)):
        if not os.path.isfile(os.path.join(base, hub, 'index.html')):
            continue
        charts = mt.hub_charts(hub)
        for i, url in enumerate(charts):
            page = url.strip('/') + '/index.html'
            if not page.startswith('posts/'):
                continue
            out['assets/thumbs/' + mt.card_thumb_name(hub, url, i == 0)] = (hub, page)
            out[f"assets/og/{hub}--{url.rstrip('/').split('/')[-1]}.jpg"] = (hub, page)
        href = og.read_hub(hub)['href'] if charts else None
        if href:
            page = href.strip('/') if href.startswith('/') else os.path.normpath(os.path.join('posts', hub, href))
            if page.startswith('posts/'):
                out[f'assets/og/{hub}.jpg'] = (hub, page + '/index.html')
    return {img: v for img, v in out.items() if disk(img) is not None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--record', action='store_true')
    ap.add_argument('--same', nargs='*', default=[])
    ap.add_argument('--history', action='store_true')
    a = ap.parse_args()
    state = json.load(open(STATE)) if os.path.isfile(STATE) else {}
    todo, stale, new = pairs(), [], {}
    for img, (hub, page) in sorted(todo.items()):
        now = {'chart': chart_hash(page), 'image': hashlib.sha256(disk(img)).hexdigest()[:16]}
        old = state.get(img)
        if a.history:
            c = subprocess.run(['git', 'log', '-1', '--format=%h', '--', img], cwd=ROOT, capture_output=True, text=True).stdout.strip()
            if c and chart_hash(page, at(c)) not in (None, now['chart']):
                stale.append((hub, img, page))
            continue
        if old and old['chart'] != now['chart'] and old['image'] == now['image'] and hub not in a.same:
            stale.append((hub, img, page))
            new[img] = old
        else:
            new[img] = now
    for hub, img, page in stale:
        print(f'FAIL  {img} is older than its chart ({page}); rebuild hub {hub}')
    if a.record:
        with open(STATE, 'w') as f:
            json.dump(new, f, indent=1, sort_keys=True)
            f.write('\n')
        print('recorded', len(new))
    print(f'{len(todo)} preview images checked, {len(stale)} out of date')
    return 1 if stale else 0


if __name__ == '__main__':
    sys.exit(main())
