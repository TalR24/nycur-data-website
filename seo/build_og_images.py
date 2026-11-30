#!/usr/bin/env python3
"""Build one 1200x630 link-preview card per post hub (posts/<hub>/index.html).

    python3 seo/build_og_images.py [--layout a|b] [--only HUB ...] [--refresh]
    python3 seo/build_og_images.py --options-dir DIR     # both layouts for the three option hubs
    python3 seo/build_og_images.py --sheet-only --contact-sheet FILE  # 4 per row, 600x315 tiles of assets/og/*.jpg
    (--contact-sheet FILE alongside a build also writes the sheet afterwards)
    python3 seo/build_og_images.py --apply-tags          # rewrite og:image / twitter:image on each hub page

Each card holds the hub's own <h1> (never shortened; if it does not fit in 4 lines
at 44px or larger the hub is reported and, in a normal build, rendered in the other
layout instead), its hero tag text, a screenshot of the hub's first chart
(first .hub-card subpage, .chart-card element, plot area from .c-plot when present)
and the SubLogo wordmark. Colours and fonts come from /assets/brand.css tokens.
Pages and fonts load through Playwright (pages from disk, no server).
Layout a "chart forward": title left 42%, chart crop right 58% edge to edge.
Layout b "title forward": title across the top, wide chart strip along the bottom.
"""
import argparse, base64, html, io, mimetypes, pathlib, re, sys, tempfile
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright
from PIL import Image

ROOT = next(p for p in pathlib.Path(__file__).resolve().parents if (p / 'CNAME').is_file())
HOST = 'http://ds.local/'
OUT = ROOT / 'assets' / 'og'
CACHE = pathlib.Path(tempfile.gettempdir()) / 'og_chart_cache'
OPTION_HUBS = ['urban-tech-summit-2026', 'croton-aqueduct', 'fair-housing-growth-strategy']
# fonts for every page; script CDNs so Chart.js-based chart pages render
ALLOWED = ('https://fonts.', 'https://cdn.jsdelivr.net/', 'https://cdnjs.cloudflare.com/', 'https://unpkg.com/', 'https://d3js.org/')
MIN_TITLE_PX = 44
MAX_LINES = 4
MAX_BYTES = 300 * 1024

