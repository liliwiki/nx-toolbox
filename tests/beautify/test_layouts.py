"""美化的布局：读布局包、合并可选项（和 Themezer 网站的结果一致的那些规则）、填入用户的值、
把布局放进主题和从主题里去掉、布局商店的下载和缓存、恢复系统默认主题。

布局包用一个按真实仓库结构做的小 ZIP 代替。"""

import base64
import io
import json
import os
import sys
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402
from support import write  # noqa: E402

api = support.load_tool("beautify")
from core import archive, layouts, nxtheme, screens, store  # noqa: E402  （要在加载工具之后）
from core.layouts import Built, LayoutError  # noqa: E402
from core.nxtheme import ThemeError  # noqa: E402
from test_beautify import jpeg  # noqa: E402

HOME = "Layouts-master/targets/ResidentMenu/"
SELECT_KEY = "ResidentMenu/0_SELECT_Bg"
HIDE_KEY, SIZE_KEY, TINT_KEY, DROP_KEY = ("u-foo/1_TOGGLE_Hide P1", "u-foo/2_INTEGER(0,100)_Size",
                                         "u-foo/3_COLOR_Tint", "u-foo/4_TOGGLE_Drop P2")


def j(data) -> bytes:
    return json.dumps(data).encode()


def pack_files() -> dict:
    a = "blyt/A.bflyt"
    return {
        HOME + "Foo/details.json": j({"uuid": "u-foo", "description": "一个布局"}),
        HOME + "Foo/layout.json": j({"PatchName": "Foo", "AuthorName": "amy", "TargetName": "ResidentMenu.szs", "ID": "old",
                                     "Ready8X": True, "TargetFirmware": 2000,
                                     "Files": [{"FileName": a, "Patches": [{"PaneName": "P1", "Visible": True},
                                                                         {"PaneName": "P2", "Size": {"X": 1, "Y": 2}}]}],
                                     "Anims": [{"FileName": "anim/A.bflan", "AnimJson": "x"}]}),
        HOME + "Foo/overlay-dark.png": b"DARK",
        HOME + "Foo/overlay-light.png": b"LIGHT",
        HOME + "Foo/options/1_TOGGLE_Hide P1/enable.json": j({"uuid": "v-hide", "Files": [
            {"FileName": a, "Patches": [{"PaneName": "P1", "Visible": False}]}]}),
        HOME + "Foo/options/2_INTEGER(0,100)_Size/value.json": j({"uuid": "v-size", "Files": [
            {"FileName": a, "Patches": [{"PaneName": "P2", "Size": {"X": "??{integer}*2??", "Y": "??{integer}^2??"},
                                         "UsdPatches": [{"PropName": "R", "PropValues": ["??{integer}??"]}]}]}]}),
        HOME + "Foo/options/3_COLOR_Tint/value.json": j({"uuid": "v-tint", "Files": [
            {"FileName": a, "Patches": [{"PaneName": "P3", "ColorTL": "??{color:AARRGGBB}??"}]}]}),
        HOME + "Foo/options/4_TOGGLE_Drop P2/enable.json": j({"uuid": "v-drop", "Files": [
            {"FileName": a, "Patches": [{"PaneName": "P2", "__self": None}]}]}),
        HOME + "_GLOBAL/options/0_SELECT_Bg/Dark.json": j({"uuid": "s-dark", "Files": [
            {"FileName": "blyt/Bg.bflyt", "Patches": [{"PaneName": "B", "Color": "000000"}]}]}),
        HOME + "_GLOBAL/options/0_SELECT_Bg/Light.json": j({"uuid": "s-light", "Files": [
            {"FileName": "blyt/Bg.bflyt", "Patches": [{"PaneName": "B", "Color": "FFFFFF"}]}]}),
        HOME + "Default/details.json": j({"uuid": "u-default"}),
        "Layouts-master/targets/Entrance/CommonOnly/details.json": j({"uuid": "u-common"}),
        "Layouts-master/targets/Entrance/CommonOnly/common.json": j({"PatchName": "c", "AuthorName": "bob", "Files": []}),
        "Layouts-master/targets/Entrance/Broken/details.json": b"not json",
        "Layouts-master/targets/Unknown/X/details.json": j({"uuid": "u-x"}),
        "Layouts-master/README.md": b"hi",
    }


def make_pack(path: Path, files: dict | None = None, comment: bytes = b"abc1234def") -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in (files or pack_files()).items():
            zf.writestr(name, data)
        zf.comment = comment
    path.write_bytes(buf.getvalue())
    return path


