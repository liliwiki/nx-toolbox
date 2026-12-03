"""美化：图片和主题文件的格式、大气层开机画面写进 package3、hekate 的启动项图标该写到哪、
替换和撤销（通过页面接口，存储卡用临时文件夹假扮）。"""

import base64
import json
import os
import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402
from support import write  # noqa: E402

api = support.load_tool("beautify")
from core import archive, hekate, history, images, nxtheme, screens, splash  # noqa: E402  （要在加载工具之后）
from core.nxtheme import ThemeError  # noqa: E402


def pattern(w: int, h: int, seed: int = 0, alpha: int | None = 255) -> bytes:
    """每个像素都不一样的图，方便看出转错、错位。"""
    out = bytearray()
    for y in range(h):
        for x in range(w):
            out += bytes(((x * 7 + seed) & 255, (y * 13 + seed) & 255, (x + y * 3 + seed) & 255,
                          alpha if alpha is not None else (x * y) & 255))
    return bytes(out)


def pixel(rgba: bytes, w: int, x: int, y: int) -> bytes:
    return rgba[(y * w + x) * 4:(y * w + x) * 4 + 4]


def jpeg(w: int = 1280, h: int = 720) -> bytes:
    """只有文件头的 JPEG：够读出尺寸，主题文件里只存不解码。"""
    return (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            + b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w) + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
            + b"\xff\xd9")


def package3(kips: list[tuple[int, int]] | None = None, fusee_at: int = splash.FUSEE_OFFSET) -> bytes:
    """像大气层编译出来的那样：8 MB，文件头里登记 fusee 和几个 kip 的位置。"""
    entries = [(fusee_at, 0x1000, b"fusee")] + [(start, size, b"kip%d" % i) for i, (start, size) in enumerate(kips or [(0x100000, 0x2000)])]
    head = bytearray(b"PK31" + struct.pack("<II", 0x20, 0) + bytes(0x20 - 12))
    head[0x20:0x24] = b"FSS0"
    head += bytes(0x40 - len(head))
    struct.pack_into("<I", head, 0x24, splash.FILE_SIZE)
    struct.pack_into("<II", head, 0x2C, 0x40, len(entries))
    struct.pack_into("<BBBB", head, 0x38, 0, 10, 1, 1)
    for start, size, name in entries:
        head += struct.pack("<IIBBBBI16s", start, size, 6, 0, 0, 0, 0xCCCCCCCC, name)
    data = bytearray(b"\xcc" * splash.FILE_SIZE)
    data[:len(head)] = head
    return bytes(data)


def dds_dxt1(blocks: list[bytes], w: int, h: int) -> bytes:
    header = bytearray(128)
    header[:4] = b"DDS "
    struct.pack_into("<IIII", header, 4, 124, 0x1007, h, w)
    struct.pack_into("<II4s", header, 76, 32, 0x4, b"DXT1")
    return bytes(header) + b"".join(blocks)


