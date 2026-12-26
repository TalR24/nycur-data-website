#!/usr/bin/env python3
"""Tests for verify_page.py. Needs Playwright and Chromium, no network."""

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

sys.dont_write_bytecode = True
SHARED = Path(__file__).resolve().parent
sys.path.insert(0, str(SHARED))
import verify_page  # noqa: E402

SCRIPT = SHARED / "verify_page.py"
PAGES = {
    "clean/index.html": '<link rel="stylesheet" href="/assets/a.css"><p>Fine</p>'
                        '<svg width="200" height="100"><rect width="10" height="10"/></svg>',
    "assets/a.css": "p { color: black; }",
    "thrown.html": "<script>throw new Error('boom-marker')</script>",
    "missing.html": '<script src="/assets/nope.js"></script>',
    "third.html": '<p>Fine</p><script src="http://127.0.0.1:9/x.js"></script>',
    "loading.html": "<div>Loading data...</div>",
    "blank.html": '<svg id="empty-chart" width="300" height="200"></svg>',
}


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

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_cli(self, *args, **kwargs):
        cmd = [sys.executable, str(SCRIPT), "--root", str(self.root),
               "--out", str(self.out), "--wait-ms", "200"] + list(args)
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=120, **kwargs)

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
                '<link rel="icon" href="data:,"><script>fetch("%s/assets/a.css")'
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
        target.write_text('<link rel="icon" href="data:,">' + body, encoding="utf-8")

    def test_stuck_script_is_stopped_and_the_run_continues(self):
        self.write("looplater.html", "<script>addEventListener('load', function () {"
                   "setTimeout(function () { while (true) {} }, 50) })</script>")
        self.write("looping.html", "<script>while (true) {}</script>")
        done = self.run_cli("looplater.html", "looping.html", "clean/",
                            "--page-timeout", "3", "--wait-ms", "500")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        for name in ("looplater.html", "looping.html"):
            self.assertIn("FAIL %s\n    error: page did not finish within 3 s "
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
        self.write("pending.html", "<p>x</p><script>addEventListener('load', function () {"
                   "fetch('/stall.bin') })</script>")
        done = self.run_cli("pending.html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"warning: request still pending: \S+/stall\.bin")

    def test_split_loading_text_fails_once_per_element(self):
        self.write("split.html", "<div>Loading <b>data</b></div>"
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


if __name__ == "__main__":
    unittest.main()