class Pack(unittest.TestCase):
    def setUp(self):
        self.path = str(make_pack(support.temp_dir(self, "layouts_") / "pack.zip"))
        self.cat = layouts.read(self.path)

    def test_read(self):
        self.assertEqual(self.cat.commit, "abc1234def")
        self.assertEqual(sorted(self.cat.layouts), ["u-common", "u-default", "u-foo"])      # 坏的、不认识的界面跳过
        foo = self.cat.layouts["u-foo"]
        self.assertEqual((foo.target, foo.folder, foo.name, foo.author, foo.firmware), ("home", "ResidentMenu", "Foo", "amy", 2000))
        self.assertEqual(foo.public()["firmware"], "20.0")
        self.assertEqual([l.name for l in self.cat.for_target("home")], ["Default", "Foo"])
        options = self.cat.options(foo)                                       # 共用的和自己的按优先级排
        self.assertEqual([o.key for o in options], [SELECT_KEY, HIDE_KEY, SIZE_KEY, TINT_KEY, DROP_KEY])
        self.assertEqual([c["uuid"] for c in options[0].public()["choices"]], ["s-dark", "s-light"])
        self.assertEqual((options[2].low, options[2].high), (0, 100))
        common = self.cat.layouts["u-common"]
        self.assertEqual((common.target, common.author, common.layout), ("lock", "bob", None))

    def test_overlay(self):
        foo = self.cat.layouts["u-foo"]
        self.assertEqual(layouts.overlay(self.path, foo, "light"), b"LIGHT")
        self.assertEqual(layouts.overlay(self.path, foo, "dark"), b"DARK")
        self.assertIsNone(layouts.overlay(self.path, self.cat.layouts["u-common"], "dark"))

    def test_not_a_pack(self):
        bad = support.temp_dir(self, "layouts_") / "bad.zip"
        make_pack(bad, {"readme.txt": b"x"})
        with self.assertRaises(LayoutError):
            layouts.read(str(bad))
        bad.write_bytes(b"garbage")
        with self.assertRaises(LayoutError):
            layouts.read(str(bad))

    def test_build_without_options(self):
        built = layouts.build(self.cat, "u-foo")
        data = json.loads(built.layout)
        self.assertEqual(list(data)[:5], ["PatchName", "AuthorName", "TargetName", "ID", "TargetFirmware"])
        self.assertEqual((data["TargetName"], data["ID"]), ("ResidentMenu.szs", "NXToolbox:u-foo"))
        self.assertNotIn("Ready8X", data)
        self.assertNotIn("HideOnlineBtn", data)                               # 布局没写的不加（和 Themezer 一样）
        self.assertEqual(data["Anims"], [{"FileName": "anim/A.bflan", "AnimJson": "x"}])
        self.assertIsNone(built.common)
        self.assertEqual(built.info, "Foo by amy")

    def test_build_with_options(self):
        built = layouts.build(self.cat, "u-foo", {SELECT_KEY: "s-light", HIDE_KEY: True, SIZE_KEY: 5, TINT_KEY: "#11223344",
                                                   DROP_KEY: False})
        data = json.loads(built.layout)
        self.assertEqual(data["ID"], "NXToolbox:u-foo|s-light,v-hide,v-size(5),v-tint(#11223344)")
        files = {f["FileName"]: f for f in data["Files"]}
        panes = {p["PaneName"]: p for p in files["blyt/A.bflyt"]["Patches"]}
        self.assertFalse(panes["P1"]["Visible"])
        self.assertEqual(panes["P2"]["Size"], {"X": 10, "Y": 25})              # 整个是记号的变成数字
        self.assertEqual(panes["P2"]["UsdPatches"][0]["PropValues"], ["5"])    # PropValues 里的保持文字
        self.assertEqual(panes["P3"]["ColorTL"], "44112233")
        self.assertEqual(files["blyt/Bg.bflyt"]["Patches"], [{"PaneName": "B", "Color": "FFFFFF"}])

    def test_drop_with_self_null(self):
        data = json.loads(layouts.build(self.cat, "u-foo", {DROP_KEY: True}).layout)
        self.assertEqual([p["PaneName"] for p in data["Files"][0]["Patches"]], ["P1"])

    def test_bad_choices(self):
        for choices in ({SIZE_KEY: 101}, {SIZE_KEY: "abc"}, {SIZE_KEY: 1.5}, {SELECT_KEY: "nope"}, {TINT_KEY: "red"}):
            with self.subTest(choices=choices), self.assertRaises(LayoutError):
                layouts.build(self.cat, "u-foo", choices)
        with self.assertRaises(LayoutError):
            layouts.build(self.cat, "gone")

    def test_default_layout_with_option(self):
        self.assertIsNone(layouts.build(self.cat, "u-default").layout)       # 什么都不选就不用写布局
        data = json.loads(layouts.build(self.cat, "u-default", {SELECT_KEY: "s-dark"}).layout)
        self.assertEqual((data["HideOnlineBtn"], data["TargetFirmware"]), (False, 2000))   # 和 Themezer 一样
        self.assertEqual(data["Files"], [{"FileName": "blyt/Bg.bflyt", "Patches": [{"PaneName": "B", "Color": "000000"}]}])

    def test_common_only_layout(self):
        built = layouts.build(self.cat, "u-common")
        self.assertIsNone(built.layout)
        common = json.loads(built.common)
        self.assertEqual((common["TargetName"], common["ID"]), ("common.szs", "NXToolbox:u-common-common"))