class Images(unittest.TestCase):
    def test_rotate_ccw_then_cw_is_identity(self):
        rgba = pattern(5, 3)
        portrait, pw, ph = images.rotate_ccw(rgba, 5, 3)
        self.assertEqual((pw, ph), (3, 5))
        # 逆时针转：原图右上角到了左上角，左上角到了左下角
        self.assertEqual(pixel(portrait, 3, 0, 0), pixel(rgba, 5, 4, 0))
        self.assertEqual(pixel(portrait, 3, 0, 4), pixel(rgba, 5, 0, 0))
        self.assertEqual(images.rotate_cw(portrait, pw, ph), (rgba, 5, 3))

    def test_bmp_round_trip_keeps_alpha_and_header_is_what_hekate_checks(self):
        rgba = pattern(6, 4, alpha=None)
        bmp = images.encode_bmp(rgba, 6, 4)
        self.assertEqual(bmp[:2], b"BM")
        self.assertEqual(bmp[28], 32)                                       # hekate 只认 32 位
        self.assertEqual(struct.unpack_from("<I", bmp, 2)[0], len(bmp))     # hekate 按这个大小读
        self.assertEqual(images.decode_bmp(bmp), (rgba, 6, 4))

    def test_bmp_24_bit_and_top_down(self):
        w, h = 3, 2
        stride = 12                                                         # 3×3=9 字节补到 4 的倍数
        rows = [bytes((10, 20, 30) * 3) + bytes(3), bytes((40, 50, 60) * 3) + bytes(3)]   # BGR
        info = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 24, 0, stride * h, 0, 0, 0, 0)   # 负的高度：从上往下存
        bmp = struct.pack("<2sIHHI", b"BM", 54 + stride * h, 0, 0, 54) + info + b"".join(rows)
        rgba, dw, dh = images.decode_bmp(bmp)
        self.assertEqual((dw, dh), (3, 2))
        self.assertEqual(pixel(rgba, 3, 0, 0), bytes((30, 20, 10, 255)))
        self.assertEqual(pixel(rgba, 3, 2, 1), bytes((60, 50, 40, 255)))

    def test_32_bit_bmp_without_alpha_is_opaque(self):
        bmp = bytearray(images.encode_bmp(pattern(2, 2), 2, 2))
        bmp[54 + 3::4] = bytes(4)                                           # 透明通道全是 0：其实是"没用到"
        rgba, _, _ = images.decode_bmp(bytes(bmp))
        self.assertEqual(set(rgba[3::4]), {255})

    def test_png_and_shrink(self):
        small, w, h = images.shrink(pattern(100, 40), 100, 40, 30, 30)
        self.assertEqual((w, h), (25, 10))
        png = images.encode_png(small, w, h)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
        self.assertEqual(len(zlib.decompress(idat)), (w * 4 + 1) * h)

    def test_jpeg_size(self):
        self.assertEqual(images.jpeg_size(jpeg(1280, 720)), (1280, 720))
        with self.assertRaises(images.ImageError):
            images.jpeg_size(b"\x89PNG....")

    def test_dds_dxt1(self):
        red_then_blue = struct.pack("<HHI", 0xF800, 0x001F, 0x55555555 & 0x0000FFFF)   # 前两行用 1 号色（蓝），后两行 0 号色（红）
        rgba, w, h = images.decode_dds(dds_dxt1([red_then_blue], 4, 4))
        self.assertEqual((w, h), (4, 4))
        self.assertEqual(pixel(rgba, 4, 0, 0), bytes((0, 0, 255, 255)))
        self.assertEqual(pixel(rgba, 4, 3, 3), bytes((255, 0, 0, 255)))


class Archives(unittest.TestCase):
    def test_yaz0_literal_round_trip(self):
        data = bytes(range(256)) * 3 + b"tail"
        packed = archive.yaz0_encode(data)
        self.assertTrue(archive.is_yaz0(packed))
        self.assertEqual(archive.yaz0_decode(packed), data)

    def test_yaz0_back_reference_overlapping(self):
        # a b c 原样，再往回 3 个字节复制 6 个：abcabcabc
        stream = b"Yaz0" + struct.pack(">I", 9) + bytes(8) + bytes((0xE0,)) + b"abc" + bytes((0x40, 0x02))
        self.assertEqual(archive.yaz0_decode(stream), b"abcabcabc")

    def test_truncated_yaz0_is_reported(self):
        with self.assertRaises(archive.ArchiveError):
            archive.yaz0_decode(archive.yaz0_encode(b"x" * 100)[:40])

    def test_sarc_round_trip(self):
        files = [("info.json", b"{}"), ("image.dds", b"\x01" * 300), ("layout.json", b'{"a":1}'), ("中文.bin", b"z")]
        self.assertEqual(sorted(archive.sarc_read(archive.sarc_write(files))), sorted(files))


