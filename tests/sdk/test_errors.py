"""系统和网络的报错换成用户看得懂的话；工具自己写的报错原样保留；原始报错写进日志。"""

import http.client
import io
import logging
import socket
import sys
import unittest
import urllib.error
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxsdk import api  # noqa: E402


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x/a.zip", code, "msg", {}, io.BytesIO())


def win_error(winerror: int, filename: str | None = None) -> OSError:
    exc = OSError(22, "系统原文", filename)
    exc.winerror = winerror
    return exc


class ExplainTest(unittest.TestCase):
    def test_connection_refused(self):
        exc = urllib.error.URLError(ConnectionRefusedError(10061, "由于目标计算机积极拒绝，无法连接。"))
        text = api.explain(exc)
        self.assertTrue(text.startswith("连不上服务器。"))
        self.assertNotIn("10061", text)

    def test_host_not_found(self):
        exc = urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        self.assertTrue(api.explain(exc).startswith("找不到服务器。"))

    def test_timeout(self):
        self.assertTrue(api.explain(urllib.error.URLError(socket.timeout("timed out"))).startswith("连接服务器超时"))
        self.assertTrue(api.explain(TimeoutError()).startswith("连接服务器超时"))

    def test_http_codes(self):
        self.assertIn("404", api.explain(http_error(404)))
        self.assertIn("不让下载", api.explain(http_error(403)))
        self.assertIn("服务器出了问题（502）", api.explain(http_error(502)))
        self.assertIn("（418）", api.explain(http_error(418)))

    def test_download_cut_off(self):
        self.assertIn("下载到一半", api.explain(http.client.IncompleteRead(b"", 100)))
        # 服务器一个字节没回就断了：不是"下载到一半"
        self.assertIn("网络连接断开了", api.explain(http.client.RemoteDisconnected("closed")))

    def test_reset(self):
        self.assertIn("断开", api.explain(ConnectionResetError(10054, "远程主机强迫关闭了一个现有的连接。")))

    def test_bad_url(self):
        self.assertIn("http://", api.explain(ValueError("unknown url type: 'ftp2'")))

    def test_bad_zip(self):
        self.assertIn("压缩包已损坏", api.explain(zipfile.BadZipFile("File is not a zip file")))

    def test_own_messages_kept(self):
        self.assertEqual(api.explain(OSError("只能删除固件文件夹里的文件")), "只能删除固件文件夹里的文件")
        self.assertEqual(api.explain(RuntimeError("下载不完整")), "下载不完整")

    def test_permission_mentions_file_and_write_protect(self):
        text = api.explain(PermissionError(13, "拒绝访问。", "E:\\atmosphere\\a.bin"))
        self.assertIn("E:\\atmosphere\\a.bin", text)
        self.assertIn("写保护", text)

    def test_windows_card_gone_full_in_use(self):
        self.assertIn("卡可能被拔出", api.explain(win_error(21)))
        self.assertIn("空间不够", api.explain(win_error(112, "E:\\x")))
        self.assertIn("被别的程序占用", api.explain(win_error(32, "E:\\x")))

    def test_file_not_found(self):
        self.assertEqual(api.explain(FileNotFoundError(2, "No such file", "C:\\a.zip")), "找不到文件：C:\\a.zip")
        self.assertIn("杀毒软件", api.explain(FileNotFoundError(2, "系统找不到指定的文件。")))     # 启动程序失败时没有文件名

    def test_other_os_error_keeps_reason(self):
        self.assertIn("卡可能被拔出", api.explain(OSError(5, "I/O 原因")))  # EIO 多半是卡出了问题
        self.assertIn("（某个原因）", api.explain(OSError(1234, "某个原因", "f")))


class ReportTest(unittest.TestCase):
    def test_logs_original(self):
        exc = urllib.error.URLError(ConnectionRefusedError(10061, "积极拒绝"))
        with self.assertLogs("nxtoolbox", level="ERROR") as logs:
            text = api.report(exc, "检查更新")
        self.assertTrue(text.startswith("连不上服务器"))
        self.assertIn("检查更新", logs.output[0])
        self.assertIn("积极拒绝", logs.output[0])

    def test_setup_log_writes_file_once(self):
        root = logging.getLogger()
        before = list(root.handlers)
        try:
            api.setup_log()
            api.setup_log()
            ours = [h for h in root.handlers if getattr(h, "_nxtoolbox", False)]
            self.assertEqual(len(ours), 1)
            try:
                raise ConnectionRefusedError(10061, "积极拒绝")
            except ConnectionRefusedError as exc:
                api.report(exc, "测试")
            ours[0].flush()
            self.assertIn("积极拒绝", api.LOG_FILE.read_text(encoding="utf-8"))
        finally:
            for h in root.handlers[:]:
                if h not in before:
                    root.removeHandler(h)
                    h.close()


if __name__ == "__main__":
    unittest.main()