class Merge(unittest.TestCase):
    def test_match_append_and_replace_value_arrays(self):
        base = [{"PaneName": "x", "Size": {"X": 1, "Y": 2}, "PropValues": ["1", "2"]}]
        out = layouts.patch(base, [{"PaneName": "x", "Size": {"Y": 5}, "PropValues": ["3"]}, {"PaneName": "y"}])
        self.assertEqual(out, [{"PaneName": "x", "Size": {"X": 1, "Y": 5}, "PropValues": ["3"]}, {"PaneName": "y"}])

    def test_self_null_removes_item_or_property(self):
        base = [{"PaneName": "x", "Visible": True, "Size": {"X": 1}}, {"PaneName": "y"}]
        out = layouts.patch(base, [{"PaneName": "x", "Size": {"__self": None}}, {"PaneName": "y", "__self": None}])
        self.assertEqual(out, [{"PaneName": "x", "Visible": True}])

    def test_duplicate_names_stay_together_and_last_one_is_patched(self):
        # 有的布局同一个文件写了两条：Themezer 两条都留着、挪到一起，补丁合进后一条
        base = [{"FileName": "a", "Patches": [{"PaneName": "p"}]}, {"FileName": "b"},
                {"FileName": "a", "Patches": [{"PaneName": "q"}]}]
        out = layouts.patch(base, [{"FileName": "a", "Patches": [{"PaneName": "q", "Visible": False}]}])
        self.assertEqual(out, [{"FileName": "a", "Patches": [{"PaneName": "p"}]},
                               {"FileName": "a", "Patches": [{"PaneName": "q", "Visible": False}]}, {"FileName": "b"}])

    def test_tokens_and_expressions(self):
        self.assertEqual(layouts.fill("??{decimal}/2??", "DECIMAL", 3), 1.5)
        self.assertEqual(layouts.fill("w=??max({integer}, 10)??px", "INTEGER", 4), "w=10px")
        self.assertEqual(layouts.fill("??{string}!??", "STRING", "hi"), "hi!")
        self.assertEqual(layouts.fill("??{color:R}??", "COLOR", (255, 0, 0, 255)), 1)
        for expr in ("??__import__('os')??", "??2^999??", "??(-8)^0.5??", "??{integer}/0??"):
            with self.subTest(expr=expr), self.assertRaises(LayoutError):
                layouts.fill(expr, "INTEGER", 3)

    def test_imported_layout_file(self):
        text = json.dumps({"PatchName": "Mine", "AuthorName": "me", "TargetName": "ResidentMenu.szs", "Files": []})
        built = layouts.imported(text, "home")
        self.assertEqual((json.loads(built.layout)["PatchName"], built.info), ("Mine", "Mine by me"))
        with self.assertRaises(LayoutError):
            layouts.imported(text, "lock")                                  # 别的界面的布局
        with self.assertRaises(LayoutError):
            layouts.imported(json.dumps({"TargetName": "common.szs", "Files": []}), "home")
        with self.assertRaises(LayoutError):
            layouts.imported("not json", "home")
        with self.assertRaises(LayoutError):
            layouts.imported("{}", "home")

    def test_api_checks_imported_file_before_writing(self):
        text = json.dumps({"PatchName": "Mine", "TargetName": "ResidentMenu.szs", "Files": []})
        self.assertEqual(api.check_layout_file(text, "home"), {"ok": True})
        self.assertIn("主菜单", api.check_layout_file(text, "lock")["error"])          # 选文件时就说出是给哪个界面的
        self.assertIn("error", api.check_layout_file("not json", "home"))
        self.assertIn("error", api.check_layout_file(None, "home"))


