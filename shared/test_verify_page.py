#!/usr/bin/env python3
"""Tests for verify_page.py. Needs Playwright and Chromium, no network."""

import contextlib
import io
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

sys.dont_write_bytecode = True
SHARED = Path(__file__).resolve().parent
sys.path.insert(0, str(SHARED))
import verify_page  # noqa: E402

SCRIPT = SHARED / "verify_page.py"
# Keeps a small fixture from counting as a blank page.
FILL = "<p>Enough visible words here that nobody reads this page as blank.</p>"
PAGES = {
    "clean/index.html": '<link rel="stylesheet" href="/assets/a.css"><p>Fine</p>'
                        '<svg width="200" height="100"><rect width="10" height="10"/></svg>',
    "assets/a.css": "p { color: black; }",
    "thrown.html": FILL + "<script>throw new Error('boom-marker')</script>",
    "missing.html": '<script src="/assets/nope.js"></script>',
    "third.html": FILL + '<script src="http://127.0.0.1:9/x.js"></script>',
    "loading.html": "<div>Loading data...</div>",
    "blank.html": '<svg id="empty-chart" width="300" height="200"></svg>',
}


def png(width, height):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    rows = (b"\0" + b"\x80\x40\x20" * width) * height
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def png_size(path):
    return struct.unpack(">II", path.read_bytes()[16:24])


# Stand-ins for the child process. Each breaks one thing, then runs the real one.
def crashing_worker(*args):
    def crash(*unused):
        raise RuntimeError("crash-marker")
    verify_page.check_load = crash
    verify_page._worker(*args)


def dying_worker(*args):
    verify_page.check_load = lambda *unused: os._exit(3)
    verify_page._worker(*args)


def no_screenshot_worker(*args):
    from playwright.sync_api import Page

    def fail(self, **unused):
        raise RuntimeError("shot-broke")
    Page.screenshot = fail
    verify_page._worker(*args)


def one_load_worker(conn, url, loads, wait_ms):
    """Report the first load only, then claim to be done."""
    result = {"errors": [], "hard": [], "warnings": [], "screenshots": [],
              "left_out": 0, "note": None}
    conn.send(("ready", None))
    conn.send(("load", ("", result)))
    conn.send(("done", None))


def short_load_worker(*args):
    verify_page.LOAD_TIMEOUT_MS = 1500
    verify_page._worker(*args)


def port_is_open(url):
    parsed = urlparse(url)
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((parsed.hostname, parsed.port)) == 0


class VerifyPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name).resolve()
        cls.root = base / "site"
        cls.out = base / "shots"
        for name, body in PAGES.items():
            target = cls.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            # An empty icon keeps the browser from asking for /favicon.ico.
            head = '<link rel="icon" href="data:,">' if name.endswith(".html") else ""
            target.write_text(head + body, encoding="utf-8")
        os.mkfifo(str(cls.root / "hang.bin"))  # the server blocks opening it

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_cli(self, *args, **kwargs):
        cmd = [sys.executable, str(SCRIPT), "--root", str(self.root),
               "--out", str(self.out), "--wait-ms", "200"] + list(args)
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=600, **kwargs)

    def assert_fails_with(self, page, text):
        done = self.run_cli(page)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("FAIL " + page, done.stdout)
        self.assertIn(text, done.stdout)
        self.assertIn("verified 1 page(s): 0 ok, 1 failed", done.stdout)

    def test_clean_page_passes(self):
        done = self.run_cli("clean/", str(self.root / "clean" / "index.html"), "--mobile")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("OK clean/", done.stdout)
        self.assertIn("verified 2 page(s): 2 ok, 0 failed", done.stdout)
        self.assertTrue((self.out / "clean__index.png").is_file())
        self.assertTrue((self.out / "clean__index-mobile.png").is_file())

    def test_thrown_error_fails(self):
        self.assert_fails_with("thrown.html", "boom-marker")

    def test_missing_same_origin_file_fails(self):
        self.assert_fails_with("missing.html", "/assets/nope.js")

    def test_third_party_failure_is_a_warning(self):
        done = self.run_cli("third.html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("warning: third-party", done.stdout)
        self.assertIn("http://127.0.0.1:9/x.js", done.stdout)

    def test_third_party_cors_block_is_a_warning(self):
        # A second local server is another origin and sends no CORS headers.
        with verify_page.serve(self.root) as other:
            (self.root / "cors.html").write_text(
                '<link rel="icon" href="data:,">' + FILL + '<script>fetch("%s/assets/a.css")'
                '.catch(function () {})</script>' % other, encoding="utf-8")
            done = self.run_cli("cors.html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("blocked by CORS policy", done.stdout)

    def test_stuck_loading_fails(self):
        self.assert_fails_with("loading.html", 'stuck on "Loading data..."')

    def test_blank_chart_fails(self):
        self.assert_fails_with("blank.html", "blank chart SVG: empty-chart")

    def test_missing_page_fails_without_traceback(self):
        done = self.run_cli("nope/", "clean/")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("page does not exist", done.stdout)
        self.assertIn("verified 2 page(s): 1 ok, 1 failed", done.stdout)
        self.assertNotIn("Traceback", done.stdout + done.stderr)

    def test_allow_turns_failure_into_pass_and_json_records_it(self):
        report = Path(self.tmp.name) / "report.json"
        done = self.run_cli("thrown.html", "--allow", "boom-marker", "--json", str(report))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("allowed: JS error: boom-marker", done.stdout)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual((data["verified"], data["failed"]), (1, 0))
        self.assertEqual(len(data["pages"][0]["allowed"]), 1)

    def test_server_is_shut_down_after_a_run(self):
        report = Path(self.tmp.name) / "shutdown.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = verify_page.main(["--root", str(self.root), "--out", str(self.out),
                                     "--wait-ms", "0", "--json", str(report), "clean/"])
        self.assertEqual(code, 0)
        url = json.loads(report.read_text(encoding="utf-8"))["pages"][0]["url"]
        self.assertFalse(port_is_open(url))

    def test_server_is_shut_down_after_an_exception(self):
        with self.assertRaises(RuntimeError):
            with verify_page.serve(self.root) as base:
                self.assertTrue(port_is_open(base))
                raise RuntimeError("stop")
        self.assertFalse(port_is_open(base))

    def test_usage_and_startup_problems_exit_2(self):
        self.assertEqual(self.run_cli().returncode, 2)
        self.assertEqual(self.run_cli("clean/", "--allow", "(").returncode, 2)
        done = self.run_cli("clean/", "--root", str(self.root / "no-such-folder"))
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)

    def write(self, name, body):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('<meta charset="utf-8"><link rel="icon" href="data:,">' + body,
                          encoding="utf-8")

    def test_stuck_script_is_stopped_and_the_run_continues(self):
        self.write("looplater.html", "<script>addEventListener('load', function () {"
                   "setTimeout(function () { while (true) {} }, 50) })</script>")
        self.write("looping.html", "<script>while (true) {}</script>")
        done = self.run_cli("looplater.html", "looping.html", "clean/",
                            "--page-timeout", "15", "--wait-ms", "500")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        for name in ("looplater.html", "looping.html"):
            self.assertIn("FAIL %s\n    error: page did not finish within 15 s "
                          "(script may be stuck)" % name, done.stdout)
        self.assertIn("OK clean/", done.stdout)
        self.assertIn("verified 3 page(s): 1 ok, 2 failed", done.stdout)
        left = subprocess.run(["pgrep", "-f", str(self.out)], stdout=subprocess.PIPE)
        self.assertEqual(left.stdout, b"")

    def test_blank_canvas_zero_size_svg_and_empty_container_fail(self):
        self.write("blanks.html", '<canvas id="cv" width="300" height="200"></canvas>'
                   '<canvas id="flat" width="300" height="0"></canvas>'
                   '<svg id="zh" width="600" height="0"></svg>'
                   '<div class="my-chart" style="width:300px;height:100px"></div>'
                   '<canvas id="drawn" width="50" height="50"></canvas>'
                   '<svg width="0" height="0"><defs></defs></svg>'
                   '<canvas id="hidden" style="display:none"></canvas>'
                   '<script>document.getElementById("drawn").getContext("2d")'
                   '.fillRect(0, 0, 9, 9)</script>')
        done = self.run_cli("blanks.html")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        for text in ("canvas (nothing drawn): cv", "canvas (zero size): flat",
                     "SVG (zero size): zh", "container: my-chart"):
            self.assertIn("error: blank chart " + text, done.stdout)
        self.assertEqual(done.stdout.count("error:"), 4, done.stdout)

    def test_redirects(self):
        stub = '<meta http-equiv="refresh" content="0; url=%s">'
        with verify_page.serve(self.root) as other:
            self.write("dest.html", '<script src="/gone.js"></script><p>dest</p>')
            self.write("away.html", stub % (other + "/dest.html"))
            self.write("moved.html", stub % "/clean/")
            self.write("moved-bad.html", stub % "/thrown.html")
            done = self.run_cli("away.html", "moved.html", "moved-bad.html")
        self.assertIn("OK away.html (redirect stub to %s/dest.html, destination not checked)"
                      % other, done.stdout)
        self.assertNotIn("gone.js", done.stdout)
        self.assertIn("OK moved.html (redirects to /clean/)", done.stdout)
        self.assertIn("FAIL moved-bad.html (redirects to /thrown.html)", done.stdout)
        self.assertIn("verified 3 page(s): 2 ok, 1 failed", done.stdout)

    def test_wrong_case_path_fails(self):
        self.write("case.html", '<link rel="stylesheet" href="/Assets/a.css">')
        self.assert_fails_with("case.html", "HTTP 404")

    def test_pending_request_is_a_warning(self):
        os.mkfifo(str(self.root / "stall.bin"))  # the server blocks opening it
        self.write("pending.html", FILL + "<script>addEventListener('load', function () {"
                   "fetch('/stall.bin') })</script>")
        done = self.run_cli("pending.html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"warning: request still pending: \S+/stall\.bin")

    def test_split_loading_text_fails_once_per_element(self):
        self.write("split.html", FILL + "<div>Loading <b>data</b></div>"
                   "<p><span></span>Loading chart</p><div><p>Loading map</p></div>"
                   '<div style="visibility:hidden">Loading hidden</div>')
        done = self.run_cli("split.html")
        for text in ("Loading data", "Loading chart", "Loading map"):
            self.assertEqual(done.stdout.count('stuck on "%s"' % text), 1, done.stdout)
        self.assertEqual(done.stdout.count("error:"), 3, done.stdout)

    def test_json_folder_is_created_and_other_errors_name_their_type(self):
        report = Path(self.tmp.name) / "new" / "deep" / "report.json"
        done = self.run_cli("clean/", "--json", str(report))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(report.is_file())
        done = self.run_cli("clean/", "--json", self.tmp.name)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("ERROR: IsADirectoryError", done.stderr)
        self.assertIn("verified 1 page(s): 1 ok, 0 failed", done.stdout)
        self.assertNotIn("Install hint", done.stderr)

    def test_browser_launch_failure_exits_2_with_hint(self):
        env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=str(Path(self.tmp.name) / "none"))
        done = self.run_cli("clean/", env=env)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("browser did not start", done.stderr)
        self.assertIn("Install hint", done.stderr)

    def test_analytics_requests_are_aborted_silently(self):
        self.write("beacon.html", '<script src="https://static.cloudflareinsights.com/b.js" '
                   "onerror=\"console.error('beacon-blocked')\"></script>")
        done = self.run_cli("beacon.html")
        self.assertIn("error: console.error: beacon-blocked", done.stdout)
        self.assertNotIn("cloudflareinsights", done.stdout.replace("b.js)", ""))
        self.assertNotIn("warning:", done.stdout)

    def test_content_drawn_or_broken_on_scroll_is_seen(self):
        watch = ("<div style='height:6000px'></div>%s<script>new IntersectionObserver("
                 "function (e) { if (e[0].isIntersecting) { %s } })"
                 ".observe(document.getElementById('lazy'))</script>")
        self.write("draws.html", watch % (
            "<svg id='lazy' width='600' height='300'></svg>",
            "document.getElementById('lazy').innerHTML = '<rect width=\"9\" height=\"9\"/>'"))
        self.write("breaks.html", watch % (
            "<div id='lazy' style='height:300px'></div>", "throw new Error('scroll-broke')"))
        done = self.run_cli("draws.html", "breaks.html")
        self.assertIn("OK draws.html", done.stdout)
        self.assertIn("FAIL breaks.html", done.stdout)
        self.assertIn("scroll-broke", done.stdout)

    def test_missing_playwright_exits_2_with_hint(self):
        fake = Path(self.tmp.name) / "fake" / "playwright"
        fake.mkdir(parents=True, exist_ok=True)
        (fake / "__init__.py").write_text("raise ImportError('no playwright here')\n")
        env = dict(os.environ, PYTHONPATH=str(fake.parent), PYTHONDONTWRITEBYTECODE="1")
        done = self.run_cli("clean/", env=env)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("no playwright here", done.stderr)
        self.assertIn("Install hint", done.stderr)

    def run_pages(self, pages, *args):
        """Write the pages, run them in one call, return (process, output per page)."""
        for name, body in pages.items():
            self.write(name, body)
        done = self.run_cli(*(list(pages) + list(args)))
        blocks = {}
        current = None
        for line in done.stdout.splitlines():
            if line.startswith(("OK ", "FAIL ")):
                current = line.split()[1]
                blocks[current] = line + "\n"
            elif line.startswith(" ") and current:
                blocks[current] += line + "\n"
        self.assertEqual(sorted(blocks), sorted(pages), done.stdout + done.stderr)
        return done, blocks

    def assert_ok(self, block):
        self.assertTrue(block.startswith("OK "), block)
        self.assertNotIn("    error:", block)

    def assert_failed(self, block, *texts):
        self.assertTrue(block.startswith("FAIL "), block)
        for text in texts:
            self.assertIn(text, block)

    def run_main(self, worker, *args):
        out = io.StringIO()
        with mock.patch.object(verify_page, "_worker", worker), contextlib.redirect_stdout(out):
            code = verify_page.main(["--root", str(self.root), "--out", str(self.out),
                                     "--wait-ms", "0", "--allow", "."] + list(args))
        return code, out.getvalue()

    def test_load_failure_message_fails(self):
        _, got = self.run_pages({
            "failed.html": FILL + "<div><p>Data failed to load.</p></div>",
            "failed-curly.html": FILL + "<p>The map couldn\u2019t be loaded</p>",
            "failed-twin.html": FILL + "<p style='display:none'>Data failed to load.</p><p>"
            + "A long account of why a page once failed to load for a reader. " * 5 + "</p>",
        })
        self.assert_failed(got["failed.html"], 'load failure message: "Data failed to load."')
        self.assert_failed(got["failed-curly.html"], "load failure message")
        self.assert_ok(got["failed-twin.html"])

    def test_html_answer_to_a_data_request_fails(self):
        (self.root / "bad.json").write_text("<!doctype html><title>Sign in</title>")
        (self.root / "bad.txt").write_text("\n <h1>Sign in</h1>")
        (self.root / "good.json").write_text('{"n": 1}')
        (self.root / "shape.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        ask = FILL + "<script>fetch('%s').then(r => r.text())</script>"
        _, got = self.run_pages({
            "html-json.html": ask % "/bad.json?v=2",
            "html-text.html": ask % "/bad.txt",
            "json-twin.html": ask % "/good.json" + "<script>fetch('/shape.svg')</script>",
        })
        self.assert_failed(got["html-json.html"], "JSON request answered with HTML: ",
                           "/bad.json?v=2")
        self.assert_failed(got["html-text.html"], "JSON request answered with HTML: ")
        self.assert_ok(got["json-twin.html"])

    def test_sideways_overflow_fails_and_the_shot_keeps_the_width(self):
        _, got = self.run_pages({
            "wide.html": FILL + "<div id='slab' style='width:900px;height:20px'>x</div>",
            "scroller.html": FILL + "<div style='overflow-x:auto'>"
            "<div style='width:900px;height:20px'>x</div></div>",
        }, "--mobile")
        self.assert_failed(got["wide.html"], "[mobile] sideways overflow: 518 px past the 390 px "
                           "viewport, widest: div#slab")
        self.assertEqual(got["wide.html"].count("error:"), 1, got["wide.html"])
        self.assert_ok(got["scroller.html"])
        self.assertEqual(png_size(self.out / "wide-mobile.png")[0], 390)

    def test_tall_pages_are_also_saved_in_slices(self):
        block = FILL + "<style>body{margin:0}</style><div style='height:%dpx'></div>"
        _, got = self.run_pages({"tall.html": block % 2900, "short.html": block % 1500,
                                 "huge.html": block % 12000})
        height = png_size(self.out / "tall.png")[1]
        self.assertGreater(height, 2900)
        parts = sorted(self.out.glob("tall__part*.png"))
        self.assertEqual([x.name for x in parts], ["tall__part%02d.png" % n for n in range(1, 5)])
        self.assertEqual(sum(png_size(x)[1] for x in parts), height)
        self.assertEqual(png_size(parts[0]), (1280, 900))
        for part in parts:
            self.assertIn("screenshot: %s" % part.resolve(), got["tall.html"])
        self.assertNotIn("__part", got["short.html"])
        self.assertEqual(len(list(self.out.glob("huge__part*.png"))), 12)
        self.assertIn("2 more slice(s) left out", got["huge.html"])

    def test_empty_charts_broken_values_and_broken_images_fail(self):
        (self.root / "corrupt.png").write_text("not an image")
        (self.root / "dot.png").write_bytes(png(2, 2))
        (self.root / "sizeless.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"/>')
        fill_canvas = ("<canvas id='c' width='300' height='150'></canvas><script>"
                       "var x = c.getContext('2d'); x.fillStyle = '#eee';"
                       "x.fillRect(0, 0, 300, 150); %s</script>")
        _, got = self.run_pages({
            "squashed.html": FILL + "<div id='trend-chart' style='height:0;overflow:hidden'>"
            "<svg width='600' height='300'><rect width='9' height='9'/></svg></div>",
            "axes.html": FILL + "<svg id='ax' width='600' height='300'><g class='x axis'>"
            "<path d='M0 0h9'/><text>1</text></g><g class='y axis'></g></svg>",
            "flat.html": FILL + fill_canvas % "",
            "nan.html": FILL + "<p>Total $NaN</p><p>undefined laws</p><p>[object Object]</p>",
            "picture.html": FILL + "<img src='/corrupt.png' width='30' height='30'>",
            "nothing.html": "<p>Too short</p>",
            "good.html": FILL + "<div class='chart' style='height:0'>"
            "<div style='height:50px'>shown</div></div>"
            "<svg width='600' height='300'><g class='axis'><path d='M0 0h9'/></g>"
            "<rect width='9' height='9'/></svg>" + fill_canvas % "x.fillStyle='#000';"
            "x.fillRect(1, 1, 9, 9);" + "<p>NaNa and an undefined-term</p>"
            "<img src='/dot.png'><img src='/sizeless.svg'><img src=''>",
        })
        self.assert_failed(got["squashed.html"], "chart container with zero height: trend-chart")
        self.assert_failed(got["axes.html"], "chart SVG has axes but no data: ax")
        self.assert_ok(got["flat.html"])
        self.assertIn("warning: blank chart canvas (one colour): c", got["flat.html"])
        self.assert_failed(got["nan.html"], '"NaN" in the text', '"undefined" in the text',
                           '"[object Object]" in the text')
        self.assert_failed(got["picture.html"], "broken image: ")
        self.assert_failed(got["nothing.html"], "blank page: 9 visible characters")
        self.assert_ok(got["good.html"])
        self.assertNotIn("warning:", got["good.html"])

    def test_unsure_findings_are_warnings(self):
        (self.root / "dot.png").write_bytes(png(2, 2))
        with verify_page.serve(self.root) as other:
            _, got = self.run_pages({
                "lines.html": FILL + "<svg id='ln' width='600' height='300'>"
                "<line x2='9'/><text>0</text></svg>",
                "tainted.html": FILL + "<canvas id='t' width='20' height='20'></canvas><script>"
                "var i = new Image(); i.onload = function () { t.getContext('2d')"
                ".drawImage(i, 0, 0) }; i.src = '%s/dot.png'</script>" % other,
                "rowless.html": FILL + "<table id='tb'><thead><tr><th>A</th></tr></thead>"
                "<tbody></tbody></table>",
                "rows.html": FILL + "<table><thead><tr><th>A</th></tr></thead>"
                "<tbody><tr><td>1</td></tr></tbody></table>",
            })
        for name, text in (("lines.html", "chart SVG may have no data (only lines and text): ln"),
                           ("tainted.html", "canvas could not be read, it may be tainted: t"),
                           ("rowless.html", "table has headings and no rows: tb")):
            self.assert_ok(got[name])
            self.assertIn("warning: " + text, got[name])
        self.assertNotIn("warning:", got["rows.html"])

    def test_bars_stopping_at_one_height_are_a_warning(self):
        def chart(heights):
            return FILL + "<div id='cols' style='display:flex;align-items:flex-end'>%s</div>" % "".join(
                "<div><span>%d</span><div class='col-bar' style='width:20px;height:%dpx'></div></div>"
                % (value, height) for value, height in zip((100, 700, 800, 900), heights))
        _, got = self.run_pages({"capped.html": chart((20, 116, 116, 116)),
                                 "scaled.html": chart((20, 90, 103, 116))})
        self.assertIn("warning: 3 bars stop at the same height while their numbers run from "
                      "700 to 900: cols", got["capped.html"])
        self.assertNotIn("warning:", got["scaled.html"])

    def test_only_loading_notices_count_as_stuck(self):
        _, got = self.run_pages({
            "busy.html": FILL + "<div id='bz' aria-busy='true'>Results</div>",
            "spinner.html": FILL + "<div class='spinner' style='width:40px;height:40px'></div>",
            "svgtext.html": FILL + "<svg width='400' height='200'><rect width='9' height='9'/>"
            "<text y='50'>Loading map\u2026</text></svg>",
            "wait.html": FILL + "<div>Fetching results, please wait\u2026</div>",
            "titles.html": FILL + "<h2>Loading zones are scarce in Manhattan</h2><h3>Loading "
            "docks</h3><p>Loading zones take up curb space downtown</p>"
            "<p class='loading-note'>No data.</p>"
            "<div class='spinner' style='display:none'></div>",
        })
        self.assert_failed(got["busy.html"], "stuck loading indicator: div bz")
        self.assert_failed(got["spinner.html"], "stuck loading indicator: div spinner")
        self.assert_failed(got["svgtext.html"], 'stuck on "Loading map')
        self.assert_failed(got["wait.html"], 'stuck on "Fetching results')
        self.assert_ok(got["titles.html"])

    def test_query_string_and_hash_reach_the_page(self):
        self.write("query.html", FILL + "<script>if (location.search !== '?board=3' || "
                   "location.hash !== '#top') throw new Error('lost')</script>")
        done = self.run_cli("query.html?board=3#top", "query.html#top", "gone.html?board=3")
        self.assertIn("OK query.html?board=3#top", done.stdout)
        self.assertIn("FAIL query.html#top", done.stdout)
        self.assertIn("page does not exist", done.stdout)

    def test_answered_404_is_not_also_pending(self):
        self.write("unread.html", FILL + "<script>fetch('/api/me').then(r => r.ok)</script>")
        done = self.run_cli("unread.html")
        self.assertIn("HTTP 404", done.stdout)
        self.assertNotIn("still pending", done.stdout)

    def test_allow_cannot_silence_anything_else(self):
        report = Path(self.tmp.name) / "allow.json"
        done, got = self.run_pages({
            "errors.html": FILL + "<script src='/nope.js'></script>"
            "<script>console.error('noisy')</script>",
            "leaves.html": FILL + "<script>location.href = '/gone.html'</script>",
            "detected.html": FILL + "<p>Unable to load</p>",
        }, "--allow", ".", "--json", str(report))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assert_ok(got["errors.html"])
        self.assert_failed(got["leaves.html"], "error: main document HTTP 404")
        self.assert_failed(got["detected.html"], "error: load failure message")
        for name in ("nope/", "nope.html"):
            missing = self.run_cli(name, "--allow", ".")
            self.assertEqual(missing.returncode, 1, missing.stdout)
            self.assertIn("error: page does not exist", missing.stdout)
        self.write("hangs.html", "<script>while (true) {}</script>")
        hung = self.run_cli("hangs.html", "--allow", ".", "--page-timeout", "3")
        self.assertEqual(hung.returncode, 1, hung.stdout)
        self.assertIn("error: page did not finish", hung.stdout)

    def test_checker_crash_fails(self):
        code, out = self.run_main(crashing_worker, "clean/")
        self.assertEqual(code, 1, out)
        self.assertIn("error: RuntimeError: crash-marker", out)

    def test_dead_checker_process_fails(self):
        code, out = self.run_main(dying_worker, "clean/")
        self.assertEqual(code, 1, out)
        self.assertIn("error: checker process died (exit code 3)", out)

    def test_screenshot_failure_fails(self):
        code, out = self.run_main(no_screenshot_worker, "clean/")
        self.assertEqual(code, 1, out)
        self.assertIn("error: screenshot failed: shot-broke", out)

    def test_load_failure_fails(self):
        self.write("never.html", FILL + "<img src='/hang.bin'>")
        code, out = self.run_main(short_load_worker, "never.html")
        self.assertEqual(code, 1, out)
        self.assertIn("error: load failed", out)

    def test_mobile_flag_runs_a_narrow_viewport_and_reports_it(self):
        self.write("narrow.html", FILL + "<script>if (innerWidth === 390 && innerHeight === 844) "
                   "throw new Error('narrow-only')</script>")
        self.assertEqual(self.run_cli("narrow.html").returncode, 0)
        done = self.run_cli("narrow.html", "--mobile")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("error: [mobile] JS error: narrow-only", done.stdout)

    def test_width_sets_the_desktop_viewport(self):
        self.write("width.html", FILL + "<script>if (innerWidth === 1111) "
                   "throw new Error('width-seen')</script>")
        self.assertIn("width-seen", self.run_cli("width.html", "--width", "1111").stdout)
        self.assertEqual(self.run_cli("width.html").returncode, 0)

    def test_wait_ms_sets_the_settle_time(self):
        self.write("late.html", FILL + "<script>setTimeout(function () "
                   "{ throw new Error('late-boom') }, 12000)</script>")
        # Wide margins: a busy machine adds seconds to a run.
        self.assertIn("late-boom", self.run_cli("late.html", "--wait-ms", "14000").stdout)
        self.assertEqual(self.run_cli("late.html", "--wait-ms", "0").returncode, 0)

    def test_default_wait_sees_a_late_error(self):
        self.write("later.html", FILL + "<script>setTimeout(function () "
                   "{ throw new Error('later-boom') }, 2500)</script>")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), "--out", str(self.out),
             "later.html"], stdout=subprocess.PIPE, universal_newlines=True, timeout=120)
        self.assertIn("later-boom", done.stdout)

    def test_request_that_fails_without_a_response_fails(self):
        self.write("aborted.html", FILL + "<script>var a = new AbortController();"
                   "fetch('/hang.bin', {signal: a.signal}).catch(function () {});"
                   "setTimeout(function () { a.abort() }, 50)</script>")
        done = self.run_cli("aborted.html")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"error: request failed: net::ERR_ABORTED \S+/hang\.bin")

    def test_svg_without_data_marks_fails(self):
        def svg(body):
            return FILL + "<svg id='c' width='600' height='300'>%s</svg>" % body
        ticks = "<g class='x axis'><path class='domain' d='M0 200h500'/><text>1</text></g>"
        rules = "".join("<line x1='40' x2='580' y1='%d' y2='%d' stroke='#ccc'/>" % (y, y)
                        for y in (20, 120, 220))
        empty = {
            "nested-axes.html": svg("<g transform='translate(9,9)'>%s</g>" % ticks),
            "empty-path.html": svg(ticks + "<path d=''/><polyline points=''/><polygon points=''/>"),
            "nan-path.html": svg(ticks + "<path d='MNaN,NaNLNaN,NaN'/>"),
            "zero-marks.html": svg(ticks + "<rect width='20' height='0'/><rect width='0' "
                                   "height='9'/><circle r='0'/><line x1='5' x2='5'/>"),
            "gridlines.html": svg(rules + "<text y='9'>0</text>"),
            "grid-group.html": svg("<g class='grid-line'><rect width='9' height='9'/></g>"
                                   "<g class='gridlines'><path d='M0 0L9 9'/></g>"),
            "flat-paths.html": svg("<path d='M0 100H500'/><path d='M0 150H500'/>"),
            "shared-classes.html": svg(
                "<line class='c-grid' x2='99'/><line class='c-refline c-dash-leader' x1='5' x2='40'/>"
                "<line class='c-axis' x2='99'/><text y='9'>0</text>"),
        }
        drawn = [
            svg(rules + "<path d='M40 200L300 40L580 90' fill='none'/>"),
            svg("<path d='M10 10h90v90z'/><path d='M200 10h90v90z'/>"),
            svg("<g class='tile-grid'><rect width='20' height='20'/></g>"),
            svg("<g class='grid-cells'><rect width='20' height='20'/></g>"),
            svg(rules + "<line x1='40' y1='200' x2='580' y2='40'/>"),
        ] + ["<%s><svg width='600' height='300'><text y='9'>x</text></svg></%s>" % (tag, tag)
             for tag in ("header", "nav", "footer", "button", "a")]
        _, got = self.run_pages(dict(empty, **{"drawn.html": FILL + "".join(drawn)}))
        for name in empty:
            self.assert_failed(got[name], "error: chart SVG has ")
        self.assert_ok(got["drawn.html"])

    def test_a_redirect_may_cancel_its_own_requests(self):
        leave = ("<script>fetch('/hang.bin').catch(function () {});setTimeout(function () "
                 "{ location.replace('/%s') }, 100)</script>")
        self.write("arrive.html", FILL + "<script>var a = new AbortController();"
                   "fetch('/hang.bin', {signal: a.signal}).catch(function () {});"
                   "setTimeout(function () { a.abort() }, 50)</script>")
        _, got = self.run_pages({
            "leaves-clean.html": leave % "clean/",
            "leaves-aborting.html": leave % "arrive.html",
            "stays.html": FILL + "<script>history.replaceState(null, '', '/elsewhere');"
            "var a = new AbortController();fetch('/hang.bin', {signal: a.signal})"
            ".catch(function () {});setTimeout(function () { a.abort() }, 50)</script>",
        })
        self.assert_ok(got["leaves-clean.html"])
        self.assertNotIn("ERR_ABORTED", got["leaves-clean.html"])
        self.assert_failed(got["leaves-aborting.html"], "request failed: net::ERR_ABORTED")
        self.assert_failed(got["stays.html"], "request failed: net::ERR_ABORTED")

    def test_broken_numbers_and_missing_values(self):
        broken = ["$NaNM", "-NaN%", "NaN-NaN-NaN", "NaN%", "NaNK", "NaN,NaN", "undefined%",
                  "Total: undefined", "x = undefined", "$undefined", "<span>undefined</span> bills",
                  "Agency: [object Object]", "<table><tr><td>undefined</td></tr></table>"]
        prose = ["The Charter leaves the term undefined, so agencies decide.",
                 "Nanette ate naan near the NaNa stand.",
                 "A script that prints [object Object] has a bug in it."]
        _, got = self.run_pages({
            "broken.html": FILL + "".join("<div>%d) <div>%s</div></div>" % (n, body)
                                          for n, body in enumerate(broken)),
            "words.html": FILL + "".join("<p>%s</p>" % body for body in prose),
        })
        # Two of the cases read the same once rendered, so count distinct lines.
        lines = [x for x in got["broken.html"].splitlines() if "in the text" in x]
        for text in ("$NaNM", "-NaN%", "NaN-NaN-NaN", "NaN%", "NaNK", "NaN,NaN", "undefined%",
                     "Total: undefined", "x = undefined", "$undefined", "undefined",
                     "Agency: [object Object]"):
            self.assertTrue(any(x.endswith('in the text: "%s"' % text) for x in lines),
                            text + "\n" + got["broken.html"])
        self.assertEqual(sum(x.endswith('in the text: "undefined"') for x in lines), 1)
        self.assert_ok(got["words.html"])

    def test_html_headers_alone_fail_a_data_request(self):
        big = "<!doctype html><p>Sign in</p>" + "x" * 5000000
        (self.root / "unread.json").write_text(big)
        (self.root / "partial.html").write_text(big)
        (self.root / "fine.json").write_text('{"n": 1}')
        ask = FILL + "<script>fetch(%s)</script>"
        _, got = self.run_pages({
            "unread-json.html": ask % "'/unread.json'",
            "asks-json.html": ask % "'/partial.html', {headers: {Accept: 'application/json'}}",
            "unread-twin.html": ask % "'/fine.json'",
        })
        for name in ("unread-json.html", "asks-json.html"):
            self.assert_failed(got[name], "JSON request answered with HTML: ")
        self.assert_ok(got["unread-twin.html"])

    def test_json_url_labelled_text_html_fails_from_the_headers(self):
        (self.root / "typed.json").write_text('{"n": 1}')  # the body alone looks fine
        self.write("typed.html", FILL + "<script>fetch('/typed.json')</script>")
        types = dict(verify_page._Handler.extensions_map, **{".json": "text/html"})
        with mock.patch.object(verify_page._Handler, "extensions_map", types):
            code, out = self.run_main(verify_page._worker, "typed.html")
        self.assertEqual(code, 1, out)
        self.assertIn("error: JSON request answered with HTML: ", out)

    def test_load_failure_phrases_and_prose(self):
        long = "Please write to the author about it or open the page again another day. " * 3
        notices = ["<div>Error loading data.</div>", "<p>Failed to fetch</p>",
                   "<p>The data did not load.</p>", "<div>Data could not be fetched.</div>",
                   "<div class='load-error'>Data failed to load. %s</div>" % long,
                   "<div role='alert'><p>Data failed to load. %s</p></div>" % long]
        prose = ["<p>The MTA said buses failed to load passengers in time.</p>",
                 "<div><p>Crews did not load the trucks until the second week of the month "
                 "because of rain.</p></div>",
                 "<div>Crews did not load the trucks. %s</div>" % long]
        pages = {"notice%d.html" % n: FILL + body for n, body in enumerate(notices)}
        pages["story.html"] = FILL + "".join(prose)
        _, got = self.run_pages(pages)
        for name in pages:
            if name.startswith("notice"):
                self.assert_failed(got[name], "load failure message")
        self.assert_ok(got["story.html"])

    def test_names_that_start_with_loading_are_not_stuck(self):
        _, got = self.run_pages({
            "named.html": FILL + "<table><thead><tr><th>Loading bays</th></tr></thead><tbody><tr>"
            "<td>Loading zones</td></tr></tbody></table><ul><li>Loading docks</li></ul>"
            "<div><a href='#'>Loading rules</a></div><label>Loading hours</label>"
            "<select><option>Loading</option></select><h2>Loading</h2>"
            "<p>Read about <em>Loading zones</em></p>",
            "cell.html": FILL + "<table><tr><td>Loading\u2026</td></tr></table>",
        })
        self.assert_ok(got["named.html"])
        self.assert_failed(got["cell.html"], 'stuck on "Loading')

    def test_collapsed_containers_may_have_no_height(self):
        def flat(wrap, inner=""):
            return FILL + wrap % ("<div %s style='height:0;overflow:hidden'><p>x</p></div>" % inner)
        folded = [
            flat("%s", "class='chart-notes'"),
            flat("%s", "class='chart-caption'"),
            flat("<div aria-hidden='true'>%s</div>", "class='c-body'"),
            flat("<details><summary>More</summary>%s</details>", "class='c-body'"),
        ]
        _, got = self.run_pages({"folded.html": "".join(folded),
                                 "body.html": flat("%s", "class='c-body'")})
        self.assert_ok(got["folded.html"])
        self.assert_failed(got["body.html"], "chart container with zero height: c-body")

    def test_small_overflow_fails_and_clipped_overflow_passes(self):
        slab = "<div style='width:1380px;height:20px'>x</div>"
        _, got = self.run_pages({
            "little.html": FILL + slab,
            "clip-body.html": FILL + "<style>body{overflow-x:hidden}</style>" + slab,
            "clip-root.html": FILL + "<style>html{overflow-x:clip}</style>" + slab,
        })
        self.assert_failed(got["little.html"], "sideways overflow: ")
        self.assert_ok(got["clip-body.html"])
        self.assert_ok(got["clip-root.html"])

    def test_allow_cannot_silence_detectors(self):
        (self.root / "login.json").write_text("<!doctype html><title>Sign in</title>")
        _, got = self.run_pages({
            "a-wide.html": FILL + "<div style='width:1600px;height:20px'>x</div>",
            "a-blank.html": FILL + "<svg id='e' width='300' height='200'></svg>",
            "a-json.html": FILL + "<script>fetch('/login.json')</script>",
        }, "--allow", ".")
        self.assert_failed(got["a-wide.html"], "error: sideways overflow")
        self.assert_failed(got["a-blank.html"], "error: blank chart SVG")
        self.assert_failed(got["a-json.html"], "error: JSON request answered with HTML")

    def test_detectors_run_on_the_mobile_load(self):
        self.write("phone.html", FILL + "<div id='d'></div><script>if (innerWidth === 390) "
                   "document.getElementById('d').textContent = 'Data failed to load.'</script>")
        done = self.run_cli("phone.html", "--mobile")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("error: [mobile] load failure message", done.stdout)

    def test_missing_mobile_result_fails(self):
        code, out = self.run_main(one_load_worker, "clean/", "--mobile")
        self.assertEqual(code, 1, out)
        self.assertIn("error: checker returned no result", out)

    def assert_lines(self, block, kind, texts):
        """Exactly these findings of one kind, matched by how each line ends."""
        lines = [x.strip() for x in block.splitlines() if x.startswith("    %s: " % kind)]
        for text in texts:
            self.assertTrue(any(x.endswith(text) for x in lines), text + "\n" + block)
        self.assertEqual(len(lines), len(texts), block)

    def test_html_chart_containers_with_no_data_fail(self):
        def box(ident, inner="", cls="c-plot"):
            return "<div id='%s' class='%s'>%s</div>" % (ident, cls, inner)
        bars = "<div class='c-bars'></div>"
        _, got = self.run_pages({
            "nobars.html": FILL + box("p1", bars) + box("p2", "<div style='height:20px'></div>", "chart-wrap")
            + box("p3", "<span>2025</span><div style='height:40px'></div>")
            + box("p4", "<div class='c-legend'><div class='item' style='height:9px'></div></div>")
            + "<div class='chart-legend'></div><div class='chart-tooltip'></div>"
            "<div id='chart-legend' style='height:0;overflow:hidden'><p>x</p></div>",
            "bars.html": FILL + box("q1", "<div class='c-bars'><div class='c-bar-row'>7</div></div>")
            + box("q2", "<div style='width:9px;height:9px;background:#000'></div>")
            + box("q3", "<table><tr><td>1</td></tr></table>")
            + box("q4", "<p>No races matched this filter.</p>")
            + "<div class='chart-legend'></div><div class='chart-tooltip' style='width:200px'></div>",
        })
        self.assert_lines(got["nobars.html"], "error", [
            "blank chart container: " + x for x in ("p1", "c-bars", "p2", "p3", "p4")])
        self.assert_ok(got["bars.html"])

    def test_svg_furniture_is_not_data(self):
        def svg(ident, body):
            return "<svg id='%s' width='600' height='300'>%s</svg>" % (ident, body)
        grid = "".join("<line class='c-grid' x1='40' x2='580' y1='%d' y2='%d'/>" % (y, y)
                       for y in (20, 120, 220))
        upright = "".join("<line x1='%d' x2='%d' y1='10' y2='280'/>" % (x, x) for x in (50, 300, 550))
        rect = "<rect x='50' y='50' width='%d' height='%d'/>"
        named = "".join("<g class='%s'>%s</g>" % (c, rect % (40, 40) + rect % (30, 30)) for c in (
            "legend", "bracket", "shade-band", "chart-bg", "background", "overlay", "hover-layer",
            "guide", "ref", "color-key", "annotation"))
        key = (rect % (500, 46) + "<rect x='60' y='60' width='15' height='15'/>"
               "<text x='85' y='72'>Target</text>")
        _, got = self.run_pages({
            "furniture.html": FILL + svg("named", grid + named) + svg("backdrop", grid
                                                                     + rect.replace("50' y='50", "0' y='0")
                                                                     % (600, 300))
            + svg("unclassed-key", grid + key) + svg("upright", upright + "<text y='9'>0</text>")
            + svg("lone", grid + rect % (80, 200)),
            "data.html": FILL + svg("two", grid + rect % (40, 40) + rect % (30, 30))
            + svg("alone", rect % (80, 200)) + svg("tile", "<g class='tile-grid'>" + rect % (40, 40)
                                                    + rect % (30, 30) + "</g>"),
            "smallsvg.html": FILL + "<svg id='small' width='300' height='150'>"
            "<g class='axis'><path d='M0 0h9'/></g></svg>",
            "svgnan.html": FILL + "<svg width='400' height='200'><rect width='90' height='90'/>"
            "<text y='150'>NaN</text></svg>",
        })
        self.assert_lines(got["furniture.html"], "error", [
            "chart SVG has no data marks: " + x
            for x in ("named", "backdrop", "unclassed-key", "upright")])
        self.assert_lines(got["furniture.html"], "warning",
                          ["chart SVG may have no data (one shape besides the axes): lone"])
        self.assert_ok(got["data.html"])
        self.assertNotIn("warning:", got["data.html"])
        self.assert_failed(got["smallsvg.html"], "chart SVG has axes but no data: small")
        self.assert_failed(got["svgnan.html"], '"NaN" in the text')

    def test_nan_with_units_and_undefined_in_short_labels(self):
        broken = ["NaNx", "$NaNk", "$NaNbn", "NaNm", "District undefined", "Brooklyn, undefined",
                  "Turnout was undefined%", "Sponsor [object Object], Manhattan"]
        fine = ["Nanette, naan and NANA are words", "The word undefined appears here",
                "The City left undefined terms to agencies."]
        _, got = self.run_pages({
            "units.html": FILL + "".join("<div>%s</div>" % x for x in broken),
            "units-twin.html": FILL + "".join("<div>%s</div>" % x for x in fine),
        })
        self.assert_lines(got["units.html"], "error", ['in the text: "%s"' % x for x in broken])
        self.assert_ok(got["units-twin.html"])

    def test_empty_main_fails(self):
        frame = ("<header>NYCuriosity Data home, projects, tools and games</header>%s"
                 "<footer>NYCuriosity, all rights reserved by the author</footer>")
        _, got = self.run_pages({
            "main.html": frame % "<main><div>Soon</div></main>",
            "nomain.html": frame % "<div></div>",
            "main-twin.html": frame % "<main><form><input></form></main>",
            "nomain-twin.html": frame % "<div>A paragraph long enough to count as content.</div>",
        })
        for name in ("main.html", "nomain.html"):
            self.assert_failed(got[name], "error: empty main: ")
        for name in ("main-twin.html", "nomain-twin.html", ):
            self.assert_ok(got[name])

    def test_notices_in_paragraphs_and_prose_in_headings_and_cells(self):
        notices = [
            "<p>Sorry, the resolution data for this board could not be loaded.</p>",
            "<p>Please refresh, since the map for this district failed to load.</p>",
            "<table><tr><td colspan='6'><p>Could not load the 2025 session.</p></td></tr></table>",
            "<ul><li>Updates could not load. Browse everything from the homepage.</li></ul>",
            "<h3 class='error'>Why the City could not load its budget data on election night</h3>",
        ]
        prose = ("<ul><li>Two trucks that failed to load on time were ticketed in May</li></ul>"
                 "<h3>Why the City could not load its budget data on election night</h3>"
                 "<table><tr><td>Penalty for carriers unable to load at a designated zone</td></tr>"
                 "</table><p>The MTA said that on many mornings the buses failed to load riders.</p>")
        pages = {"said%d.html" % n: FILL + body for n, body in enumerate(notices)}
        pages["said-twin.html"] = FILL + prose
        _, got = self.run_pages(pages)
        for name in pages:
            if name != "said-twin.html":
                self.assert_failed(got[name], "load failure message")
        self.assert_ok(got["said-twin.html"])

    def test_server_errors_loading_class_and_same_origin_cors_fail(self):
        real = verify_page._Handler.send_head

        def refusing(handler):
            for code in (403, 500):
                if handler.path == "/answer%d" % code:
                    handler.send_error(code)
                    return None
            return real(handler)

        for code in (403, 500):
            self.write("status%d.html" % code, FILL + "<script>fetch('/answer%d')</script>" % code)
        self.write("classed.html", FILL + "<div class='loading' style='width:40px;height:40px'></div>")
        # A sandboxed frame has no origin, so the site's own file is refused to it.
        self.write("cors-own.html", FILL + "<iframe sandbox='allow-scripts' srcdoc=\"<script>"
                   "fetch('/assets/a.css')</script>\"></iframe>")
        out = io.StringIO()  # not run_main, which allows everything it may
        with mock.patch.object(verify_page._Handler, "send_head", refusing), \
                contextlib.redirect_stdout(out):
            code = verify_page.main(["--root", str(self.root), "--out", str(self.out),
                                     "--wait-ms", "200", "status403.html", "status500.html",
                                     "classed.html", "cors-own.html"])
        out = out.getvalue()
        self.assertEqual(code, 1, out)
        for text in ("error: HTTP 403: ", "error: HTTP 500: ",
                     "error: stuck loading indicator: div loading", "error: console.error: Access to"):
            self.assertIn(text, out)

    def test_default_page_timeout(self):
        self.assertEqual(verify_page.parse_args(["--root", ".", "x"]).page_timeout, 60)


if __name__ == "__main__":
    unittest.main()
