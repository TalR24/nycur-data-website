#!/usr/bin/env python3
"""
Check that unpushed local pages work in a real browser.

Serves a site repo on a temporary 127.0.0.1 port, loads each page in headless
Chromium, scrolls it, and reports JavaScript errors, console errors, failed or
4xx/5xx requests, data requests answered with HTML, load-failure messages,
sideways overflow, blank or empty charts, broken images, NaN or undefined in
the text, blank pages and text stuck on "Loading". Saves a full-page screenshot
of each page at the viewport width, plus viewport-height slices of pages taller
than 2000 px. File names are matched case-sensitively, as on GitHub
Pages. A redirect to another origin is reported and its destination is not
loaded. Each page runs in its own process, which is killed when it passes
--page-timeout.

Usage:
  python3 verify_page.py --root <repo root> <page path> [<page path> ...]

A page path may carry a query string or a hash. --allow silences console
errors, JavaScript errors and failed requests, and nothing else.

Exit code: 0 when no page has an error, 1 when any page does, 2 for a usage or
startup problem.

The blank SVG detector comes from site_health/check_site.py, which runs it
against production.
"""

import argparse
import functools
import json
import multiprocessing
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

SITE_HEALTH = Path(__file__).resolve().parents[1] / "site_health"
DESKTOP_HEIGHT = 900
MOBILE_VIEWPORT = {"width": 390, "height": 844}
LOAD_TIMEOUT_MS = 45000
LAUNCH_TIMEOUT_S = 60
SCROLL_PAUSE_MS = 100
SCROLL_SETTLE_MS = 500
MAX_SCROLL_STEPS = 200
ANALYTICS_HOST = "cloudflareinsights.com"
SLICE_OVER_PX = 2000
MAX_SLICES = 12
CORS_BLOCK = re.compile(r"Access to .+? at '([^']+)' from origin .+blocked by CORS policy")
INSTALL_HINT = (
    "Install hint: pip3 install --user playwright, then "
    "python3 -m playwright install chromium "
    "(notes in .claude/skills/local-toolchain/SKILL.md)."
)


# Legends and tooltips are not chart containers. One rule for every container check.
ASIDE_JS = r"""const aside = el =>
    /legend|tooltip/i.test(el.id + ' ' + (el.getAttribute('class') || ''));"""

# Blank charts that check_site's SVG detector does not see. WebGL canvases cannot
# be read back reliably, so only their size is checked.
BLANK_CHART_JS = """
() => {
  const bad = [], unsure = [];
  const shown = el => el.checkVisibility({checkVisibilityCSS: true});
  const name = el => el.id || el.getAttribute('class') || 'unnamed';
  __ASIDE__
  const WRAPPERS = '[class*="c-plot"], [class*="c-bars"]';
  // Anything inside a container that can be read as data.
  const holdsMark = el => Array.from(el.querySelectorAll('*')).some(k => {
    if (!shown(k)) return false;
    if (/^(svg|canvas|table|img|iframe|video)$/i.test(k.tagName)) return true;
    for (let n = k; n !== el; n = n.parentElement) if (aside(n)) return false;
    if (k.matches(WRAPPERS)) return false;
    const r = k.getBoundingClientRect();
    if (r.width >= 1 && r.height >= 1
        && /bar|row|cell|dot|tile|item/i.test(k.getAttribute('class') || '')) return true;
    const style = getComputedStyle(k);
    const painted = style.backgroundImage !== 'none'
      || !/^(transparent|rgba\(.*, 0\))$/.test(style.backgroundColor);
    return painted && r.width >= 4 && r.height >= 4;
  });
  document.querySelectorAll('canvas').forEach(el => {
    if (!shown(el)) return;
    const r = el.getBoundingClientRect();
    if (!el.width || !el.height || !r.width || !r.height) {
      bad.push('blank chart canvas (zero size): ' + name(el));
      return;
    }
    try {
      const ctx = el.getContext('2d');
      if (!ctx) return;
      const data = ctx.getImageData(0, 0, el.width, el.height).data;
      let drawn = false, varied = false;
      for (let i = 0; i < data.length && !(drawn && varied); i += 4) {
        if (data[i + 3]) drawn = true;
        if (data[i] !== data[0] || data[i + 1] !== data[1] || data[i + 2] !== data[2]
            || data[i + 3] !== data[3]) varied = true;
      }
      if (!drawn) bad.push('blank chart canvas (nothing drawn): ' + name(el));
      else if (!varied) unsure.push('blank chart canvas (one colour): ' + name(el));
    } catch (e) {
      unsure.push('canvas could not be read, it may be tainted: ' + name(el));
    }
  });
  document.querySelectorAll('svg').forEach(el => {
    if (!shown(el)) return;
    const kids = Array.from(el.children);
    if (kids.length && kids.every(k => /^(defs|symbol|style|title)$/i.test(k.tagName))) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) bad.push('blank chart SVG (zero size): ' + name(el));
  });
  document.querySelectorAll('[id*="chart" i], [class*="chart" i], ' + WRAPPERS).forEach(el => {
    if (!(el instanceof HTMLElement) || !shown(el) || aside(el)) return;
    if (/^(CANVAS|IMG|IFRAME|VIDEO|OBJECT|EMBED|INPUT|SELECT|TEXTAREA|HR|BR)$/.test(el.tagName)) return;
    const size = el.getBoundingClientRect();
    if (size.width < 100) return;
    if (!el.children.length && !el.textContent.trim()) {
      bad.push('blank chart container: ' + name(el));
      return;
    }
    // A wrapper with something in it, but nothing that shows a value.
    if (!/^(DIV|FIGURE|SECTION)$/.test(el.tagName)) return;
    if (/note|caption|foot|actions|controls|toolbar|title|head|label|deck/i.test(name(el))) return;
    if (el.closest('details:not([open]), [hidden], [aria-hidden="true"]')) return;
    // No height of its own, but what it holds spills into view.
    if (size.height < 1 && getComputedStyle(el).overflowY === 'visible'
        && Array.from(el.querySelectorAll('*')).some(k => k.getBoundingClientRect().height > 1)) return;
    if (el.innerText.replace(/\s+/g, ' ').trim().length >= 20 || holdsMark(el)) return;
    bad.push('blank chart container: ' + name(el));
  });
  return {errors: bad, warnings: unsure};
}
""".replace("__ASIDE__", ASIDE_JS)

