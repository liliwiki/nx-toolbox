"""下载站线路：按地区选线路、连不上换另一条、下载断了接着下（换线路接着下）、文件换了从头下。

两条线路用本机的两个临时网站扮演，内容一样；可以让某条线路"断网"、下到一半掐断、不接受 HEAD。
"""

import io
import re
import ssl
import sys
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxsdk import net  # noqa: E402

DATA = bytes(range(256)) * 4096          # 1 MB


class _Site(BaseHTTPRequestHandler):
    """支持 Range / If-Range 的小网站。server.files: 路径 → 内容；server.cut: 前几次请求各只给多少字节就掐断。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.server.log.append(("HEAD", self.path, {}))
        self.send_response(403)                     # 和海外入口一样不接受 HEAD
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        server = self.server
        server.log.append(("GET", self.path, dict(self.headers)))
        if self.path == "/api/line/region":
            body = ('{"country":"%s"}' % server.loc).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if server.down:
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = server.files.get(self.path)
        if data is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        etag = f'"{hash(data) & 0xffffffff:x}"'
        start, end = 0, len(data) - 1
        rng, if_range = self.headers.get("Range"), self.headers.get("If-Range")
        partial = bool(rng) and (not if_range or if_range == etag)
        if partial:
            first, _, last = rng.split("=", 1)[1].partition("-")
            start, end = int(first) + server.shift, int(last) if last else len(data) - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        else:
            self.send_response(200)
        body = data[start:end + 1]
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if server.cut:
            limit = server.cut.pop(0)
            self.wfile.write(body[:limit])
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(body)


def _start(test) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    server.files, server.cut, server.log, server.loc, server.down = {}, [], [], "US", False
    server.shift = 0                       # 续传时故意从错的位置开始给
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server


def gets(server, path="/f.zip") -> list[dict]:
    return [headers for method, p, headers in server.log if method == "GET" and p == path]


class TlsTest(unittest.TestCase):
    def test_works_without_system_roots(self):
        """网吧电脑的系统里没有下载站用的根证书，工具箱自己带的要顶上。"""
        bare = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.assertEqual(bare.get_ca_certs(), [])
        net.tls.cache_clear()
        self.addCleanup(net.tls.cache_clear)
        with mock.patch.object(ssl, "create_default_context", return_value=bare):
            context = net.tls()
        names = {value for cert in context.get_ca_certs() for part in cert["subject"] for key, value in part if key == "commonName"}
        self.assertIn("ISRG Root X1", names)                     # 两条线路的证书都由它签出来
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))

    def test_every_connection_uses_it(self):
        for path in sorted((support.ROOT / "nxsdk").glob("*.py")):
            for call in re.findall(r"(?:urlopen|HTTPSConnection)\([^\n]*", path.read_text(encoding="utf-8")):
                with self.subTest(file=path.name, call=call):
                    self.assertIn("tls()", call)


class LineTest(unittest.TestCase):
    def setUp(self):
        self.cn, self.glob = _start(self), _start(self)
        origins = {"cn": f"http://127.0.0.1:{self.cn.server_address[1]}",
                   "global": f"http://127.0.0.1:{self.glob.server_address[1]}"}
        for patch in (mock.patch.object(net, "ORIGINS", origins), mock.patch.object(net, "_line", None),
                      mock.patch.object(net, "RETRY_WAIT", (0, 0, 0, 0)),
                      mock.patch.object(net, "NEAR_MS", 0)):    # 本机的"国内服务器"延迟几乎是 0，默认不按延迟判断
            patch.start()
            self.addCleanup(patch.stop)
        self.url = origins["cn"] + "/f.zip"              # 程序里写的都是国内线路的网址
        for site in (self.cn, self.glob):
            site.files["/f.zip"] = DATA

    def download(self, **kw) -> bytes:
        out = io.BytesIO()
        net.download(self.url, out, **kw)
        return out.getvalue()

    # ---- 选线路 ----

    def test_overseas_uses_global_line(self):
        self.glob.loc = "US"
        self.assertEqual(net.line(), "global")
        self.assertEqual(self.download(), DATA)
        self.assertEqual(len(gets(self.glob)), 1)
        self.assertEqual(gets(self.cn), [])

    def test_mainland_uses_cn_line(self):
        self.glob.loc = "CN"
        self.assertEqual(self.download(), DATA)
        self.assertEqual(len(gets(self.cn)), 1)
        self.assertEqual(gets(self.glob), [])

    def test_cannot_ask_region_uses_cn_line(self):
        with mock.patch.object(net, "REGION_PATH", "/nowhere"):
            self.assertEqual(net.line(), "cn")

    def test_proxy_user_near_cn_server_uses_cn_line(self):
        """开着分流代理的国内用户：Cloudflare 看到的是代理出口（US），但到国内服务器很近。"""
        self.glob.loc = "US"
        with mock.patch.object(net, "NEAR_MS", 10_000):
            self.assertEqual(net.line(), "cn")

    def test_far_from_cn_server_uses_global_line(self):
        self.glob.loc = "JP"
        with mock.patch.object(net, "_direct_rtt", return_value=float("inf")), mock.patch.object(net, "NEAR_MS", 120):
            self.assertEqual(net.line(), "global")

    def test_other_urls_are_left_alone(self):
        self.assertEqual(net.candidates("https://example.com/a.zip"), [(None, "https://example.com/a.zip")])
        self.assertEqual(self.glob.log, [], "自己填的网址不用去问地区")

    # ---- 连不上换另一条 ----

    def test_line_down_switches_and_sticks(self):
        self.glob.down = True                              # 在海外，但海外线路出问题
        self.assertEqual(self.download(), DATA)
        self.assertEqual(net.line(), "cn", "换成功的线路后面先用")
        self.glob.down = False
        self.download()
        self.assertEqual(len(gets(self.glob)), 1, "已经换到国内线路，第二次不再先试海外")

    def test_not_found_does_not_switch(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            net.probe(self.url.replace("f.zip", "missing.zip"))
        self.assertEqual(ctx.exception.code, 404)
        self.assertEqual(gets(self.cn, "/missing.zip"), [], "404 换线路也没用")

    def test_both_down_reports_first_line_error(self):
        self.cn.down = self.glob.down = True
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            net.open_url(self.url)
        self.assertEqual(ctx.exception.code, 502)

    # ---- 文件信息不用 HEAD ----

    def test_probe_without_head(self):
        info = net.probe(self.url)
        self.assertEqual(info["size"], len(DATA))
        self.assertTrue(info["ranges"])
        self.assertTrue(info["etag"])
        self.assertNotIn("HEAD", [m for m, _, _ in self.glob.log])
        self.assertEqual(net.read_range(self.url, 256, 511), DATA[256:512])

    # ---- 接着下 ----

    def test_cut_resumes_on_other_line(self):
        self.glob.cut = [300_000]
        progress = []
        self.assertEqual(self.download(progress=lambda d, t: progress.append((d, t))), DATA)
        resumed = gets(self.cn)
        self.assertEqual(len(resumed), 1, "断了换国内线路接着下")
        self.assertEqual(resumed[0]["Range"], "bytes=300000-")
        self.assertTrue(resumed[0]["If-Range"])
        self.assertEqual(progress[-1], (len(DATA), len(DATA)))

    def test_cut_resumes_on_same_line_when_other_is_down(self):
        self.cn.down = True
        self.glob.cut = [100_000, 200_000]
        self.assertEqual(self.download(), DATA)
        ranges = [h.get("Range") for h in gets(self.glob)]
        self.assertEqual(ranges, [None, "bytes=100000-", "bytes=300000-"])

    def test_changed_file_restarts(self):
        self.glob.cut = [300_000]
        self.cn.files["/f.zip"] = DATA[::-1]               # 断了以后服务器上换成了另一个文件
        self.assertEqual(self.download(), DATA[::-1], "If-Range 对不上，从头下，不拼文件")

    def test_wrong_resume_start_restarts(self):
        self.glob.cut = [300_000]
        self.cn.shift = 1000                               # 国内线路续传时给错了起点
        self.assertEqual(self.download(), DATA, "起点对不上不能拼，要从头下")
        self.assertIsNone(gets(self.glob)[-1].get("Range"))

    def test_weak_etag_not_used_for_if_range(self):
        self.assertEqual(net._validator({"etag": 'W/"abc"', "modified": "Mon"}), "Mon")
        self.assertEqual(net._validator({"etag": '"abc"', "modified": "Mon"}), '"abc"')

    def test_gives_up_after_retries(self):
        self.cn.down = True
        self.glob.cut = [0] * (net.RETRIES + 2)
        with self.assertRaises(OSError):
            self.download()
        self.assertEqual(len(gets(self.glob)), net.RETRIES + 1)

    def test_progress_resets_retry_count(self):
        self.cn.down = True
        self.glob.cut = [50_000] * (net.RETRIES + 3)       # 每次都有进展，就一直接着下
        self.assertEqual(self.download(), DATA)

    def test_cancel_while_waiting(self):
        class Stop(Exception):
            pass
        calls = []

        def check():
            calls.append(1)
            if len(calls) > 3:
                raise Stop

        self.cn.down = True
        self.glob.cut = [0] * 10
        with mock.patch.object(net, "RETRY_WAIT", (5, 5, 5, 5)), self.assertRaises(Stop):
            self.download(check=check)


class MeterTest(unittest.TestCase):
    def test_speed_and_remaining(self):
        now = [0.0]
        meter = net.Meter(clock=lambda: now[0])
        self.assertEqual(meter.text(0, 100 * 1048576), "0.0 / 100.0 MB")
        now[0] = 1.0
        self.assertEqual(meter.text(10 * 1048576, 100 * 1048576), "10.0 / 100.0 MB · 10.0 MB/s · 剩余 9 秒")
        now[0] = 1.1                                       # 不到 0.25 秒不重新算
        self.assertIn("10.0 MB/s", meter.text(12 * 1048576, 100 * 1048576))
        now[0] = 2.0                                       # 这一秒 20 MB/s：0.6×20 + 0.4×10 = 16
        self.assertIn("16.0 MB/s", meter.text(30 * 1048576, 100 * 1048576))
        now[0] = 3.0
        self.assertEqual(meter.text(100 * 1048576, 100 * 1048576), "100.0 / 100.0 MB")

    def test_long_remaining(self):
        now = [0.0]
        meter = net.Meter(clock=lambda: now[0])
        now[0] = 1.0
        self.assertIn("剩余 1 小时 23 分", meter.text(102400, 102400 + 100 * 1024 * 5000))
        self.assertIn("100 KB/s", meter.text(102400, 102400 + 100 * 1024 * 5000))


if __name__ == "__main__":
    unittest.main()
