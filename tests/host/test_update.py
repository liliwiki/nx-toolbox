"""更新说明拆成要点；检查更新时新旧两种清单都能用；交给安装程序的参数。"""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402
from nxhost import update  # noqa: E402

OLD_NOTES = """2.0 预览版 1：

- 全新界面
- 换包规则简化：黑名单清除，白名单保留

预览版可能有问题。"""


class ParseNotesTest(unittest.TestCase):
    def test_release_notes_file(self):
        text = (support.ROOT / "release-notes.txt").read_text(encoding="utf-8")
        parsed = update.parse_notes(text)
        self.assertTrue(parsed["headline"])
        self.assertNotIn("预览版 2", parsed["headline"])          # 版本号窗口标题里已经有了
        self.assertGreaterEqual(len(parsed["highlights"]), 3)
        self.assertTrue(all(h["title"] and h["text"] for h in parsed["highlights"]))
        self.assertTrue(parsed["link"].startswith("https://"))
        self.assertNotIn("完整说明", parsed["footer"])

    def test_old_format(self):
        parsed = update.parse_notes(OLD_NOTES)
        self.assertEqual(parsed["headline"], "2.0 预览版 1")        # 冒号后面没有字，用前面的
        self.assertEqual(parsed["highlights"][0], {"title": "", "text": "全新界面"})
        self.assertEqual(parsed["highlights"][1]["title"], "换包规则简化")
        self.assertEqual(parsed["footer"], "预览版可能有问题。")
        self.assertEqual(parsed["link"], "")

    def test_only_https_link(self):
        self.assertEqual(update.parse_notes("新版\n完整说明：http://example.com/x")["link"], "")
        self.assertEqual(update.parse_notes("新版\n完整说明：javascript:alert(1)")["link"], "")


class CheckTest(unittest.TestCase):
    def check_with(self, section: dict) -> dict:
        folder = support.temp_dir(self, "nx_update_")
        path = folder / "version.json"
        path.write_text(json.dumps({"v2": {"version": "2.0.0-preview.9", "url": "https://x/nx.exe",
                                           "sha256": "AB", "size": 5, **section}}, ensure_ascii=False), encoding="utf-8")
        os.environ[update.MANIFEST_ENV] = path.as_uri()
        self.addCleanup(os.environ.pop, update.MANIFEST_ENV, None)
        return update.check("2.0.0-preview.2")

    def test_old_manifest_is_parsed_from_notes(self):
        info = self.check_with({"notes": OLD_NOTES})
        self.assertTrue(info["newer"])
        self.assertEqual(len(info["highlights"]), 2)
        self.assertEqual(info["notes"], OLD_NOTES)
        self.assertEqual(info["sha256"], "ab")

    def test_manifest_highlights_win(self):
        info = self.check_with({"notes": OLD_NOTES, "headline": "一句话", "highlights": [{"title": "甲", "text": "乙"}],
                                "footer": "提示", "link": "https://example.com/r"})
        self.assertEqual(info["headline"], "一句话")
        self.assertEqual(info["highlights"], [{"title": "甲", "text": "乙"}])
        self.assertEqual(info["link"], "https://example.com/r")

    def test_bad_link_dropped(self):
        self.assertEqual(self.check_with({"notes": "x", "link": "file:///C:/evil.exe"})["link"], "")


class InstallerArgsTest(unittest.TestCase):
    def test_installed_copy_updates_silently(self):
        args = update.installer_args(Path(r"E:\NX Toolbox"), silent=True)
        self.assertEqual(args[:2], ["/VERYSILENT", "/NXUPDATE"])
        self.assertIn(r"/DIR=E:\NX Toolbox", args)        # 带空格的路径交给 Popen 整个加引号

    def test_portable_copy_opens_the_wizard(self):
        args = update.installer_args(Path(r"D:\Tools\NXToolbox"), silent=False)
        self.assertNotIn("/VERYSILENT", args)
        self.assertNotIn("/NXUPDATE", args)
        self.assertIn(r"/DIR=D:\Tools\NXToolbox", args)


if __name__ == "__main__":
    unittest.main()