# Everything else that is read from the finished page.
PAGE_JS = r"""
async () => {
  const errors = [], warnings = [];
  const shown = el => el.checkVisibility({checkVisibilityCSS: true});
  const box = el => el.getBoundingClientRect();
  const name = el => el.id || el.getAttribute('class') || 'unnamed';
  const squash = text => (text || '').replace(/\s+/g, ' ').trim();
  const textOf = el => {
    if (el instanceof HTMLElement) {
      return /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(el.tagName) ? '' : squash(el.innerText);
    }
    return el.tagName === 'text' ? squash(el.textContent) : '';
  };
  const all = Array.from(document.querySelectorAll('body *'));
  __ASIDE__

  // Load-failure messages: the page caught its own data error.
  const FAILED = /failed to (load|fetch)|(could not|couldn't) (be )?(load|fetched)|data failed|unable to load|error loading|did not load/i;
  const plain = el => textOf(el).replace(/\u2019/g, "'");
  const count = text => text ? text.split(' ').length : 0;
  const said = all.filter(el => shown(el) && box(el).height && FAILED.test(plain(el)));
  // Judge the innermost element that carries the message.
  said.filter(el => !said.some(other => other !== el && el.contains(other))).forEach(el => {
    if (!el.closest('[role="alert"], [class*="error" i]')) {
      const p = el.closest('p'), text = plain(p || el);
      // In a heading, list item or cell, only a short sentence of its own is a notice.
      const sentence = text.split(/[.!?\u2026](?:\s|$)/).find(s => FAILED.test(s)) || text;
      if (el.closest('h1, h2, h3, h4, h5, h6, li, td, th') && count(sentence) > 8) return;
      const names = p && count(text) <= 20 && /(could not|couldn't) be loaded|failed to load/i.test(text)
        && /\b(data|chart|map|table|results|page)\b/i.test(text);
      if (!names) {
        // A notice is short. A sentence in a paragraph is prose.
        if (count(text) > 25 || (p && count(text) > 12)) return;
        // In a short sentence, a notice still opens with its message.
        if (p && count(text) > 8 && count(text.slice(0, text.search(FAILED)).trim()) > 3) return;
      }
    }
    errors.push('load failure message: "' + textOf(el).slice(0, 200) + '"');
  });

  // Stuck on "Loading". The notice has to be the whole text of the element.
  const notice = (text, el) => {
    if (!/^(loading|fetching|please wait)\b.{0,40}(\u2026|\.\.\.)?$/i.test(text)) return false;
    if (/(\u2026|\.\.\.)$/.test(text) || /^please wait/i.test(text)) return true;
    // Without an ellipsis, a longer phrase or a heading is a title, not a notice.
    return text.split(' ').length <= 3 && !el.closest('h1, h2, h3, h4, h5, h6');
  };
  // Table cells, list items, links, labels and headings name things that load.
  const NAMES = 'td, th, li, a, option, label, h1, h2, h3, h4, h5, h6';
  const titled = (el, text) => !/(\u2026|\.\.\.)$/.test(text)
    && Boolean(el.closest(NAMES) || (el.parentElement && el.parentElement.closest('p'))
               || Array.from(el.querySelectorAll(NAMES)).some(k => textOf(k) === text));
  const stuck = [];
  for (const el of all) {
    if (stuck.some(f => f.contains(el)) || !shown(el)) continue;
    const r = box(el);
    if (!r.height) continue;
    const text = textOf(el);
    const cls = el.getAttribute('class') || '';
    const seen = () => r.width && el.checkVisibility({checkVisibilityCSS: true, checkOpacity: true});
    if (notice(text, el) && !titled(el, text)) {
      errors.push('stuck on "' + text + '"');
    } else if (seen() && (el.getAttribute('aria-busy') === 'true'
        || (/spinner/i.test(cls) && text.length < 80)
        // A "loading" class with words in it is a status note, not a loader.
        || (/loading/i.test(cls) && !text && !el.querySelector('img, svg, canvas')))) {
      errors.push('stuck loading indicator: ' + el.tagName.toLowerCase() + ' ' + name(el));
    } else continue;
    stuck.push(el);
  }

  // Chart containers squashed to nothing.
  document.querySelectorAll('[id*="chart" i], [class*="chart" i], [class*="c-body"]').forEach(el => {
    if (!(el instanceof HTMLElement) || !shown(el)) return;
    const style = getComputedStyle(el), r = box(el);
    if (style.display === 'inline' || style.display === 'contents') return;
    if (r.width < 100 || r.height >= 1) return;
    // Collapsed on purpose.
    if (el.closest('details:not([open]), [hidden], [aria-hidden="true"]')) return;
    if (aside(el) || /note|caption|foot|actions|controls|toolbar/i.test(name(el))) return;
    if (!el.children.length && !el.textContent.trim()) return;  // reported as an empty container
    const spills = style.overflowY === 'visible' && Array.from(el.querySelectorAll('*'))
      .some(k => box(k).width > 1 && box(k).height > 1);
    if (!spills) errors.push('chart container with zero height: ' + name(el));
  });

  // Charts with no data marks.
  // The shared chart classes (c-grid, c-refline) are chart furniture too.
  const GRID = /^(c-)?([xy][-_]?)?grid([-_]?lines?)?([-_]?[xy])?$/i;
  const axis = el => (el.getAttribute('class') || '').split(/\s+/)
    .some(c => /axis|tick|domain|^c-refline$/i.test(c) || GRID.test(c));
  // Parts of a chart that say nothing about its data.
  const furniture = el => axis(el) || (el.getAttribute('class') || '').split(/\s+/)
    .some(c => /legend|annotation|bracket|background|overlay/i.test(c)
               || /(^|[-_])(key|band|bg|hover|guide|ref)s?($|[-_])/i.test(c));
  const SHAPES = 'path, rect, circle, ellipse, line, polyline, polygon, image, use, foreignObject';
  document.querySelectorAll('svg').forEach(svg => {
    const r = box(svg);
    if (!shown(svg) || r.width <= 200 || r.height <= 100) return;
    if (svg.closest('header, nav, footer, button, a')) return;  // decoration or an icon
    // An svg with no shape at all is left to the blank SVG detector.
    if (!svg.querySelector(SHAPES + ', text')) return;
    const drawn = Array.from(svg.querySelectorAll(SHAPES)).filter(m => {
      for (let n = m; n && n !== svg; n = n.parentElement) {
        if (/^(defs|symbol|clipPath|mask|marker|pattern)$/.test(n.tagName)) return false;
      }
      return true;
    });
    const rects = drawn.map(box).filter(b => b.width || b.height);
    const across = Math.max(...rects.map(b => b.right)) - Math.min(...rects.map(b => b.left));
    const down = Math.max(...rects.map(b => b.bottom)) - Math.min(...rects.map(b => b.top));
    // A straight line from one side of the plot to the other is a gridline.
    const gridline = m => {
      if (m.tagName !== 'line') return false;
      const b = box(m);
      return (b.height < 1.5 && b.width >= 0.5 * r.width && b.width >= 0.9 * across)
          || (b.width < 1.5 && b.height >= 0.5 * r.height && b.height >= 0.9 * down);
    };
    const size = m => m.getBBox ? m.getBBox() : box(m);
    const within = (m, test) => {
      for (let n = m; n && n !== svg; n = n.parentElement) if (test(n)) return true;
      return false;
    };
    // A small square with its words beside it is a legend key, classed or not.
    const swatch = m => {
      const t = m.nextElementSibling, b = box(m);
      if (m.tagName !== 'rect' || !t || t.tagName !== 'text' || b.width > 20 || b.height > 20) return false;
      const words = box(t);
      return words.left >= b.right - 1 && words.left - b.right <= 40
        && words.top < b.bottom && words.bottom > b.top;
    };
    const keys = drawn.filter(swatch);
    const holdsKey = m => m.tagName === 'rect' && keys.some(k => {
      const o = box(m), i = box(k);
      return k !== m && o.left <= i.left && o.right >= i.right && o.top <= i.top && o.bottom >= i.bottom;
    });
    // A rect over the whole picture is a background or a hover catcher.
    const backdrop = m => m.tagName === 'rect'
      && box(m).width >= 0.9 * r.width && box(m).height >= 0.9 * r.height;
    const data = drawn.filter(m => {
      if (within(m, furniture) || keys.includes(m) || holdsKey(m) || backdrop(m)) return false;
      const b = size(m);
      const solid = /^(rect|image|foreignObject)$/.test(m.tagName);
      if (solid ? !(b.width && b.height) : !(b.width || b.height)) return false;
      return !gridline(m);
    });
    const solidShapes = data.filter(m => size(m).width && size(m).height).length;
    if (solidShapes) {
      // Axes or gridlines that frame a plot, around a lone shape.
      const framed = drawn.some(m => (within(m, axis) || gridline(m))
        && (box(m).width >= 0.5 * r.width || box(m).height >= 0.5 * r.height));
      if (solidShapes === 1 && framed) {
        warnings.push('chart SVG may have no data (one shape besides the axes): ' + name(svg));
      }
      return;
    }
    const kids = Array.from(svg.children).filter(k => !/^(defs|title|desc|style)$/.test(k.tagName));
    if (data.length && data.every(m => m.tagName === 'line')) {
      warnings.push('chart SVG may have no data (only lines and text): ' + name(svg));
    } else if (data.length) {
      errors.push('chart SVG has no data, every mark has zero area: ' + name(svg));
    } else if (kids.every(k => k.tagName === 'g' && axis(k))) {
      errors.push('chart SVG has axes but no data: ' + name(svg));
    } else {
      errors.push('chart SVG has no data marks: ' + name(svg));
    }
  });

  document.querySelectorAll('table').forEach(t => {
    if (!shown(t) || !t.tHead) return;
    if (!Array.from(t.tBodies).some(b => b.rows.length)) {
      warnings.push('table has headings and no rows: ' + name(t));
    }
  });

  // Broken values in the text. NaN counts wherever it is glued; "undefined" is
  // also an English word, so it counts only where a value belongs.
  // Units may follow NaN ($NaNk, NaNx). "NaNa" alone is a name.
  const NAN = /(?<![A-Za-z])NaN(?!a(?![A-Za-z]))/;
  const EMPTY = /(?<![\w-])undefined(?![\w-])|\[object Object\]/;
  const valueSlot = (token, el) => {
    const whole = squash(el.textContent);
    const word = token.replace(/[[\]]/g, '\\$&');
    // A short label with a word before the value: "District undefined".
    const short = whole.replace(/\[object Object\]/g, 'x').split(' ')
      .filter(w => /[A-Za-z0-9]/.test(w)).length <= 4;
    if (new RegExp(word + '%').test(whole)
        || (short && new RegExp('[A-Za-z][^A-Za-z[]*\\s[^A-Za-z[]*' + word + '(?![\\w-])').test(whole))) {
      return true;
    }
    return whole.replace(/^[^A-Za-z[]+|[^A-Za-z\]]+$/g, '') === token
      || new RegExp('[:=$\u20ac\u00a3]\\s*' + word + '(?![\\w-])').test(whole)
      || new RegExp('^' + word + ' [A-Za-z]+\\.?$').test(whole);  // a count before its noun
  };
  const walker = document.createTreeWalker(document.body || document.documentElement,
                                           NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (!el || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(el.tagName)) continue;
    let found = node.textContent.match(NAN);
    if (!found) {
      found = node.textContent.match(EMPTY);
      if (found && !valueSlot(found[0], el)) found = null;
    }
    if (!found || !shown(el) || !el.getClientRects().length) continue;
    errors.push('"' + found[0] + '" in the text: "' + squash(node.textContent).slice(0, 80) + '"');
  }

  for (const img of document.querySelectorAll('img')) {
    if (!img.getAttribute('src') || !img.complete || img.naturalWidth || !shown(img)) continue;
    // decode() succeeds for a valid SVG that has no size of its own.
    try { await img.decode(); } catch (e) { errors.push('broken image: ' + img.src.slice(0, 200)); }
  }

  const words = squash(document.body && document.body.innerText);
  if (words.length < 50 && !Array.from(document.querySelectorAll('img, canvas, svg')).some(shown)) {
    errors.push('blank page: ' + words.length + ' visible characters and no image or chart');
  }

  // The part of the page between header and footer has to hold something.
  let middle = Array.from(document.querySelectorAll('main'));
  const header = document.querySelector('body > header');
  const footer = document.querySelector('body > footer');
  const between = !middle.length && header && footer;
  if (between) {
    for (let el = header.nextElementSibling; el && el !== footer; el = el.nextElementSibling) {
      middle.push(el);
    }
  }
  if (middle.length || between) {
    const PICTURES = 'img, canvas, svg, iframe, form';
    const held = middle.filter(shown);
    const length = squash(held.map(textOf).join(' ')).length;
    if (length < 30 && !held.some(el => el.matches(PICTURES)
        || Array.from(el.querySelectorAll(PICTURES)).some(shown))) {
      errors.push('empty main: ' + length + ' visible characters and no image, chart or form');
    }
  }

  // Upright bars that stop at one height although their numbers differ.
  const series = new Map();
  for (const bar of all) {
    if (!/(^|[\s_-])bar($|[\s_-])/i.test(bar.getAttribute('class') || '') || !shown(bar)) continue;
    const r = box(bar), item = bar.parentElement;
    const number = (item.textContent.match(/\d[\d,]*(\.\d+)?/) || [])[0];
    if (!number) continue;
    const key = item.parentElement;
    if (!series.has(key)) series.set(key, []);
    series.get(key).push({height: r.height, width: r.width, value: parseFloat(number.replace(/,/g, ''))});
  }
  series.forEach((bars, parent) => {
    if (bars.length < 4) return;
    const top = Math.max(...bars.map(b => b.height));
    const tallest = bars.filter(b => top - b.height < 1);
    // Upright bars only: a horizontal bar's height is its thickness.
    if (top < 40 || tallest.some(b => top <= b.width * 1.2)) return;
    const values = tallest.map(b => b.value);
    const high = Math.max(...values), low = Math.min(...values);
    if (values.length >= 3 && high - low > 0.05 * high) {
      warnings.push(values.length + ' bars stop at the same height while their numbers run from '
                    + low + ' to ' + high + ': ' + name(parent));
    }
  });
  return {errors, warnings};
}
""".replace("__ASIDE__", ASIDE_JS)