class ThemeLayouts(unittest.TestCase):
    LAYOUT = Built(b'{"PatchName": "L", "Files": []}', b'{"PatchName": "C"}', "L by x")

    def test_build_with_layout_and_without_background(self):
        theme = nxtheme.load(nxtheme.build("只有布局", "", "home", None, self.LAYOUT))
        self.assertEqual(sorted(n for n, _ in theme.files), ["common.json", "info.json", "layout.json"])
        self.assertEqual((theme.info["LayoutInfo"], theme.layout_name), ("L by x", "L by x"))
        self.assertIsNone(theme.background())
        with self.assertRaises(ThemeError):
            nxtheme.build("空", "", "home", None, None)

    def test_edit_layout_keep_set_and_remove(self):
        info = json.dumps({"Version": 17, "ThemeName": "t", "Author": "a", "Target": "home", "LayoutInfo": "Old"}).encode()
        original = archive.zip_write([("info.json", info), ("image.jpg", b"bg"), ("layout.json", b'{"PatchName": "Old"}'),
                                      ("preview.png", b"p"), ("home.png", b"icon")])
        kept = nxtheme.load(nxtheme.edit(original, jpeg()))
        self.assertEqual(kept.find("layout.json"), b'{"PatchName": "Old"}')
        changed = nxtheme.load(nxtheme.edit(original, layout=self.LAYOUT))
        self.assertEqual(sorted(n for n, _ in changed.files), ["common.json", "home.png", "image.jpg", "info.json", "layout.json"])
        self.assertEqual(changed.find("layout.json"), self.LAYOUT.layout)
        self.assertEqual(changed.info["LayoutInfo"], "L by x")
        self.assertEqual(changed.find("image.jpg"), b"bg")
        removed = nxtheme.load(nxtheme.edit(original, layout=None))
        self.assertFalse(removed.has_layout)
        self.assertEqual((removed.info["LayoutInfo"], removed.info["ThemeName"]), ("", "t"))

    def test_edit_keeps_legacy_format_and_refuses_empty_theme(self):
        info = json.dumps({"Version": 10, "ThemeName": "老", "Target": "home"}).encode()
        legacy = archive.yaz0_encode(archive.sarc_write([("info.json", info), ("layout.json", b"{}")]))
        edited = nxtheme.edit(legacy, layout=self.LAYOUT)
        self.assertTrue(archive.is_yaz0(edited))
        with self.assertRaises(ThemeError):
            nxtheme.edit(legacy, layout=None)                               # 去掉布局就什么都没有了

    def test_layout_name(self):
        def theme(info, files):
            return nxtheme.load(archive.zip_write([("info.json", json.dumps(info).encode()), *files]))
        self.assertEqual(theme({"LayoutInfo": "A"}, [("layout.json", b"{}")]).layout_name, "A")
        self.assertEqual(theme({}, [("layout.json", b'{"PatchName": "B"}')]).layout_name, "B")
        self.assertEqual(theme({}, [("layout.json", b"broken")]).layout_name, "自定义布局")
        self.assertEqual(theme({"LayoutInfo": "A"}, []).layout_name, "")


