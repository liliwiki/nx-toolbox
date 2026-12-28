"""收费工具要在 tool.json 里写明，并且真的在开始写入时核对激活；免费的和恢复用的不能核对。"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

TOOLS = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in (support.ROOT / "tools").glob("*/tool.json")}


class Paid(unittest.TestCase):
    def test_swap_is_free(self):
        self.assertFalse(TOOLS["swap"].get("paid"))
        for path in (support.ROOT / "tools" / "swap").rglob("*.py"):
            self.assertNotIn("license", path.read_text(encoding="utf-8"), path.name)

    def test_paid_tools_ask_before_writing(self):
        for name, tool in TOOLS.items():
            main = support.ROOT / "tools" / name / "main.py"
            if tool.get("paid") and main.is_file():
                with self.subTest(tool=name):
                    self.assertRegex(main.read_text(encoding="utf-8"), r"license\.(begin|start_flash)\(")

    def test_no_private_key_in_the_repository(self):
        for path in support.ROOT.rglob("*"):
            if path.suffix in (".pem", ".key", ".pfx", ".db") and not {".venv", "backup", "node_modules", "build", "dist"} & set(path.parts):
                self.fail(f"不该在仓库里：{path}")


if __name__ == "__main__":
    unittest.main()
