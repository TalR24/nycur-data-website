#!/usr/bin/env python3
"""
Check that unpushed local pages work in a real browser.

Serves a site repo on a temporary 127.0.0.1 port, loads each page in headless
Chromium, scrolls it, and reports JavaScript errors, console errors, failed or
4xx/5xx requests, blank charts and text stuck on "Loading". Saves a full-page
screenshot of each page. File names are matched case-sensitively, as on GitHub
Pages. A redirect to another origin is reported and its destination is not
loaded. Each page runs in its own process, which is killed when it passes
--page-timeout.

Usage:
  python3 verify_page.py --root <repo root> <page path> [<page path> ...]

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
CORS_BLOCK = re.compile(r"Access to .+? at '([^']+)' from origin .+blocked by CORS policy")
INSTALL_HINT = (
    "Install hint: pip3 install --user playwright, then "
    "python3 -m playwright install chromium "
    "(notes in .claude/skills/local-toolchain/SKILL.md)."
)


# Blank charts that check_site's SVG detector does not see. WebGL canvases cannot
# be read back reliably, so only their size is checked.
BLANK_CHART_JS = """
() => {
  const bad = [];
  const shown = el => el.checkVisibility({checkVisibilityCSS: true});
  const name = el => el.id || el.getAttribute('class') || 'unnamed';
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
      for (let i = 3; i < data.length; i += 4) if (data[i]) return;
      bad.push('blank chart canvas (nothing drawn): ' + name(el));
    } catch (e) {}
  });
  document.querySelectorAll('svg').forEach(el => {
    if (!shown(el)) return;
    const kids = Array.from(el.children);
    if (kids.length && kids.every(k => /^(defs|symbol|style|title)$/i.test(k.tagName))) return;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) bad.push('blank chart SVG (zero size): ' + name(el));
  });
  document.querySelectorAll('[id*="chart" i], [class*="chart" i]').forEach(el => {
    if (!(el instanceof HTMLElement) || !shown(el)) return;
    if (/^(CANVAS|IMG|IFRAME|VIDEO|OBJECT|EMBED|INPUT|SELECT|TEXTAREA|HR|BR)$/.test(el.tagName)) return;
    if (el.getBoundingClientRect().width >= 100 && !el.children.length && !el.textContent.trim()) {
      bad.push('blank chart container: ' + name(el));
    }
  });
  return bad;
}
"""

# Reads innerText, so text split across child elements still counts. Only the
# outermost matching element is reported.
STUCK_TEXT_JS = """
() => {
  const hits = [], found = [];
  document.querySelectorAll('body *').forEach(el => {
    if (!(el instanceof HTMLElement) || found.some(f => f.contains(el))) return;
    if (!el.checkVisibility({checkVisibilityCSS: true}) || !el.getBoundingClientRect().height) return;
    const text = (el.innerText || '').trim();
    if (text.length < 80 && /^Loading/i.test(text)) {
      found.push(el);
      hits.push(text);
    }
  });
  return hits;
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


def check_load(browser, detectors, url, viewport, wait_ms, shot):
    """Load one page in a fresh context. Returns a dict of findings."""
    errors = []
    warnings = []
    seen_urls = set()
    ignored = set()  # requests this script stopped itself
    pending = {}
    offsite = []  # cross-origin addresses the page tried to move to
    note = None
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
    saved = None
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
        page.on("request", lambda req: pending.__setitem__(req, req.url))
        page.on("requestfinished", lambda req: pending.pop(req, None))

        def on_request_failed(req):
            pending.pop(req, None)
            network("request failed: %s %s" % (req.failure, req.url), req.url)

        page.on("requestfailed", on_request_failed)
        page.on(
            "response",
            lambda resp: network("HTTP %d: %s" % (resp.status, resp.url), resp.url)
            if resp.status >= 400 else None,
        )
        shot_timeout = 30000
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
                    errors.append("blank chart SVG: %s" % name)
                errors.extend(page.evaluate(BLANK_CHART_JS))
                for text in page.evaluate(STUCK_TEXT_JS):
                    errors.append('stuck on "%s"' % text)
        except Exception as e:
            errors.append("load failed: %s" % str(e)[:200])
            shot_timeout = 10000  # keeps a hung load inside the default page limit
        for request_url in list(pending.values()):
            if urlparse(request_url).netloc == netloc:
                warnings.append("request still pending: %s" % request_url)
        try:
            page.screenshot(path=str(shot), full_page=True, timeout=shot_timeout)
            saved = str(shot)
        except Exception as e:
            errors.append("screenshot failed: %s" % str(e)[:200])
        # A resource error with no matching network event still has to be reported.
        for text, source in list(resource_messages):
            if source not in seen_urls:
                network("console.error: %s (%s)" % (text, source), source)
    finally:
        context.close()
    return {"errors": errors, "warnings": warnings, "screenshot": saved, "note": note}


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
              "allowed": [], "screenshots": []}
    found = []
    try:
        rel = resolve_page(root, arg)
    except (ValueError, OSError) as e:
        found.append(str(e))
    else:
        result["url"] = url_for(base, rel)
        loads = [("", {"width": opts.width, "height": DESKTOP_HEIGHT},
                  out / shot_name(rel, ""))]
        if opts.mobile:
            loads.append(("[mobile] ", MOBILE_VIEWPORT, out / shot_name(rel, "-mobile")))
        done, failure = run_isolated(result["url"], loads, opts.wait_ms, opts.page_timeout)
        for label, load in done:
            found.extend(label + e for e in load["errors"])
            result["warnings"].extend(label + w for w in load["warnings"])
            result["redirect"] = result["redirect"] or load["note"]
            if load["screenshot"]:
                result["screenshots"].append(load["screenshot"])
        if failure:
            found.append(failure)
    for finding in dict.fromkeys(found):
        allowed = any(rx.search(finding) for rx in opts.allow)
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
                    help="regex; matching errors are listed as allowed (repeatable)")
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