# How far the page runs past the viewport, and the widest thing doing it.
OVERFLOW_JS = """
width => {
  const extra = document.documentElement.scrollWidth - width;
  if (extra <= 2) return null;
  // Excess that the page clips cannot be scrolled to.
  if ([document.documentElement, document.body]
      .some(el => /hidden|clip/.test(getComputedStyle(el).overflowX))) return null;
  const past = Array.from(document.querySelectorAll('body *')).filter(el => {
    if (el.getBoundingClientRect().right + window.scrollX <= width + 2) return false;
    for (let p = el.parentElement; p && p !== document.body && p !== document.documentElement;
         p = p.parentElement) {
      if (getComputedStyle(p).overflowX !== 'visible') return false;
    }
    return true;
  });
  let widest = document.body;
  let best = 0;
  past.forEach(el => {
    const w = el.getBoundingClientRect().width;
    if (w >= best) { widest = el; best = w; }
  });
  if (!past.length) {  // text running out of a box that fits: take the deepest such box
    document.querySelectorAll('body *').forEach(el => {
      if (getComputedStyle(el).overflowX === 'visible'
          && el.getBoundingClientRect().left + window.scrollX + el.scrollWidth > width + 2) widest = el;
    });
  }
  const label = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id :
    Array.from(el.classList).slice(0, 3).map(c => '.' + c).join(''));
  const path = [];
  for (let el = widest; el && el !== document.body && path.length < 3; el = el.parentElement) {
    path.unshift(label(el));
    if (el.id) break;
  }
  return {extra: extra, selector: path.join(' > ') || 'body'};
}
"""

