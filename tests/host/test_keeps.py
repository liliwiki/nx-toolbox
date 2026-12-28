"""工具箱「设置」里分工具的保留开关：每个工具在 tool.json 里声明的，和它收尾时认的是同一套。"""

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

import host  # noqa: E402
from nxsdk import tidy  # noqa: E402
from nxsdk.api import Context, tool_settings, update_tool_settings  # noqa: E402

api = host.LauncherApi(Context(base=host.BASE, frozen=False, process_t0=0.0))


class Keeps(unittest.TestCase):
    def test_every_switch_is_read_by_its_tool(self):
        groups = {g["id"]: [i["key"] for i in g["items"]] for g in api.keeps()}
        self.assertIn("swap", groups)
        for tool in host.read_tools():
            code = "\n".join(p.read_text(encoding="utf-8") for p in Path(tool["dir"]).rglob("*.py"))
            used = set(re.findall(r'tidy\.kept\(TOOL_ID, "(\w+)"\)', code)) | ({"firmware"} if "firmware.forget()" in code else set())
            with self.subTest(tool=tool["id"]):
                self.assertEqual(set(groups.get(tool["id"], [])), used)

    def test_switch_is_saved_for_that_tool_only(self):
        self.addCleanup(tidy.set_kept, "swap", "downloads", False)
        update_tool_settings("swap", {}, {"snapshot": False})
        self.addCleanup(update_tool_settings, "swap", {}, {"snapshot": True})
        self.assertEqual(api.set_keep("swap", "downloads", True), {"ok": True})
        on = {(g["id"], i["key"]) for g in api.keeps() for i in g["items"] if i["on"]}
        self.assertEqual(on, {("swap", "downloads")})
        self.assertFalse(tool_settings("swap", {})["snapshot"], "工具自己的设置不受影响")
        self.assertIn("error", api.set_keep("swap", "没有的", True))
        self.assertIn("error", api.set_keep("nobody", "downloads", True))

    def test_sizes(self):
        out = support.temp_dir(self, "keeps_")
        support.write(out, "线刷文件 20.0.0/BOOT0", bytes(3 << 20))
        support.write(out, "别的/BOOT0", bytes(5 << 20))
        update_tool_settings("flash", {}, {"out_dir": str(out)})
        self.addCleanup(update_tool_settings, "flash", {}, {"out_dir": ""})
        sizes = {(g["id"], i["key"]): i["mb"] for g in api.keeps() for i in g["items"]}
        if ("flash", "files") in sizes:
            self.assertEqual(sizes["flash", "files"], 3.0)

    def test_update_file_goes_unless_it_is_being_installed(self):
        with mock.patch.object(host.update, "cleanup") as cleanup:
            fresh = host.LauncherApi(Context(base=host.BASE, frozen=False, process_t0=0.0))
            fresh._tidy()
            cleanup.assert_called_once()
            fresh._installing = True
            fresh._tidy()
            cleanup.assert_called_once()


if __name__ == "__main__":
    unittest.main()