class Themes(unittest.TestCase):
    def test_build_new_theme(self):
        data = nxtheme.build("樱花", "我", "home", jpeg())
        theme = nxtheme.load(data)
        self.assertEqual(theme.container, "zip")
        self.assertEqual(theme.info, {"Version": 17, "ThemeName": "樱花", "Author": "我", "Target": "home", "LayoutInfo": ""})
        self.assertEqual(theme.background(), ("jpg", jpeg()))

    def test_wrong_size_background_is_refused(self):
        with self.assertRaises(ThemeError):
            nxtheme.build("x", "", "home", jpeg(1920, 1080))
        with self.assertRaises(ThemeError):
            nxtheme.build("x", "", "nowhere", jpeg())

    def test_replace_background_in_zip_keeps_the_rest(self):
        info = json.dumps({"Version": 15, "ThemeName": "旧", "Author": "a", "Target": "lock"}).encode()
        original = archive.zip_write([("info.json", info), ("image.dds", b"old"), ("layout.json", b"{}"),
                                      ("preview.png", b"p"), ("lock.png", b"icon")])
        theme = nxtheme.load(nxtheme.replace_background(original, jpeg()))
        names = sorted(n for n, _ in theme.files)
        self.assertEqual(names, ["image.jpg", "info.json", "layout.json", "lock.png"])   # 旧的 dds 和截图去掉了，否则安装器还用 dds
        self.assertEqual(theme.info["ThemeName"], "旧")
        self.assertEqual(theme.background(), ("jpg", jpeg()))

    def test_replace_background_keeps_legacy_format(self):
        info = json.dumps({"Version": 10, "ThemeName": "老", "Author": "a", "Target": "home"}).encode()
        original = archive.yaz0_encode(archive.sarc_write([("info.json", info), ("image.dds", b"old"), ("common.json", b"{}")]))
        replaced = nxtheme.replace_background(original, jpeg())
        self.assertTrue(archive.is_yaz0(replaced))
        theme = nxtheme.load(replaced)
        self.assertEqual(theme.container, "yaz0")
        self.assertEqual(sorted(n for n, _ in theme.files), ["common.json", "image.jpg", "info.json"])

    def test_target_names(self):
        self.assertEqual(nxtheme.target_label("ResidentMenu"), "主菜单")
        self.assertEqual(nxtheme.target_label("lock"), "锁屏")
        self.assertEqual(nxtheme.target_label("Psl.szs"), "玩家选择")

    def test_not_a_theme(self):
        with self.assertRaises(ThemeError):
            nxtheme.load(b"garbage")
        with self.assertRaises(ThemeError):
            nxtheme.load(archive.zip_write([("readme.txt", b"hi")]))


class Splash(unittest.TestCase):
    def test_layout_checks(self):
        good = package3()
        self.assertIsNone(splash.problem(good[:splash.HEADER_SIZE], len(good)))
        self.assertIn("大小", splash.problem(good[:splash.HEADER_SIZE], len(good) - 1))
        self.assertIn("不是", splash.problem(b"XXXX" + good[4:splash.HEADER_SIZE], len(good)))
        moved = package3(fusee_at=0x7A0000)
        self.assertIsNotNone(splash.problem(moved[:splash.HEADER_SIZE], len(moved)))
        overlap = package3(kips=[(0x3F0000, 0x20000)])          # kip 占到了开机画面的位置
        self.assertIn("占到", splash.problem(overlap[:splash.HEADER_SIZE], len(overlap)))

    def test_encode_matches_insert_splash_screen_layout(self):
        rgba = pattern(splash.WIDTH, splash.HEIGHT)
        region = splash.encode(rgba)
        self.assertEqual(len(region), splash.SIZE)
        # 竖屏第 0 行第 0 个像素 = 横屏右上角，按 BGRA 存
        r, g, b, a = pixel(rgba, splash.WIDTH, splash.WIDTH - 1, 0)
        self.assertEqual(region[:4], bytes((b, g, r, a)))
        # 每行 720 个像素后面补 48 个空的
        self.assertEqual(region[720 * 4:768 * 4], bytes(48 * 4))
        self.assertEqual(splash.decode(region), rgba)


