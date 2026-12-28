"""关掉工具后的收尾：什么时候收、别的窗口开着时不收、上次没正常关的补收。"""

import os
import stat
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

from nxsdk import tidy  # noqa: E402

# 另一个进程开着一个窗口：开好了说一声，收到一行字就正常关掉；被结束的话就是没正常关
CHILD = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    from nxsdk import tidy
    window = tidy.Window(sys.argv[2], lambda: print("tidy", flush=True))
    window.web.mkdir(parents=True)
    (window.web / "cache").write_text("x")
    print("open", flush=True)
    sys.stdin.readline()
    window.close()
    print("closed", flush=True)
""")


@unittest.skipUnless(os.name == "nt", "靠 Windows 的文件锁")
class Windows(unittest.TestCase):
    def setUp(self):
        tidy.remove(tidy.RUN)
        tidy.remove(tidy.WEB)
        self.calls = []

    def window(self, tool="demo", **how) -> tidy.Window:
        return tidy.Window(tool, how.get("clean", lambda: self.calls.append(tool)))

    def other(self, tool="demo"):
        child = subprocess.Popen([sys.executable, "-c", CHILD, str(support.ROOT), tool], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (child.kill(), child.wait(), child.stdin.close(), child.stdout.close()))
        while (line := child.stdout.readline().strip()) != "open":
            self.assertEqual(line, "tidy")
        return child

    @staticmethod
    def locks() -> list[str]:
        return sorted(path.name.partition("-")[0] for path in tidy.RUN.glob("*.lock"))

    def test_normal_close(self):
        window = self.window()
        support.write(window.web, "a/b", "x")
        self.assertEqual(self.calls, [], "正常打开时没有要补收的")
        window.close()
        self.assertEqual(self.calls, ["demo"])
        self.assertEqual(self.locks(), [])
        self.assertFalse(window.web.exists())

    def test_last_window_cleans(self):
        other, mine = self.other(), self.window()
        mine.close()
        self.assertEqual(self.calls, [], "别的窗口还开着")
        out, _ = other.communicate("\n", timeout=20)
        self.assertIn("tidy", out)
        self.assertEqual(self.locks(), [])

    def test_killed_window_is_cleaned_next_time(self):
        other = self.other()
        other.kill()
        other.wait()
        self.assertEqual(len(list(tidy.WEB.iterdir())), 1)
        window = self.window()
        self.assertEqual(self.calls, ["demo"], "打开前补收")
        self.assertEqual([p for p in tidy.WEB.iterdir()] if tidy.WEB.exists() else [], [], "它的 WebView2 临时文件夹也删")
        window.close()
        self.assertEqual(self.calls, ["demo", "demo"])
        self.assertEqual(self.locks(), [])

    def test_killed_window_of_another_tool_is_left_for_that_tool(self):
        other = self.other("beautify")
        other.kill()
        other.wait()
        self.window().close()
        self.assertEqual((self.calls, self.locks()), (["demo"], ["beautify"]))
        self.window("beautify").close()
        self.assertEqual(self.calls, ["demo", "beautify", "beautify"])

    def test_tools_sharing_firmware_wait_for_each_other(self):
        other, flash = self.other("system"), self.window("flash")
        flash.close()
        self.assertEqual((self.calls, self.locks()), ([], ["flash", "system"]), "版本工具可能正在用线刷下载的固件")
        self.assertIn("tidy", other.communicate("\n", timeout=20)[0])
        self.window("flash").close()
        self.assertEqual((self.calls, self.locks()), (["flash", "flash"], []))

    def test_busy_or_failed_is_done_next_time(self):
        self.window().close(busy=True)
        self.assertEqual((self.calls, self.locks()), ([], ["demo"]))

        def broken():
            raise OSError("删不掉")
        self.window(clean=broken).close()
        self.assertEqual(self.locks(), ["demo"])
        self.window().close()
        self.assertEqual((self.calls, self.locks()), (["demo", "demo"], []))

    def test_cleaning_blocks_only_the_same_group(self):
        with tidy._guard("demo", 0) as free:
            self.assertTrue(free)
            self.assertTrue(tidy.cleaning("demo"))
            self.assertFalse(tidy.cleaning("swap"))
        self.assertFalse(tidy.cleaning("demo"))

    def test_guard_busy_does_not_clean(self):
        with tidy._guard("demo", 0), mock.patch.object(tidy, "GUARD_WAIT", 0):
            self.window().close()
        self.assertEqual((self.calls, self.locks()), ([], ["demo"]))


class Removing(unittest.TestCase):
    def test_read_only_files_go_too(self):
        folder = support.temp_dir(self, "tidy_") / "card"
        os.chmod(support.write(folder, "a/b.bin"), stat.S_IREAD)
        self.assertTrue(tidy.remove(folder))
        self.assertTrue(tidy.remove(folder), "本来就没有也算删干净了")

    @unittest.skipUnless(os.name == "nt", "Windows 上打开的文件删不掉")
    def test_open_file_is_reported(self):
        path = support.write(support.temp_dir(self, "tidy_"), "a/b.bin")
        with open(path, "rb"):
            self.assertFalse(tidy.remove(path.parent))
        self.assertTrue(tidy.remove(path.parent))


class Kept(unittest.TestCase):
    def test_each_tool_has_its_own(self):
        self.addCleanup(tidy.set_kept, "flash", "firmware", False)
        tidy.set_kept("flash", "firmware", True)
        self.assertEqual((tidy.kept("flash", "firmware"), tidy.kept("system", "firmware"), tidy.kept("flash", "files")), (True, False, False))
        tidy.set_kept("flash", "firmware", False)
        self.assertFalse(tidy.kept("flash", "firmware"))


if __name__ == "__main__":
    unittest.main()