CARD_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1200px;height:630px;overflow:hidden;background:var(--b-cream)}
.card{position:relative;width:1200px;height:630px;background:var(--b-cream);color:var(--b-ink)}
.tag{font-family:var(--b-sans);font-size:20px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--b-tangerine-deep)}
.rule{height:1px;background:var(--b-tangerine)}
.title{font-family:var(--b-display);font-weight:500;color:var(--b-ink);letter-spacing:-0.012em;line-height:1.14;overflow-wrap:break-word}
.mark{display:block;height:auto}
.shot{display:block;width:100%;height:100%;object-fit:cover;object-position:top left;background:#fff}
.a .left{position:absolute;left:0;top:0;width:504px;height:630px;padding:48px 40px 40px 48px;display:flex;flex-direction:column}
.a .rule{margin:16px 0 24px}
.a .title-box{flex:1;min-height:0}
.a .mark{width:240px;margin-top:16px}
.a .right{position:absolute;left:504px;top:0;width:696px;height:630px;border-left:1px solid var(--b-tangerine)}
.b .top{position:absolute;left:48px;right:48px;top:40px;height:370px}
.b .toprow{display:flex;justify-content:space-between;align-items:center}
.b .mark{width:240px}
.b .rule{margin:14px 0 20px}
.b .title-box{height:276px}
.b .strip{position:absolute;left:0;right:0;bottom:0;height:200px;border-top:1px solid var(--b-tangerine)}
"""

FIT_JS = """([start, min, maxLines]) => {
  const box = document.querySelector('.title-box'), t = document.querySelector('.title');
  const bh = box.clientHeight, bw = box.clientWidth;
  for (let px = start; px >= min; px -= 2) {
    t.style.fontSize = px + 'px';
    const lines = Math.round(t.getBoundingClientRect().height / (px * 1.14));
    if (lines <= maxLines && t.scrollWidth <= bw + 1 && t.getBoundingClientRect().height <= bh + 1) return {px, lines, ok: true};
  }
  const px = min; t.style.fontSize = px + 'px';
  return {px, lines: Math.round(t.getBoundingClientRect().height / (px * 1.14)), ok: false};
}"""


def serve_from(extra):
    def serve(route):
        rel = route.request.url.split('ds.local/', 1)[1].split('?')[0].split('#')[0]
        if rel in extra:
            return route.fulfill(status=200, body=extra[rel], content_type='text/html')
        p = ROOT / rel
        if p.is_dir() or rel.endswith('/') or rel == '':
            p = p / 'index.html'
        if not p.exists():
            return route.fulfill(status=404, body='')
        route.fulfill(status=200, body=p.read_bytes(), content_type=mimetypes.guess_type(str(p))[0] or 'text/plain')
    return serve


def new_page(browser, w, h, dsf=1, extra=None):
    ctx = browser.new_context(viewport={'width': w, 'height': h}, device_scale_factor=dsf)
    pg = ctx.new_page()
    # Playwright tries the most recently added route first: the catch-all goes in first
    pg.route('**/*', lambda r: r.continue_() if r.request.url.startswith(ALLOWED) else r.abort())
    pg.route(HOST + '**', serve_from(extra or {}))
    return ctx, pg


def clean(fragment):
    return html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>', ' ', fragment)))).strip()


# Hubs whose first card is a table or renders badly as a picture: use this chart page instead.
CHART_OVERRIDE = {
    'cso-reports-2026': 'ibo-comparison/',
    'public-restrooms': 'capital-by-project/',
    'fair-housing-growth-strategy': 'housing-need/',
    'streets-plan-2026': './program-breakdown/',
}


# Hubs whose chart is too wide for layout A's right panel (the crop hid the largest values) or is a table:
# these use the title-forward layout (Tal, Nov 30 2026).
LAYOUT_OVERRIDE = {h: 'b' for h in ('legislation-trackers-update', 'urban-tech-summit-2026', 'political-starlight',
                                    'cso-reports-2026', 'medicaid-provider-spending', 'g-train-weekend-shutdowns',
                                    'queensway-vs-queenslink', 'fair-housing-growth-strategy')}


def read_hub(hub):
    s = (ROOT / 'posts' / hub / 'index.html').read_text()
    h1 = re.search(r'<h1[^>]*>(.*?)</h1>', s, re.S)
    tag = re.search(r'class="hero-tag[^"]*"[^>]*>(.*?)</', s, re.S)
    card = re.search(r'<a[^>]*class="hub-card[^"]*"[^>]*>', s)
    href = re.search(r'href="([^"]+)"', card.group(0)).group(1) if card else None
    href = CHART_OVERRIDE.get(hub, href)
    return {'title': clean(h1.group(1)), 'tag': clean(tag.group(1)) if tag else '', 'href': href}


def capture_chart(browser, hub, href, refresh=False):
    """Return (png_bytes, source) where source is plot, chart-card, fallback or none."""
    CACHE.mkdir(exist_ok=True)
    cf = CACHE / f'{hub}.png'
    cs = CACHE / f'{hub}.src'
    if cf.exists() and not refresh:
        return cf.read_bytes(), cs.read_text()
    if not href:
        return None, 'none (no hub-card)'
    url = urljoin(f'{HOST}posts/{hub}/', href)
    ctx, pg = new_page(browser, 1280, 900, dsf=2)
    try:
        pg.goto(url, wait_until='load', timeout=30000)
        pg.evaluate('document.fonts.ready')
        pg.wait_for_timeout(1000)
        pg.locator('.chart-card').first.scroll_into_view_if_needed()
        pg.wait_for_timeout(3000)
        src = 'chart-card'
        node = pg.locator('.chart-card').first
        if node.count() == 0:
            src = 'fallback'
            for sel in ('.chart-wrap', '.chart-container', '#chart', 'main svg', 'main table', 'svg'):
                if pg.locator(sel).count():
                    node = pg.locator(sel).first
                    break
            else:
                return None, 'none (no chart element)'
        plot = node.locator('.c-plot').first
        if src == 'chart-card' and plot.count():
            bb = plot.bounding_box()
            if bb and bb['width'] > 300 and bb['height'] > 150:
                node, src = plot, 'plot'
        png = node.screenshot()
        if src == 'plot' and ink_fraction(png) < 0.06:  # plot crop is mostly blank: use the whole card
            png, src = pg.locator('.chart-card').first.screenshot(), 'chart-card (plot was blank)'
        cf.write_bytes(png)
        cs.write_text(src)
        return png, src
    finally:
        ctx.close()


def ink_fraction(png):
    im = Image.open(io.BytesIO(png)).convert('L')
    im.thumbnail((300, 300))
    px = list(im.getdata())
    return sum(1 for v in px if v < 235) / len(px)


def card_html(layout, title, tag, chart_png, mark_svg):
    img = ''
    if chart_png:
        img = '<img class="shot" src="data:image/png;base64,%s">' % base64.b64encode(chart_png).decode()
    mark = '<img class="mark" src="data:image/svg+xml;base64,%s">' % base64.b64encode(mark_svg).decode()
    t, g = html.escape(title), html.escape(tag)
    if layout == 'a':
        body = (f'<div class="left"><div class="tag">{g}</div><div class="rule"></div>'
                f'<div class="title-box"><h1 class="title">{t}</h1></div>{mark}</div>'
                f'<div class="right">{img}</div>')
    else:
        body = (f'<div class="top"><div class="toprow"><div class="tag">{g}</div>{mark}</div><div class="rule"></div>'
                f'<div class="title-box"><h1 class="title">{t}</h1></div></div>'
                f'<div class="strip">{img}</div>')
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@400;500&family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
            '<link rel="stylesheet" href="/assets/brand.css">'
            f'<style>{CARD_CSS}</style></head><body><div class="card {layout}">{body}</div></body></html>')


def render(browser, hub, info, chart_png, layout):
    """Return (jpeg_bytes, fit dict)."""
    mark = (ROOT / 'assets' / 'brand' / 'SubLogo_C.svg').read_bytes()
    page_html = card_html(layout, info['title'], info['tag'], chart_png, mark).encode()
    ctx, pg = new_page(browser, 1200, 630, extra={'__card.html': page_html})
    try:
        pg.goto(HOST + '__card.html', wait_until='load')
        pg.evaluate('document.fonts.ready')
        pg.wait_for_timeout(400)
        fit = pg.evaluate(FIT_JS, [60 if layout == 'a' else 76, MIN_TITLE_PX, MAX_LINES])
        pg.wait_for_timeout(100)
        png = pg.screenshot(clip={'x': 0, 'y': 0, 'width': 1200, 'height': 630})
    finally:
        ctx.close()
    im = Image.open(io.BytesIO(png)).convert('RGB')
    for q in (85, 80, 75, 70):
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=q, optimize=True)
        if buf.tell() <= MAX_BYTES:
            break
    return buf.getvalue(), fit


def hubs():
    return sorted(p.name for p in (ROOT / 'posts').iterdir() if p.is_dir() and (p / 'index.html').exists())


def contact_sheet(dest):
    files = sorted(OUT.glob('*.jpg'))
    cols, tw, th = 4, 600, 315
    rows = -(-len(files) // cols)
    sheet = Image.new('RGB', (cols * tw, rows * th), 'white')
    for i, f in enumerate(files):
        sheet.paste(Image.open(f).convert('RGB').resize((tw, th), Image.LANCZOS), ((i % cols) * tw, (i // cols) * th))
    pathlib.Path(dest).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest)
    print(f'contact sheet: {len(files)} cards -> {dest}')


def apply_tags():
    n = 0
    for hub in hubs():
        p = ROOT / 'posts' / hub / 'index.html'
        s = p.read_text()
        url = f'https://data.nycuriosity.com/assets/og/{hub}.jpg'
        new = re.sub(r'(<meta\s+(?:property="og:image"|name="twitter:image")\s+content=")[^"]*(")', r'\g<1>' + url + r'\2', s)
        if new != s:
            p.write_text(new)
            n += 1
            print('tags updated:', hub)
    print(f'{n} pages changed')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--layout', choices=['a', 'b'], default='a')
    ap.add_argument('--only', nargs='*')
    ap.add_argument('--refresh', action='store_true', help='re-capture chart screenshots')
    ap.add_argument('--options-dir')
    ap.add_argument('--contact-sheet')
    ap.add_argument('--sheet-only', action='store_true', help='only rebuild the contact sheet from assets/og')
    ap.add_argument('--apply-tags', action='store_true')
    a = ap.parse_args()
    if a.apply_tags:
        return apply_tags()
    if a.sheet_only:
        return contact_sheet(a.contact_sheet)
    allhubs = hubs()
    print(f'{len(allhubs)} hub folders found under posts/ (directories containing index.html)')
    todo = OPTION_HUBS if a.options_dir else (a.only or allhubs)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for hub in todo:
            info = read_hub(hub)
            png, src = capture_chart(b, hub, info['href'], a.refresh)
            if src != 'chart-card' and src != 'plot':
                print(f'  NOTE {hub}: chart source = {src}')
            if a.options_dir:
                d = pathlib.Path(a.options_dir)
                d.mkdir(parents=True, exist_ok=True)
                for lay in 'ab':
                    jpg, fit = render(b, hub, info, png, lay)
                    name = f'{hub}_{lay}' + ('' if fit['ok'] else '_OVERFLOW')
                    (d / f'{name}.jpg').write_bytes(jpg)
                    print(f'  {name}.jpg {len(jpg)//1024} KB title {fit["px"]}px {fit["lines"]} lines ok={fit["ok"]} chart={src}')
                continue
            OUT.mkdir(parents=True, exist_ok=True)
            lay = LAYOUT_OVERRIDE.get(hub, a.layout)
            jpg, fit = render(b, hub, info, png, lay)
            used = lay
            if not fit['ok']:
                other = 'b' if lay == 'a' else 'a'
                print(f'  FIT FAIL {hub}: layout {lay} needs >{MAX_LINES} lines at {MIN_TITLE_PX}px; trying layout {other}')
                jpg2, fit2 = render(b, hub, info, png, other)
                if fit2['ok']:
                    jpg, fit, used = jpg2, fit2, other
                else:
                    print(f'  FAILED {hub}: title does not fit in either layout; not written')
                    continue
            (OUT / f'{hub}.jpg').write_bytes(jpg)
            print(f'  {hub}.jpg {len(jpg)/1024:.0f} KB layout {used} title {fit["px"]}px {fit["lines"]} lines chart={src}')
        b.close()
    if a.contact_sheet:
        contact_sheet(a.contact_sheet)


if __name__ == '__main__':
    main()