class StoreTest(unittest.TestCase):
    """布局商店从 file:// 地址"下载"，走和真的下载站一样的代码。"""

    def setUp(self):
        self.src = make_pack(support.temp_dir(self, "layouts_src_") / "themezer-layouts.zip")
        self.addCleanup(setattr, store, "URL", store.URL)
        store.URL = self.src.as_uri()
        self.clean()
        self.addCleanup(self.clean)

    @staticmethod
    def clean():
        import shutil
        shutil.rmtree(store.DIR, ignore_errors=True)
        store._cache = None

    def test_download_check_and_cache(self):
        self.assertEqual(store.state(), {"have": False, "fetched": None, "due": True})
        self.assertTrue(store.check())
        seen = []
        store.download(lambda done, total: seen.append((done, total)), lambda: None)
        self.assertEqual(seen[-1], (self.src.stat().st_size, self.src.stat().st_size))
        state = store.state()
        self.assertTrue(state["have"] and not state["due"])
        self.assertFalse(store.check())                                     # 下载站上没变
        self.assertIs(store.catalog(), store.catalog())                     # 读过的记住
        self.assertEqual(store.overlay("u-foo", "light"), b"LIGHT")
        self.assertIsNone(store.overlay("gone", "dark"))

        files = pack_files()
        files[HOME + "Foo/details.json"] = j({"uuid": "u-foo", "description": "改过的说明，长度也变了"})
        make_pack(self.src, files)
        os.utime(self.src, (time.time() + 60, time.time() + 60))
        self.assertTrue(store.check())

    def test_bad_download_keeps_the_old_pack(self):
        store.download(lambda *a: None, lambda: None)
        before = store.ZIP.read_bytes()
        self.src.write_bytes(b"not a zip")
        with self.assertRaises(LayoutError):
            store.download(lambda *a: None, lambda: None)
        self.assertEqual(store.ZIP.read_bytes(), before)
        self.assertEqual([p.name for p in store.DIR.iterdir() if p.name.endswith(".part")], [])

    def test_network_errors_do_not_point_to_settings(self):
        """连不上、超时、下到一半断开：说下载站连不上，不提"到设置里改下载地址"（美化工具没有这个设置）。"""
        import socket
        import urllib.error
        from unittest import mock

        from nxsdk.api import explain

        refused = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
        cases = [(refused, "连不上下载站"), (urllib.error.URLError(socket.timeout("timed out")), "超时"),
                 (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "找不到下载站"),
                 (TimeoutError("timed out"), "超时")]
        for exc, words in cases:
            with self.subTest(exc=exc), mock.patch.object(store.urllib.request, "urlopen", side_effect=exc):
                for call in (store.check, lambda: store.download(lambda *a: None, lambda: None)):
                    with self.assertRaises(OSError) as caught:
                        call()
                    shown = explain(caught.exception)
                    self.assertIn(words, shown)
                    self.assertNotIn("设置", shown)
                checked = api.store_check()["error"]
                self.assertIn(words, checked)
                self.assertNotIn("设置", checked)

        class Dropped(io.BytesIO):                                          # 连上了，下到一半超时
            headers = {"Content-Length": "100"}

            def read(self, *a):
                raise TimeoutError("timed out")

            def __enter__(self):
                return self

        with mock.patch.object(store.urllib.request, "urlopen", return_value=Dropped()):
            with self.assertRaises(OSError) as caught:
                store.download(lambda *a: None, lambda: None)
        self.assertEqual(explain(caught.exception), "连接下载站超时，请检查网络后重试")
        self.assertEqual([p.name for p in store.DIR.iterdir() if p.name.endswith(".part")], [])

    def test_catalog_without_download(self):
        with self.assertRaises(LayoutError):
            store.catalog()
        self.assertIn("error", api.store_layouts("home"))

    def test_api_downloads_in_background(self):
        self.assertTrue(api.store_update()["ok"])
        deadline = time.time() + 20
        while api.store_job()["running"] and time.time() < deadline:
            time.sleep(0.05)
        job = api.store_job()
        self.assertEqual((job["error"], job["result"]), (None, {"count": 3}))
        listed = api.store_layouts("home")
        self.assertEqual([l["name"] for l in listed["layouts"]], ["Default", "Foo"])
        self.assertEqual(listed["commit"], "abc1234")
        self.assertEqual([len(l["options"]) for l in listed["layouts"]], [1, 5])
        self.assertEqual(api.store_overlay("u-foo", "light")["src"], "data:image/png;base64," + base64.b64encode(b"LIGHT").decode())
        self.assertEqual(api.store_overlay("gone"), {})