class Hekate(unittest.TestCase):
    def setUp(self):
        self.sd = support.temp_dir(self, "beautify_hekate_")

    def ini(self, text: str, rel: str = hekate.MAIN_INI) -> None:
        write(self.sd, rel, text)

    def test_entries_and_config(self):
        self.ini("[config]\nautoboot=0\nbootwait=0\n\n{--- 说明 ---}\n[CFW (sysMMC)]\nfss0=atmosphere/package3\nicon=bootloader/res/icon_switch.bmp\n"
                 "#icon=bootloader/res/x.bmp\n[Stock]\nlogopath=bootloader/stock.bmp\n")
        self.ini("[Android]\npayload=bootloader/payloads/android.bin\n", f"{hekate.MORE_INI}/android.ini")
        found = hekate.entries(str(self.sd))
        self.assertEqual([(e.ini, e.name, e.icon, e.logopath, e.payload) for e in found], [
            (hekate.MAIN_INI, "CFW (sysMMC)", "bootloader/res/icon_switch.bmp", None, False),
            (hekate.MAIN_INI, "Stock", None, "bootloader/stock.bmp", False),
            (f"{hekate.MORE_INI}/android.ini", "Android", None, None, True)])
        self.assertIn("autoboot=0", hekate.logo_note(str(self.sd)))
        self.assertEqual([e.name for e in hekate.own_logos(str(self.sd))], ["Stock"])

    def test_logo_note(self):
        self.ini("[config]\nautoboot=1\nbootwait=3\n[A]\nlogopath=/bootloader/bootlogo.bmp\n")
        self.assertIsNone(hekate.logo_note(str(self.sd)))
        self.assertEqual(hekate.own_logos(str(self.sd)), [])            # 指向的就是全局那张，不算"用自己的"
        self.ini("[config]\nautoboot=1\nbootwait=0\n")
        self.assertIn("bootwait=0", hekate.logo_note(str(self.sd)))

    def test_current_icon_follows_nyx_order(self):
        self.ini("[A]\n[B]\nicon=bootloader/res/b.bmp\n[C]\n")
        write(self.sd, "bootloader/res/A_hue.bmp")
        write(self.sd, "bootloader/res/b.bmp")
        write(self.sd, "bootloader/res/icon_switch.bmp")
        sd, (a, b, c) = str(self.sd), hekate.entries(str(self.sd))
        self.assertEqual(hekate.current_icon(sd, a), ("bootloader/res/A_hue.bmp", False))
        self.assertEqual(hekate.current_icon(sd, b), ("bootloader/res/b.bmp", False))
        self.assertEqual(hekate.current_icon(sd, c), ("bootloader/res/icon_switch.bmp", True))

    def test_icon_plan(self):
        self.ini("[Own]\nicon=bootloader/res/own.bmp\n[S1]\nicon=bootloader/res/shared.bmp\n[S2]\nicon=bootloader/res/shared.bmp\n"
                 "[Hue]\nicon=bootloader/res/emu_hue.bmp\n[Plain]\n[Bad:Name]\n")
        for name in ("own", "shared", "emu_hue"):
            write(self.sd, f"bootloader/res/{name}.bmp")
        sd = str(self.sd)
        found = {e.name: e for e in hekate.entries(sd)}
        plan = lambda n: hekate.icon_plan(sd, found[n], list(found.values()))
        self.assertEqual(plan("Own"), {"write": "bootloader/res/own.bmp", "ini": None, "value": None, "why": ""})
        self.assertEqual(plan("Plain")["write"], "bootloader/res/Plain.bmp")
        self.assertIsNone(plan("Plain")["ini"])
        for name, own in (("S1", "nxtb_S1"), ("Hue", "nxtb_Hue"), ("Bad:Name", "nxtb_Bad_Name")):
            with self.subTest(name=name):
                self.assertEqual(plan(name)["write"], f"bootloader/res/{own}.bmp")
                self.assertEqual(plan(name)["ini"], hekate.MAIN_INI)
        self.assertIn("S2", plan("S1")["why"])

    def test_set_icon_keeps_the_rest_of_the_file(self):
        text = "[config]\r\nbootwait=3\r\n\r\n[A]\r\nfss0=x\r\nicon=old.bmp\r\n\r\n[B]\r\nfss0=y\r\n"
        self.assertEqual(hekate.set_icon(text, "A", "new.bmp"), text.replace("icon=old.bmp", "icon=new.bmp"))
        self.assertEqual(hekate.set_icon(text, "B", "b.bmp"), text.replace("[B]\r\n", "[B]\r\nicon=b.bmp\r\n"))
        with self.assertRaises(ValueError):
            hekate.set_icon(text, "C", "c.bmp")


def rgba_payload(w: int, h: int, seed: int = 0, alpha: int | None = 255) -> dict:
    return {"rgba": base64.b64encode(pattern(w, h, seed, alpha)).decode("ascii"), "w": w, "h": h}


