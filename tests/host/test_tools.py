"""工具列表的顺序：做好的按 order 排在前，还没做好的（首页的"敬请期待"）始终在最后。"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

import host  # noqa: E402


class ToolOrderTest(unittest.TestCase):
    def test_unfinished_tools_go_last(self):
        root = support.temp_dir(self, "nxtools_")
        for tool_id, order, ready in (("a", 1, True), ("b", 2, False), ("c", 3, True), ("d", 4, False)):
            folder = root / tool_id
            folder.mkdir()
            (folder / "tool.json").write_text(json.dumps({"name": tool_id, "order": order}), encoding="utf-8")
            if ready:
                (folder / "main.py").write_text("", encoding="utf-8")
        with mock.patch.object(host, "TOOLS_DIR", root):
            self.assertEqual([t["id"] for t in host.read_tools()], ["a", "c", "b", "d"])

    def test_real_tools_have_no_placeholder_in_between(self):
        ready = [t["ready"] for t in host.read_tools()]
        self.assertEqual(ready, sorted(ready, reverse=True), "做好的工具都要排在没做好的前面")


if __name__ == "__main__":
    unittest.main()