class LaunchError(Exception):
    """The browser did not start."""


class _Handler(SimpleHTTPRequestHandler):
    def send_head(self):
        if not self._case_matches():
            self.send_error(404, "File not found")
            return None
        return super().send_head()

    def _case_matches(self):
        """False when the request differs in case from the name on disk."""
        target = self.translate_path(self.path)
        parts = [p for p in os.path.relpath(target, self.directory).split(os.sep) if p != "."]
        if os.path.isdir(target) and os.path.exists(os.path.join(target, "index.html")):
            parts.append("index.html")
        folder = self.directory
        for part in parts:
            entry = os.path.join(folder, part)
            if os.path.exists(entry) and part not in os.listdir(folder):
                return False
            folder = entry
        return True

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # the browser dropping a connection is not a finding


@contextmanager
def serve(root):
    """Serve root on a free 127.0.0.1 port; yields the base URL."""
    server = _Server(("127.0.0.1", 0), functools.partial(_Handler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def load_detectors():
    """Import check_site for its detector scripts, without writing bytecode there."""
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(SITE_HEALTH))
    try:
        import check_site
    finally:
        sys.path.remove(str(SITE_HEALTH))
        sys.dont_write_bytecode = previous
    return check_site


def resolve_page(root, arg):
    """Return the file for a page argument, relative to root. Raises ValueError."""
    target = Path(arg)
    if not target.is_absolute():
        target = root / target
    target = target.resolve()
    if target.is_dir():
        target = target / "index.html"
    try:
        rel = target.relative_to(root)
    except ValueError:
        raise ValueError("page is outside the root: %s" % arg)
    if not target.is_file():
        raise ValueError("page does not exist: %s" % target)
    return rel


def url_for(base, rel):
    text = rel.as_posix()
    if rel.name == "index.html":
        text = text[: -len("index.html")]
    return "%s/%s" % (base, quote(text))


def split_page(root, arg):
    """Split a page argument into its path and its query string or hash."""
    if not (root / arg).exists():
        found = re.search(r"[?#]", arg)
        if found:
            return arg[:found.start()], arg[found.start():]
    return arg, ""


def shot_name(rel, suffix):
    stem = rel.as_posix()
    if stem.endswith(".html"):
        stem = stem[: -len(".html")]
    return re.sub(r"[^A-Za-z0-9_.-]", "-", stem.replace("/", "__")) + suffix + ".png"


def scroll_through(page):
    """Scroll to the bottom a viewport at a time, then return to the top."""
    jump = "y => window.scrollTo({top: y, behavior: 'instant'})"
    step = page.viewport_size["height"]
    for number in range(1, MAX_SCROLL_STEPS + 1):
        if number * step >= page.evaluate("() => document.documentElement.scrollHeight"):
            break
        page.evaluate(jump, number * step)
        page.wait_for_timeout(SCROLL_PAUSE_MS)
    page.evaluate(jump, 10 ** 7)
    page.wait_for_timeout(SCROLL_PAUSE_MS)
    page.evaluate(jump, 0)
    page.wait_for_timeout(SCROLL_SETTLE_MS)


def asks_for_data(request):
    """True when the address or the Accept header says data is expected back."""
    if urlparse(request.url).path.lower().endswith((".json", ".geojson", ".topojson", ".csv")):
        return True
    return (request.resource_type in ("fetch", "xhr")
            and re.search("json|csv", request.headers.get("accept", "").lower()) is not None)


def answered_with_html(response):
    """True when a data request got a web page back."""
    path = urlparse(response.url).path.lower()
    content_type = response.headers.get("content-type", "").lower()
    if not path.endswith(".json"):
        if response.request.resource_type not in ("fetch", "xhr"):
            return False
        if "svg" in content_type or "xml" in content_type:
            return False  # these start with "<" and are meant to
    if content_type.startswith("text/html"):
        return True
    try:
        return response.body().lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")
    except Exception:
        return False  # no body to read, as after a navigation


def file_is_html(url):
    """Ask the local server again, for a .json answer the page never finished reading."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=5) as answer:
            return answer.read(512).lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")
    except OSError:
        return False


def take_screenshots(page, shot):
    """Full page at the viewport width, then slices of a tall page."""
    width, step = page.viewport_size["width"], page.viewport_size["height"]
    height = max(step, page.evaluate("() => document.documentElement.scrollHeight"))

    def capture(path, top, size):
        page.screenshot(path=str(path), full_page=True, timeout=30000,
                        clip={"x": 0, "y": top, "width": width, "height": size})
        saved.append(str(path))

    saved = []
    capture(shot, 0, height)
    left_out = 0
    if height > SLICE_OVER_PX:
        count = -(-height // step)
        left_out = max(0, count - MAX_SLICES)
        for number in range(min(count, MAX_SLICES)):
            top = number * step
            capture(shot.with_name("%s__part%02d.png" % (shot.stem, number + 1)),
                    top, min(step, height - top))
    return saved, left_out


def check_load(browser, detectors, url, viewport, wait_ms, shot):
    """Load one page in a fresh context. Returns a dict of findings.

    errors can be silenced with --allow; hard errors cannot.
    """
    errors = []
    hard = []
    responses = []
    finished = set()
    warnings = []
    seen_urls = set()
    ignored = set()  # requests this script stopped itself
    pending = {}
    offsite = []  # cross-origin addresses the page tried to move to
    note = None
    document = 0  # how many documents the main frame has committed
    navigating = False
    issued = {}  # request to the document that made it
    aborted = []
    netloc = urlparse(url).netloc

    def network(finding, request_url):
        if request_url in ignored:
            return
        seen_urls.add(request_url)
        if urlparse(request_url).netloc == netloc:
            errors.append(finding)
        else:
            warnings.append("third-party " + finding)

    resource_messages = []

    def on_console(msg):
        if msg.type != "error":
            return
        source = msg.location.get("url", "")
        blocked = CORS_BLOCK.match(msg.text)
        if blocked and urlparse(blocked.group(1)).netloc != netloc:
            # A third party refusing the local origin is its failure, not the page's.
            warnings.append("third-party console.error: %s" % msg.text[:200])
        elif msg.text.startswith("Failed to load resource") and source:
            resource_messages.append((msg.text[:200], source))
        else:
            where = " (%s)" % source if source else ""
            errors.append("console.error: %s%s" % (msg.text[:200], where))

    context = browser.new_context(viewport=viewport)
    saved = []
    left_out = 0
    try:
        page = context.new_page()
        context.new_cdp_session(page).send("Network.setCacheDisabled", {"cacheDisabled": True})

        def on_route(route):
            request = route.request
            target = urlparse(request.url)
            host = target.hostname or ""
            if host == ANALYTICS_HOST or host.endswith("." + ANALYTICS_HOST):
                ignored.add(request.url)
                route.abort()
            elif (request.is_navigation_request() and request.frame == page.main_frame
                    and target.netloc != netloc):
                offsite.append(request.url)
                ignored.add(request.url)
                route.fulfill(status=204)  # the browser stays on the current document
            else:
                route.continue_()

        context.route("**/*", on_route)
        page.on("console", on_console)
        page.on("pageerror", lambda err: errors.append("JS error: %s" % str(err)[:200]))

        def on_response(resp):
            request = resp.request
            pending.pop(request, None)  # answered, whether or not the body arrives
            if (request.is_navigation_request() and resp.status >= 400
                    and request.frame == page.main_frame
                    and urlparse(resp.url).netloc == netloc):
                seen_urls.add(resp.url)
                hard.append("main document HTTP %d: %s" % (resp.status, resp.url))
            elif resp.status >= 400:
                network("HTTP %d: %s" % (resp.status, resp.url), resp.url)
            elif urlparse(resp.url).netloc == netloc:
                responses.append(resp)
                # The headers are enough, whether or not the body is ever read.
                if (200 <= resp.status < 300 and asks_for_data(request)
                        and resp.headers.get("content-type", "").lower().startswith("text/html")):
                    hard.append("JSON request answered with HTML: %s" % resp.url)

        def on_request(req):
            nonlocal navigating
            pending[req] = req.url
            issued[req] = document
            if req.is_navigation_request() and req.frame == page.main_frame:
                navigating = True

        def on_navigated(frame):
            nonlocal document, navigating
            # A history change also lands here, with no navigation request before it.
            if frame == page.main_frame and navigating:
                document += 1
                navigating = False

        page.on("request", on_request)
        page.on("framenavigated", on_navigated)

        def on_request_finished(req):
            pending.pop(req, None)
            finished.add(req)

        page.on("requestfinished", on_request_finished)

        def on_request_failed(req):
            pending.pop(req, None)
            finding = "request failed: %s %s" % (req.failure, req.url)
            if req.failure == "net::ERR_ABORTED":
                aborted.append((req, finding))  # judged once the page stops moving
            else:
                network(finding, req.url)

        page.on("requestfailed", on_request_failed)
        page.on("response", on_response)
        loaded = False
        try:
            page.goto(url, wait_until="load", timeout=LOAD_TIMEOUT_MS)
            page.wait_for_timeout(wait_ms)
            if not offsite:
                scroll_through(page)
            final = urlparse(page.url)
            if offsite:
                note = "redirect stub to %s, destination not checked" % offsite[0]
                warnings.append(note)
            else:
                if final.path != urlparse(url).path:
                    note = "redirects to %s" % final.path
                for name in page.evaluate(detectors.BLANK_SVG_JS):
                    hard.append("blank chart SVG: %s" % name)
                for script in (BLANK_CHART_JS, PAGE_JS):
                    found = page.evaluate(script)
                    hard.extend(found["errors"])
                    warnings.extend(found["warnings"])
                wide = page.evaluate(OVERFLOW_JS, viewport["width"])
                if wide:
                    hard.append("sideways overflow: %d px past the %d px viewport, widest: %s"
                                % (wide["extra"], viewport["width"], wide["selector"]))
            for resp in list(responses):
                if resp.request in finished:
                    bad = answered_with_html(resp)
                else:
                    bad = urlparse(resp.url).path.lower().endswith(".json") and file_is_html(resp.url)
                if bad:
                    hard.append("JSON request answered with HTML: %s" % resp.url)
            loaded = True
        except Exception as e:
            hard.append("load failed: %s" % str(e)[:200])
        for request_url in list(pending.values()):
            if urlparse(request_url).netloc == netloc:
                warnings.append("request still pending: %s" % request_url)
        try:
            if loaded:
                saved, left_out = take_screenshots(page, shot)
            else:  # a short limit keeps a hung load inside the default page limit
                page.screenshot(path=str(shot), full_page=True, timeout=10000)
                saved = [str(shot)]
        except Exception as e:
            hard.append("screenshot failed: %s" % str(e)[:200])
        # A page that moves on cancels its own requests; that is not a failure.
        for req, finding in list(aborted):
            if offsite or issued.get(req, document) < document:
                seen_urls.add(req.url)
            else:
                network(finding, req.url)
        # A resource error with no matching network event still has to be reported.
        for text, source in list(resource_messages):
            if source not in seen_urls:
                network("console.error: %s (%s)" % (text, source), source)
    finally:
        context.close()
    return {"errors": errors, "hard": hard, "warnings": warnings, "screenshots": saved,
            "left_out": left_out, "note": note}


def _worker(conn, url, loads, wait_ms):
    """Child process: start a browser, run each load, send each result back."""
    try:
        from playwright.sync_api import sync_playwright
        detectors = load_detectors()
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as e:
                conn.send(("launch", "%s: %s" % (type(e).__name__, e)))
                return
            conn.send(("ready", None))
            for label, viewport, shot in loads:
                found = check_load(browser, detectors, url, viewport, wait_ms, shot)
                conn.send(("load", (label, found)))
            browser.close()
        conn.send(("done", None))
    except Exception as e:
        conn.send(("crash", "%s: %s" % (type(e).__name__, e)))


def kill_tree(pid):
    """Kill a process this script started, with all of its descendants."""
    listing = subprocess.check_output(["ps", "-A", "-o", "pid=,ppid="], universal_newlines=True)
    children = {}
    for line in listing.splitlines():
        child, parent = line.split()
        children.setdefault(int(parent), []).append(int(child))
    tree = [pid]
    for member in tree:
        tree.extend(children.get(member, []))
    for member in tree:
        try:
            os.kill(member, signal.SIGKILL)
        except ProcessLookupError:
            pass


def run_isolated(url, loads, wait_ms, page_timeout):
    """Run the loads in a child process. Returns (results, error or None)."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=_worker, args=(sender, url, loads, wait_ms))
    child.start()
    sender.close()
    results = []
    finished = False
    deadline = time.monotonic() + LAUNCH_TIMEOUT_S
    started = False
    try:
        while True:
            if not receiver.poll(max(0, deadline - time.monotonic())):
                if not started:
                    raise LaunchError("no browser after %d s" % LAUNCH_TIMEOUT_S)
                return results, ("page did not finish within %g s (script may be stuck)"
                                 % page_timeout)
            try:
                kind, value = receiver.recv()
            except EOFError:
                child.join(5)
                return results, "checker process died (exit code %s)" % child.exitcode
            if kind == "ready":
                started = True
                deadline = time.monotonic() + page_timeout
            elif kind == "load":
                results.append(value)
            elif kind == "launch":
                raise LaunchError(value)
            elif kind == "crash":
                return results, value
            else:
                finished = True
                return results, None
    finally:
        if finished:
            child.join(10)
        if child.is_alive():
            kill_tree(child.pid)
        child.join()
        receiver.close()


def verify(root, base, arg, opts, out):
    result = {"page": arg, "url": None, "redirect": None, "errors": [], "warnings": [],
              "allowed": [], "screenshots": [], "slices_left_out": 0}
    found = []  # (finding, whether --allow may silence it)
    try:
        path, suffix = split_page(root, arg)
        rel = resolve_page(root, path)
    except (ValueError, OSError) as e:
        found.append((str(e), False))
    else:
        result["url"] = url_for(base, rel) + suffix
        tag = "-" + re.sub(r"[^A-Za-z0-9_.-]", "-", suffix[1:])[:40] if suffix else ""
        loads = [("", {"width": opts.width, "height": DESKTOP_HEIGHT},
                  out / shot_name(rel, tag))]
        if opts.mobile:
            loads.append(("[mobile] ", MOBILE_VIEWPORT, out / shot_name(rel, tag + "-mobile")))
        done, failure = run_isolated(result["url"], loads, opts.wait_ms, opts.page_timeout)
        for label, load in done:
            found.extend((label + e, True) for e in load["errors"])
            found.extend((label + e, False) for e in load["hard"])
            result["warnings"].extend(label + w for w in load["warnings"])
            result["redirect"] = result["redirect"] or load["note"]
            result["screenshots"].extend(load["screenshots"])
            result["slices_left_out"] += load["left_out"]
        if failure:
            found.append((failure, False))
        elif len(done) < len(loads):
            found.append(("checker returned no result", False))
    merged = {}
    for finding, allowable in found:
        merged[finding] = merged.get(finding, True) and allowable
    for finding, allowable in merged.items():
        allowed = allowable and any(rx.search(finding) for rx in opts.allow)
        result["allowed" if allowed else "errors"].append(finding)
    result["warnings"] = list(dict.fromkeys(result["warnings"]))
    result["ok"] = not result["errors"]
    return result


def report(result):
    note = " (%s)" % result["redirect"] if result["redirect"] else ""
    print("%s %s%s" % ("OK" if result["ok"] else "FAIL", result["page"], note))
    for key, label in (("errors", "error"), ("warnings", "warning"), ("allowed", "allowed")):
        for finding in result[key]:
            print("    %s: %s" % (label, " ".join(finding.split())))
    for shot in result["screenshots"]:
        print("    screenshot: %s" % shot)
    if result["slices_left_out"]:
        print("    %d more slice(s) left out; see the full-page screenshot" % result["slices_left_out"])
    sys.stdout.flush()


def _regex(text):
    try:
        return re.compile(text)
    except re.error as e:
        raise argparse.ArgumentTypeError("bad regex %r: %s" % (text, e))


def _seconds(text):
    value = float(text)
    if not value > 0:
        raise argparse.ArgumentTypeError("must be above 0: %s" % text)
    return value


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Check local pages in headless Chromium.")
    ap.add_argument("pages", nargs="+", help="page files or folders, relative to the root or inside it")
    ap.add_argument("--root", required=True, help="site repo root to serve")
    ap.add_argument("--out", help="screenshot folder (default: a new temp folder)")
    ap.add_argument("--width", type=int, default=1280, help="desktop viewport width")
    ap.add_argument("--mobile", action="store_true", help="also check at 390x844")
    ap.add_argument("--wait-ms", type=int, default=3500, help="settle time after load")
    ap.add_argument("--page-timeout", type=_seconds, default=60.0,
                    help="seconds allowed per page before it is stopped")
    ap.add_argument("--json", help="also write the results to this file")
    ap.add_argument("--allow", action="append", default=[], type=_regex,
                    help="regex; matching console errors and failed requests are listed "
                         "as allowed (repeatable)")
    return ap.parse_args(argv)


def main(argv=None):
    opts = parse_args(argv)
    root = Path(opts.root).resolve()
    if not root.is_dir():
        print("ERROR: root is not a folder: %s" % root, file=sys.stderr)
        return 2
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as e:
        print("ERROR: import failed: %s\n%s" % (e, INSTALL_HINT), file=sys.stderr)
        return 2

    results = []
    crashed = False
    try:
        out = Path(opts.out) if opts.out else Path(tempfile.mkdtemp(prefix="verify_page_"))
        out.mkdir(parents=True, exist_ok=True)
        out = out.resolve()
        with serve(root) as base:
            for arg in opts.pages:
                results.append(verify(root, base, arg, opts, out))
                report(results[-1])
        if opts.json:
            failed = sum(1 for r in results if not r["ok"])
            summary = {"verified": len(results), "ok": len(results) - failed,
                       "failed": failed, "pages": results}
            target = Path(opts.json)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    except LaunchError as e:
        print("ERROR: browser did not start: %s\n%s" % (e, INSTALL_HINT), file=sys.stderr)
        return 2
    except Exception as e:
        print("ERROR: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        crashed = True

    failed = sum(1 for r in results if not r["ok"])
    if results or not crashed:
        print("verified %d page(s): %d ok, %d failed"
              % (len(results), len(results) - failed, failed))
    if crashed:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