class Replace(unittest.TestCase):
    """通过页面接口替换和撤销，卡是一个临时文件夹。"""

    def setUp(self):
        self.sd = support.temp_dir(self, "beautify_sd_")
        write(self.sd, splash.PATH, package3())
        write(self.sd, hekate.MAIN_INI, "[config]\nbootwait=3\n[CFW]\nicon=bootloader/res/cfw.bmp\n[Stock]\nicon=bootloader/res/cfw.bmp\n")
        write(self.sd, "bootloader/res/cfw.bmp", images.encode_bmp(pattern(4, 4), 4, 4))
        info = json.dumps({"Version": 17, "ThemeName": "老主题", "Author": "a", "Target": "home"}).encode()
        write(self.sd, "themes/old.nxtheme", archive.zip_write([("info.json", info), ("image.jpg", jpeg()), ("layout.json", b"{}")]))
        self.path = str(self.sd)

    def items(self) -> dict:
        data = api.overview(self.path)
        return {i["id"]: i for s in data["sections"] for i in s["items"]}

    def test_overview_lists_what_is_on_the_card(self):
        items = self.items()
        self.assertTrue(items[screens.SPLASH]["ok"])
        self.assertEqual(items[screens.BOOTLOGO]["tag"]["text"], "hekate 默认")
        self.assertIn(screens.ICON + f"{hekate.MAIN_INI}#CFW", items)
        theme = items[screens.THEME + "themes/old.nxtheme"]
        self.assertEqual((theme["title"], theme["tag"]["text"]), ("老主题", "主菜单"))
        self.assertIn(screens.NEW_THEME, items)
        self.assertTrue(api.thumb(self.path, screens.SPLASH)["src"].startswith("data:image/png;base64,"))
        self.assertTrue(api.thumb(self.path, screens.THEME + "themes/old.nxtheme")["src"].startswith("data:image/jpeg;base64,"))
        self.assertIn("empty", api.thumb(self.path, screens.BOOTLOGO))

    def test_card_without_atmosphere(self):
        os.remove(os.path.join(self.path, splash.PATH))
        item = self.items()[screens.SPLASH]
        self.assertFalse(item["ok"])
        self.assertIn("package3", item["reason"])
        self.assertIn("error", api.apply(self.path, screens.SPLASH, rgba_payload(splash.WIDTH, splash.HEIGHT)))

    def test_bootlogo_then_undo(self):
        result = api.apply(self.path, screens.BOOTLOGO, rgba_payload(hekate.LOGO_W, hekate.LOGO_H, seed=3))
        self.assertTrue(result["ok"], result)
        rgba, w, h = images.decode_bmp((self.sd / hekate.BOOTLOGO).read_bytes())
        self.assertEqual((w, h), (720, 1280))                                # 存成竖屏
        self.assertEqual(images.rotate_cw(rgba, w, h)[0], pattern(hekate.LOGO_W, hekate.LOGO_H, seed=3))
        self.assertEqual(self.items()[screens.BOOTLOGO]["tag"]["text"], "自定义")
        records = api.history(self.path)
        self.assertEqual(records[0]["files"], [hekate.BOOTLOGO])
        self.assertTrue(api.undo(self.path, records[0]["id"])["ok"])
        self.assertFalse((self.sd / hekate.BOOTLOGO).exists())               # 原来没有，撤销就是删掉
        self.assertEqual(api.history(self.path), [])

    def test_splash_write_remember_and_reapply_after_swap(self):
        before = (self.sd / splash.PATH).read_bytes()
        self.assertTrue(api.apply(self.path, screens.SPLASH, rgba_payload(splash.WIDTH, splash.HEIGHT, seed=5))["ok"])
        after = (self.sd / splash.PATH).read_bytes()
        self.assertEqual(after[:splash.OFFSET], before[:splash.OFFSET])       # 只动了开机画面那一段
        self.assertEqual(after[splash.FUSEE_OFFSET:], before[splash.FUSEE_OFFSET:])
        self.assertEqual(splash.decode(after[splash.OFFSET:splash.FUSEE_OFFSET]), pattern(splash.WIDTH, splash.HEIGHT, seed=5))
        self.assertEqual(self.items()[screens.SPLASH]["tag"]["text"], "已替换")

        write(self.sd, splash.PATH, package3())                              # 换包：新的 package3 盖掉了
        item = self.items()[screens.SPLASH]
        self.assertTrue(item.get("reverted"))
        self.assertTrue(api.reapply_splash(self.path)["ok"])
        self.assertEqual((self.sd / splash.PATH).read_bytes(), after)
        self.assertFalse(self.items()[screens.SPLASH].get("reverted"))

    def test_undo_asks_when_file_changed_since(self):
        api.apply(self.path, screens.NYX_BG, rgba_payload(hekate.BG_W, hekate.BG_H))
        record = api.history(self.path)[0]
        write(self.sd, hekate.BACKGROUND, b"changed by someone else")
        self.assertEqual(api.undo(self.path, record["id"]), {"changed": [hekate.BACKGROUND]})
        self.assertTrue((self.sd / hekate.BACKGROUND).exists())
        self.assertTrue(api.undo(self.path, record["id"], True)["ok"])
        self.assertFalse((self.sd / hekate.BACKGROUND).exists())

    def test_shared_icon_gets_its_own_file_and_undo_restores_ini(self):
        ini_before = (self.sd / hekate.MAIN_INI).read_bytes()
        icon_before = (self.sd / "bootloader/res/cfw.bmp").read_bytes()
        result = api.apply(self.path, screens.ICON + f"{hekate.MAIN_INI}#CFW", rgba_payload(192, 192, alpha=None))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.sd / "bootloader/res/cfw.bmp").read_bytes(), icon_before)   # Stock 还在用，不能动
        own = self.sd / "bootloader/res/nxtb_CFW.bmp"
        self.assertEqual(images.decode_bmp(own.read_bytes()), (pattern(192, 192, alpha=None), 192, 192))   # 图标保留透明度
        self.assertIn("[CFW]\nicon=bootloader/res/nxtb_CFW.bmp\n", (self.sd / hekate.MAIN_INI).read_text("utf-8"))
        api.undo(self.path, result["record"]["id"])
        self.assertEqual((self.sd / hekate.MAIN_INI).read_bytes(), ini_before)
        self.assertFalse(own.exists())

    def test_new_theme_and_replace_background(self):
        payload = {"jpeg": base64.b64encode(jpeg()).decode(), "name": "我的/主题", "author": "lili", "target": "lock"}
        self.assertTrue(api.apply(self.path, screens.NEW_THEME, payload)["ok"])
        self.assertTrue(api.apply(self.path, screens.NEW_THEME, payload)["ok"])
        made = sorted(p.name for p in (self.sd / "themes").iterdir())
        self.assertEqual(made, ["old.nxtheme", "我的_主题 (2).nxtheme", "我的_主题.nxtheme"])
        self.assertEqual(nxtheme.load((self.sd / "themes/我的_主题.nxtheme").read_bytes()).target, "lock")
        self.assertEqual(api.options()["author"], "lili")

        result = api.apply(self.path, screens.THEME + "themes/old.nxtheme", {"jpeg": base64.b64encode(jpeg()).decode()})
        self.assertTrue(result["ok"], result)
        theme = nxtheme.load((self.sd / "themes/old.nxtheme").read_bytes())
        self.assertIsNotNone(theme.find("layout.json"))

    def test_bad_input_is_refused(self):
        self.assertIn("error", api.apply(self.path, screens.NYX_BG, rgba_payload(100, 100)))
        self.assertIn("error", api.apply(self.path, screens.NYX_BG, {"rgba": "not base64!!", "w": 1280, "h": 720}))
        self.assertIn("error", api.apply(self.path, "nintendo_logo", {}))
        self.assertIn("error", api.apply(self.path, screens.THEME + "themes/old.nxtheme", {"jpeg": base64.b64encode(jpeg(800, 600)).decode()}))
        self.assertEqual(api.history(self.path), [])                         # 没写成的不留记录

    def test_paths_cannot_leave_the_card(self):
        with self.assertRaises(ValueError):
            history.inside(self.path, "../outside.bmp")
        write(self.sd, hekate.MAIN_INI, "[Evil]\nicon=../../evil.bmp\n")
        result = api.apply(self.path, screens.ICON + f"{hekate.MAIN_INI}#Evil", rgba_payload(192, 192))
        self.assertIn("error", result)


if __name__ == "__main__":
    unittest.main()