class ApplyLayouts(unittest.TestCase):
    """通过页面接口：新建只有布局的主题、换布局、去掉布局、恢复系统默认主题。"""

    def setUp(self):
        StoreTest.clean()
        self.addCleanup(StoreTest.clean)
        src = make_pack(support.temp_dir(self, "layouts_src_") / "themezer-layouts.zip")
        self.addCleanup(setattr, store, "URL", store.URL)
        store.URL = src.as_uri()
        store.download(lambda *a: None, lambda: None)
        self.sd = support.temp_dir(self, "beautify_sd_")
        info = json.dumps({"Version": 17, "ThemeName": "老主题", "Author": "a", "Target": "home"}).encode()
        write(self.sd, "themes/old.nxtheme", archive.zip_write([("info.json", info), ("image.jpg", jpeg())]))
        self.path = str(self.sd)

    def items(self) -> dict:
        data = api.overview(self.path)
        return {i["id"]: i for s in data["sections"] for i in s["items"]}

    def theme(self, rel: str) -> nxtheme.Theme:
        return nxtheme.load((self.sd / rel).read_bytes())

    def test_new_theme_with_only_a_layout(self):
        payload = {"name": "布局", "target": "home", "layout": {"uuid": "u-foo", "choices": {HIDE_KEY: True}}}
        result = api.apply(self.path, screens.NEW_THEME, payload)
        self.assertTrue(result["ok"], result)
        theme = self.theme("themes/布局.nxtheme")
        self.assertIsNone(theme.background())
        self.assertEqual(json.loads(theme.find("layout.json"))["ID"], "NXToolbox:u-foo|v-hide")
        self.assertEqual(theme.info["LayoutInfo"], "Foo by amy")
        self.assertIn("error", api.apply(self.path, screens.NEW_THEME, {**payload, "target": "lock"}))   # 主菜单的布局
        self.assertIn("error", api.apply(self.path, screens.NEW_THEME, {"name": "空", "target": "home"}))

    def test_change_then_remove_layout_of_existing_theme(self):
        rel = "themes/old.nxtheme"
        self.assertIn("error", api.apply(self.path, screens.THEME + rel, {}))           # 什么都没改
        result = api.apply(self.path, screens.THEME + rel, {"layout": {"uuid": "u-foo", "choices": {SIZE_KEY: 50}}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["record"]["title"], "修改主题「old.nxtheme」的布局")
        self.assertEqual(self.theme(rel).find("image.jpg"), jpeg())                     # 背景不动
        item = self.items()[screens.THEME + rel]
        self.assertEqual((item["layout"], item["target"]), ("Foo by amy", "home"))

        imported = json.dumps({"PatchName": "Mine", "TargetName": "ResidentMenu.szs", "Files": []})
        self.assertTrue(api.apply(self.path, screens.THEME + rel, {"layout": {"import": imported}})["ok"])
        self.assertEqual(self.theme(rel).layout_name, "Mine")
        self.assertTrue(api.apply(self.path, screens.THEME + rel, {"layout": {"none": True}})["ok"])
        self.assertFalse(self.theme(rel).has_layout)
        self.assertIn("error", api.apply(self.path, screens.THEME + rel, {"layout": {"uuid": "u-foo", "choices": {SIZE_KEY: 999}}}))

    def test_restore_default_theme_then_undo(self):
        c = "atmosphere/contents/"
        installed = [c + "0100000000001000/romfs/lyt/ResidentMenu.szs", c + "0100000000001000/bak_1/old_version_hash.bin",
                     c + "0100000000001000/bak_1/ResidentMenu.szs", c + "0100000000001013/romfs/lyt/MyPage.szs",
                     c + "0100000000000811/romfs/nxtheme/cmn.szs"]
        others = [c + "0100000000001000/exefs/main", c + "0100000000001000/bak_x/note.txt", c + "010000000000BD00/exefs.nsp"]
        for rel in installed + others:
            write(self.sd, rel, rel.encode())
        item = self.items()[screens.THEME_DEFAULT]
        self.assertTrue(item["ok"])
        self.assertEqual(item["files"], len(installed))
        self.assertEqual(sorted(screens.installed_theme(self.path)), sorted(installed))

        result = api.apply(self.path, screens.THEME_DEFAULT, {})
        self.assertTrue(result["ok"], result)
        for rel in installed:
            self.assertFalse((self.sd / rel).exists(), rel)
        for rel in others:
            self.assertTrue((self.sd / rel).exists(), rel)                           # 别的东西不动
        self.assertFalse((self.sd / c / "0100000000001013").exists())                # 空了的文件夹也删掉
        self.assertFalse((self.sd / c / "0100000000001000/romfs").exists())
        self.assertTrue((self.sd / "themes/old.nxtheme").exists())
        self.assertFalse(self.items()[screens.THEME_DEFAULT]["ok"])
        self.assertIn("error", api.apply(self.path, screens.THEME_DEFAULT, {}))

        self.assertTrue(api.undo(self.path, result["record"]["id"])["ok"])
        for rel in installed:
            self.assertEqual((self.sd / rel).read_bytes(), rel.encode())
        self.assertEqual(api.history(self.path), [])


if __name__ == "__main__":
    unittest.main()
