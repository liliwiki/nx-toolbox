"""页面拼装：共用的样式脚本和页面自己拆出去的文件都嵌进页面，WebView 拿到的是一整页。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

import host  # noqa: E402


class RenderTest(unittest.TestCase):
    def test_tool_pages_are_one_piece(self):
        expected = {"swap": ("function paintHero", "function paintGroups", "VIEW.fw", ".grp-h{")}
        for tool, names in expected.items():
            with self.subTest(tool=tool):
                html = host.render_page(host.TOOLS_DIR / tool / "index.html")
                self.assertNotIn("<script src=", html)
                self.assertNotIn('<link rel="stylesheet"', html)
                self.assertNotIn("/*BASE_", html)
                for name in names:
                    self.assertIn(name, html)

    def test_the_tool_icon_is_filled_in(self):
        for tool in ("swap",):
            with self.subTest(tool=tool):
                html = host.render_page(host.TOOLS_DIR / tool / "index.html")
                self.assertNotIn("/*TOOL_ICON*/", html)
                self.assertIn('const TOOL_ICON = {"from"', html)
        self.assertIn("const TOOL_ICON = null", host.render_page(host.BASE / "launcher" / "index.html"))

    def test_only_files_inside_the_page_folder(self):
        folder = support.temp_dir(self, "nxrender_")
        (folder / "a.js").write_text("const s = '</script>';", encoding="utf-8")
        page = folder / "index.html"
        page.write_text('<script src="a.js"></script><script src="../outside.js"></script>', encoding="utf-8")
        html = host.render_page(page)
        self.assertIn("<script>const s = '<\\/script>';</script>", html)
        self.assertIn('<script src="../outside.js"></script>', html, "页面文件夹外面的不嵌")


if __name__ == "__main__":
    unittest.main()
