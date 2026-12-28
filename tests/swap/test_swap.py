"""换包：每一项保留还是清除、不是存储卡时只动大气层文件夹、防电脑硬盘、真正执行一次清理和装包、快照恢复、
下载失败后重试不再下载、空卡装包的说法。

存储卡用临时文件夹假扮（环境变量 NXTOOLBOX_FAKE_SD），不碰真实的卡。
"""

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import threading
import unittest
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402
from support import write  # noqa: E402

api = support.load_tool("swap")
from nxsdk import archive, tidy  # noqa: E402
from core import card, emu, extras, firmware, plan, rules, run, snapshots, source  # noqa: E402  （要在加载工具之后，core 才是换包的）
from core.plan import F_COPY, F_DOWNLOAD, S_DOWNLOAD, S_INSTALL, S_VERIFY  # noqa: E402

KEEP, DEL = True, False


def nsp(names: list[str]) -> bytes:
    """一个只有目录的 nsp（PFS0）。带 .tik 的算正版游戏。"""
    table = b"".join(n.encode() + b"\0" for n in names)
    head = b"PFS0" + struct.pack("<III", len(names), len(table), 0)
    entries, offset = b"", 0
    for name in names:
        entries += struct.pack("<QQII", 0, 0, offset, 0)
        offset += len(name) + 1
    return head + entries + table


MOD_ID, PCH_ID = "1EC9082CB52ECAF561EE45BC00FF318E9912232B", "AABBCCDDEEFF00112233445566778899"
ES_ID, PACK_ID = "C70E4A0C8B0F27C50E9D10F7A6A3E1F4", "D1D2D3D4D5D6D7D8D9DADBDCDDDEDFE0"


def build_card(root: Path) -> None:
    files = {
        "atmosphere/package3": b"PK31" + bytes(60),
        "atmosphere/whitelist.txt": "switch/MyTool\n",
        "atmosphere/blacklist.txt": "config/sys-clk\n",
        "atmosphere/contents/0100F2C0115B6000/cheats/0123456789ABCDEF.txt": "[60fps]\n04000000 0 0",
        "atmosphere/contents/0100F2C0115B6000/cheats/toggles.txt": "[60fps]\ntrue",
        "atmosphere/contents/0100CCCC00000000/cheats/toggles.txt": "[60fps]\ntrue",
        "atmosphere/contents/0100CCCC00000000/cheats/readme.txt": "read me",
        "atmosphere/contents/0100CCCC00000000/romfs_metadata.bin": "cache",
        "atmosphere/contents/0100DDDD00000000/romfs.bin": "romfs",
        "atmosphere/contents/0100EEEE00000000/mitm.lst": "set",
        "atmosphere/contents/0100EEEE00000000/exefs/main": "nso",
        f"atmosphere/nro_patches/Smash 60fps/{MOD_ID}.ips": b"PATCH\0\0\0EOF",
        "atmosphere/saves/sysmmc/user/account/0100F2C0115B6000/save.bin": "save",
        "atmosphere/hosts/emummc.txt": "127.0.0.1 *nintendo*",
        "atmosphere/erpt_reports/report.log": "x",
        "atmosphere/contents/420000000007E51A/exefs.nsp": "black",
        "atmosphere/contents/0100BBBB00000000/exefs.nsp": "old module",
        f"atmosphere/exefs_patches/塞尔达传说 王国之泪 画质/{MOD_ID}.ips": b"PATCH\0\0\0EOF",
        "atmosphere/exefs_patches/TOTK 60fps/1.2.1.pchtxt": f"@nsobid-{PCH_ID}\n# Zelda TotK 1.2.1 60fps\n@enabled\n",
        f"atmosphere/exefs_patches/es_patches/{ES_ID}.ips": b"PATCHsigEOF",
        f"atmosphere/exefs_patches/MyPack sig/{PACK_ID}.ips": b"IPS32sigEEOF",
        "atmosphere/exefs_patches/empty_mod/log.txt": "log",
        "atmosphere/exefs_patches/fake/0123456789ABCDEF.ips": "not an ips",
        "bootloader/hekate_ipl.ini": "[config]",
        "bootloader/ini/android.ini": "[Android]\npayload=switchroot/android/coreboot.rom\n",
        "bootloader/ini/other.ini": "[Other]\npayload=bootloader/payloads/x.bin\n",
        "switchroot/android/boot.img": "img",
        "config/JKSV/config.ini": "cfg",
        "switch/JKSV/JKSV.nro": "nro",
        "JKSV/Zelda/save.zip": "save",
        "switch/DBI/DBI.nro": "nro",
        "switch/ppsspp/PPSSPP.nro": "nro",
        "switch/GBAStation.nro": "nro",
        "roms/gba/pokemon.gba": "rom",
        "switch/MyTool/MyTool.nro": "nro",
        "config/sys-clk/config.ini": "cfg",
        "config/ftpsrv/config.ini": "cfg",
        "emuMMC/RAW1/raw_based": b"\0\0\0\0",
        "Nintendo/Contents/registered/a.nca": "nca",
        "switch/prod.keys": "keys",
        "switch/prod_emummc.keys": "keys",
        "games/Zelda.xci": "xci",
        "games/readme.txt": "readme",
        "Mario.nsp": nsp(["a.nca", "abc.tik", "abc.cert"]),
        "front.nsp": nsp(["control.nca", "program.nca"]),
        "Videos/clip.mp4": "video",
        "新建文件夹/config/ultrahand/sounds/enter.wav": "wav",
        "新建文件夹/atmosphere/sound.mp3": "mp3",
        "Music/Switch/song.mp3": "mp3",
        "ceshi/notes.txt": "notes",
        "System Volume Information/IndexerVolumeGuid": "x",
    }
    for rel, data in files.items():
        write(root, rel, data)
    (root / "atmosphere/contents/0100AAAA00000000/romfs").mkdir(parents=True)     # 只有空文件夹的 MOD
    (root / "emptyfolder").mkdir()


# 存储卡上，没装新包时：每一项应该怎样
EXPECTED = {
    "atmosphere/package3": DEL,                                        # 其余一律清除
    "atmosphere/whitelist.txt": KEEP,                                  # 名单文件本身留着
    "atmosphere/contents/0100F2C0115B6000": KEEP,                      # 金手指
    "atmosphere/contents/0100CCCC00000000": DEL,                       # 只有开关记录、说明和缓存，没有金手指
    "atmosphere/contents/0100DDDD00000000": KEEP,                      # romfs.bin 也是 MOD
    "atmosphere/contents/0100EEEE00000000": DEL,                       # 有 mitm.lst 的是系统模块
    "atmosphere/nro_patches/smash 60fps": KEEP,
    "atmosphere/saves": KEEP,                                          # 大气层转存到卡上的游戏存档
    "atmosphere/hosts": KEEP,
    "atmosphere/erpt_reports": DEL,
    "atmosphere/contents/420000000007E51A": DEL,                       # 黑名单
    "atmosphere/contents/0100BBBB00000000": DEL,                       # 旧的系统模块
    "atmosphere/contents/0100AAAA00000000": DEL,                       # 只有空文件夹，没有 MOD
    "atmosphere/exefs_patches/塞尔达传说 王国之泪 画质": KEEP,          # 有 ips 补丁，名字随便起
    "atmosphere/exefs_patches/totk 60fps": KEEP,                       # 只有 pchtxt 也算
    "atmosphere/exefs_patches/es_patches": DEL,                        # 签名补丁
    "atmosphere/exefs_patches/mypack sig": KEEP,                       # 认不出来的按 MOD 留（见下面的测试）
    "atmosphere/exefs_patches/empty_mod": DEL,                         # 只有日志
    "atmosphere/exefs_patches/fake": DEL,                              # 文件名像，内容不是 IPS
    "bootloader/hekate_ipl.ini": DEL,
    "bootloader/ini/android.ini": KEEP,                                # 有 switchroot 的安卓启动项
    "bootloader/ini/other.ini": DEL,                                   # 不是安卓和 Linux 的启动项
    "switchroot": KEEP,
    "config/JKSV": KEEP, "switch/JKSV": KEEP, "JKSV": KEEP,            # 有存档，存档工具留着
    "switch/DBI": DEL,
    "switch/ppsspp": DEL,                                              # 没有 PSP 的游戏
    "switch/GBAStation.nro": KEEP,                                     # 有 gba 游戏
    "roms": KEEP,
    "switch/MyTool": KEEP,                                             # 卡上的白名单
    "config/sys-clk": DEL,                                             # 卡上的黑名单
    "config/ftpsrv": DEL,                                              # 用它的插件不在了
    "emuMMC": KEEP, "Nintendo": KEEP,
    "switch/prod.keys": KEEP, "switch/prod_emummc.keys": KEEP,
    "games/Zelda.xci": KEEP, "games/readme.txt": DEL,                  # 普通文件夹里的游戏留下，别的清
    "Mario.nsp": KEEP,                                                 # 带门票的 nsp 是游戏
    "front.nsp": DEL,                                                  # 不带门票的是插件前端
    "Videos/clip.mp4": KEEP,
    "新建文件夹/config/ultrahand/sounds/enter.wav": DEL,               # 套了一层文件夹的插件文件，按里面的路径认，不当影音留
    "新建文件夹/atmosphere/sound.mp3": DEL,
    "Music/Switch/song.mp3": KEEP,                                     # 自己起名叫 Switch 的音乐文件夹照样留
    "ceshi": DEL,
    "emptyfolder": DEL,
}


def wait(timeout: float = 60) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = api.progress()
        if not state.get("running"):
            return state
        time.sleep(0.1)
    raise TimeoutError("任务没有结束")


def rules_listing(files: list[str]):
    return source.Listing("local", "x.zip", files=files)


class CardTest(unittest.TestCase):
    """假扮成存储卡的文件夹。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="nxswap_card_"))
        build_card(self.root)
        os.environ[card.FAKE_SD_ENV] = str(self.root)
        api._save(groups={}, user={}, patch_ids=[])
        api.use_source("none")
        self.card = str(self.root)

    def tearDown(self):
        os.environ.pop(card.FAKE_SD_ENV, None)
        shutil.rmtree(self.root, ignore_errors=True)

    def verdict(self, path: str) -> bool:
        return api._rules(self.card).evaluate(rules.norm(path)).keep

    def nodes(self) -> dict[str, bool]:
        return {n.path.replace("\\", "/"): n.verdict.keep for n in rules.scan(self.card, api._rules(self.card))}


class RulesOnCardTest(CardTest):
    def test_every_item(self):
        for path, keep in EXPECTED.items():
            with self.subTest(path=path):
                self.assertEqual(self.verdict(path), keep)

    def test_system_patches_found_by_build_id(self):
        """文件夹改了名的系统补丁：新整合包里有同一个 Build ID（哪个文件夹都行），或者以前读过的包里见过。"""
        folder = rules.norm("atmosphere/exefs_patches/MyPack sig")
        by_package = rules.RuleSet({}, {}, [], [], [f"atmosphere/exefs_patches/sigpatch/{PACK_ID[:24]}0000.ips"], root=self.card)
        self.assertFalse(by_package.evaluate(folder).keep)
        self.assertEqual(by_package.evaluate(folder).why, "syspatch")
        learned = rules.RuleSet({}, {}, [], [], None, root=self.card, known_patch_ids={PACK_ID[:16].lower()})
        self.assertFalse(learned.evaluate(folder).keep)
        self.assertTrue(learned.evaluate(rules.norm("atmosphere/exefs_patches/塞尔达传说 王国之泪 画质")).keep)

    def test_store_apps_kept(self):
        """在 Switch 软件商店里装的软件：按商店的记录留着（软件自己的文件夹整个留），可以整组关掉；黑名单照样优先；
        新整合包里也带了的软件不算，由整合包装新的。"""
        store = "switch/appstore/.get/packages"
        write(self.root, f"{store}/DBI/manifest.install", "U: /switch/DBI/DBI.nro\n")
        write(self.root, f"{store}/DBI/info.json", '{"version":"898"}')
        write(self.root, "switch/DBI/DBI.nro", "nro")
        write(self.root, "switch/DBI/dbi.config", "cfg")
        write(self.root, f"{store}/QuickNTP/manifest.install", "U: /switch/.overlays/QuickNTP.ovl\nU: /atmosphere/contents/0100000000000F00/flags/boot2.flag\n")
        write(self.root, "switch/.overlays/QuickNTP.ovl", "ovl")
        write(self.root, "switch/.overlays/Other.ovl", "ovl")
        write(self.root, f"{store}/OldSalty/manifest.install", "U: SaltySD/saltynx_core.elf\nU: /atmosphere/kips/old.kip\nU: /config/old-salty/a.ini\n")
        write(self.root, "SaltySD/saltynx_core.elf", "old")
        write(self.root, "atmosphere/kips/old.kip", "old")
        write(self.root, "config/old-salty/a.ini", "cfg")
        write(self.root, f"{store}/Bad/manifest.install", "U: /switch/Bad.nro\n")
        write(self.root, "switch/Bad.nro", "nro")
        write(self.root, "atmosphere/blacklist.txt", "switch/Bad.nro\n")
        rs = rules.RuleSet({}, {}, [], [], None, root=self.card)
        for path in ("switch/DBI/DBI.nro", "switch/DBI/dbi.config", f"{store}/DBI", "switch/.overlays/QuickNTP.ovl"):
            with self.subTest(path=path):
                self.assertEqual((rs.evaluate(rules.norm(path)).keep, rs.group_of(rules.norm(path))), (True, "apps"))
        self.assertFalse(rs.evaluate(rules.norm("switch/.overlays/Other.ovl")).keep, "商店没记的照规则清")
        self.assertEqual(rs.group_of(rules.norm("config/old-salty/a.ini")), "apps")
        for path in ("SaltySD/saltynx_core.elf", "atmosphere/kips/old.kip"):
            self.assertNotEqual(rs.group_of(rules.norm(path)), "apps", "系统模块、kip、SaltySD 不因为商店记过就留，照原来的规则")
        self.assertFalse(self.verdict("switch/Bad.nro"), "黑名单优先")
        off = rules.RuleSet({"apps": False}, {}, [], [], None, root=self.card)
        self.assertFalse(off.evaluate(rules.norm("switch/DBI/DBI.nro")).keep, "整组关掉就清")
        shipped = rules.RuleSet({}, {}, [], [], [f"{store}/DBI/manifest.install", "switch/DBI/DBI.nro"], root=self.card)
        self.assertFalse(shipped.evaluate(rules.norm("switch/DBI/dbi.config")).keep, "整合包带了 DBI：按整合包来")
        self.assertIn("商店装的软件", [g["name"] for g in api.plan(self.card)["groups"]])
        # 商店里有新版本的标出来（版本从在线菜单带的 repo.json 读）
        rs.store_latest = extras.store_versions({"switch/.packages/more/dlm/repo.json": '{"packages": [{"name": "DBI", "version": "899"}]}'})
        self.assertEqual(plan._hint(self.card, "switch/DBI", rs), "DBI · 商店里有新版本 899（装的是 898）")
        rs.store_latest = {"DBI": "898"}
        self.assertEqual(plan._hint(self.card, "switch/DBI", rs), "DBI 898")
        self.assertEqual(plan._hint(self.card, "switch/.overlays/QuickNTP.ovl", rs), "QuickNTP", "没有版本记录只写名字")

    def build_copy(self) -> None:
        """用户文件夹里既有游戏，又有一份拷进去的旧整合包。"""
        write(self.root, "11/Stardew [0100E65002BB8800].nsp", nsp(["a.nca", "a.tik"]))
        write(self.root, "11/Dont Starve.xci", "xci")
        write(self.root, "11/readme.txt", "r")
        write(self.root, "11/atmosphere/package3", "p")
        write(self.root, "11/atmosphere/contents/420000000007E51A/exefs.nsp", nsp(["main", "main.npdm"]))
        write(self.root, "11/atmosphere/contents/420000000007E51A/flags/boot2.flag", "")
        write(self.root, "11/switch/DBI/DBI.nro", "nro")
        write(self.root, "11/switch/tool/click.wav", "wav")
        write(self.root, "11/switch/tool/x.nds", "rom")
        write(self.root, "11/switch/fwd.nsp", nsp(["main", "main.npdm"]))

    def test_copied_switch_folder_judged_like_root(self):
        self.build_copy()
        write(self.root, "11/switch/ppsspp/PSP/GAME/a.iso", "iso")
        write(self.root, "只有插件/Switch/tool/tool.nro", "nro")
        write(self.root, "只有插件/Switch/tool/click.wav", "wav")
        write(self.root, "视频/Switch/实况/a.mp4", "mp4")
        for path, keep in {
            "11/switch/tool/click.wav": DEL, "11/switch/tool/x.nds": DEL,
            "11/switch/ppsspp/PSP/GAME/a.iso": KEEP,              # 白名单里的模拟器，游戏照留
            "只有插件/Switch/tool/click.wav": DEL,                 # 旁边没有 atmosphere，里面有 .nro 也算
            "视频/Switch/实况/a.mp4": KEEP,                        # 自己起名叫 Switch 的文件夹
            "11/Dont Starve.xci": KEEP, "11/Stardew [0100E65002BB8800].nsp": KEEP,
        }.items():
            with self.subTest(path=path):
                self.assertEqual(self.verdict(path), keep)

    def clean(self) -> None:
        self.assertTrue(api.start(self.card).get("ok"))
        self.assertIsNone(wait()["error"])

    def test_clean_leaves_no_empty_folders(self):
        self.build_copy()
        write(self.root, "手动/留着/a.txt", "a")
        api._save(user={"手动/留着": "keep", "手动/留着/a.txt": "del"})
        self.clean()
        left = sorted(p.relative_to(self.root).as_posix() for p in (self.root / "11").rglob("*"))
        self.assertEqual(left, ["11/Dont Starve.xci", "11/Stardew [0100E65002BB8800].nsp"])
        self.assertTrue((self.root / "手动/留着").is_dir(), "手动保留的文件夹空了也不删")
        self.assertTrue((self.root / "emuMMC/RAW1/raw_based").is_file())

    def test_clean_removes_shells_left_by_old_version(self):
        """以前的版本清完留下的空文件夹，再清一次就没了。"""
        write(self.root, "11/Dont Starve.xci", "xci")
        (self.root / "11/atmosphere/contents/420000000007E51A").mkdir(parents=True)
        (self.root / "11/switch").mkdir()
        self.clean()
        self.assertEqual([p.name for p in (self.root / "11").iterdir()], ["Dont Starve.xci"])

    def test_blacklisted_patch_folder_keeps_game_mods(self):
        """整合包和卡上的旧名单常把整个 exefs_patches 拉黑：系统补丁照清，游戏 MOD 照留。"""
        write(self.root, "atmosphere/blacklist.txt", "atmosphere/exefs_patches\natmosphere/nro_patches\n")
        self.assertTrue(self.verdict("atmosphere/exefs_patches/塞尔达传说 王国之泪 画质"))
        self.assertTrue(self.verdict("atmosphere/exefs_patches/TOTK 60fps"))
        self.assertTrue(self.verdict("atmosphere/nro_patches/Smash 60fps"))
        self.assertFalse(self.verdict("atmosphere/exefs_patches/es_patches"))
        self.assertFalse(self.verdict("atmosphere/exefs_patches/fake"))
        nodes = self.nodes()
        self.assertNotIn("atmosphere/exefs_patches", nodes, "要往里走，不能整个当一项清掉")
        self.assertTrue(nodes["atmosphere/exefs_patches/塞尔达传说 王国之泪 画质"])
        self.assertFalse(nodes["atmosphere/exefs_patches/es_patches"])

    def test_patch_hint_and_learning(self):
        items = {i["path"].replace("\\", "/"): i for g in api.plan(self.card)["groups"] for i in g["items"]}
        self.assertEqual(items["atmosphere/exefs_patches/TOTK 60fps"]["hint"], "Zelda TotK 1.2.1 60fps · 1 个补丁")
        self.assertEqual(items["atmosphere/exefs_patches/塞尔达传说 王国之泪 画质"]["hint"], "1 个补丁")
        api._listing = rules_listing([f"atmosphere/exefs_patches/es_patches/{PACK_ID}.ips"])
        try:
            api._learn_patches()
            self.assertIn(PACK_ID[:16].lower(), api._settings()["patch_ids"])
            self.assertNotIn("patch_ids", api.options())
        finally:
            api._listing = None
            api._save(patch_ids=[])

    def test_scan_matches_and_skips_windows_folders(self):
        nodes = self.nodes()
        self.assertFalse(any(p.lower().startswith("system volume information") for p in nodes))
        for path, keep in EXPECTED.items():
            if path in nodes:
                with self.subTest(path=path):
                    self.assertEqual(nodes[path], keep)
        self.assertIn("games/Zelda.xci", nodes, "放着游戏的普通文件夹要往里走，不能整个清掉")
        self.assertFalse([p for p, keep in nodes.items() if p.startswith("新建文件夹") and keep], "套了一层的插件文件不留")
        self.assertTrue(nodes.get("Music/Switch/song.mp3"))

    def test_ports_emulators_and_rom_folders(self):
        """移植游戏按里面的文件认，热门模拟器按名单，自己建的 ROM 文件夹整个留；认不出来的单独列出来，默认清除。"""
        cases = {
            # 移植游戏的七种特征
            "switch/papers_please/libmain.so": ("ports", KEEP, "switch/papers_please", "so"),
            "switch/shh-nx/game_root/default.xex": ("ports", KEEP, "switch/shh-nx", "console"),
            "switch/quake/id1/pak0.pak": ("ports", KEEP, "switch/quake", "engine"),
            "switch/tune/a/1.ogg": ("ports", KEEP, "switch/tune", "music"),
            "switch/tetris/assets/a.png": ("ports", KEEP, "switch/tetris", "layout"),
            "switch/touhou/touhou9/th09.dat": ("ports", KEEP, "switch/touhou", "data"),
            "switch/daytona/daytona.zip": ("ports", KEEP, "switch/daytona", "big"),
            "switch/Shh_NX.nro": ("ports", KEEP, "switch/shh_nx.nro", "companion"),       # 程序放在文件夹外面
            # 工具：只有程序和设置，或者在工具名单里
            "switch/oldtool/oldtool.nro": ("unknown", DEL, "switch/oldtool", "unknown"),
            "switch/tiny.nro": ("unknown", DEL, "switch/tiny.nro", "unknown"),
            "switch/tinfoil/db.dat": ("rest", DEL, "switch/tinfoil", "default"),
            "switch/DBI/DBI.nro": ("rest", DEL, "switch/DBI", "default"),
            "switch/logs-only/logs/big.dat": ("unknown", DEL, "switch/logs-only", "unknown"),
            # 热门模拟器
            "switch/pfbneo/roms/kof97.zip": ("emus", KEEP, "switch/pfbneo", "white"),
            "switch/Vita3K/Vita3K.nro": ("emus", KEEP, "switch/Vita3K", "white"),
            "vita/ux0/app/PCSE00001/eboot.bin": ("emus", KEEP, "vita", "white"),
            "switch/java/game.jar": ("emus", KEEP, "switch/java", "white"),
            "switch/J2me-nx.nro": ("emus", KEEP, "switch/J2me-nx.nro", "white"),
            "switch/ppsspp-nx/PSP/SAVEDATA/a/b.bin": ("emus", KEEP, "switch/ppsspp-nx", "white"),
            "switch/yokoi/yokoi.nro": ("rest", DEL, "switch/yokoi", "unused"),              # 模拟器里没有游戏
            "kirikiri/fate/data.xp3": ("emus", KEEP, "kirikiri", "white"),
            "switch/Kirikiroid2.nro": ("emus", KEEP, "switch/Kirikiroid2.nro", "white"),    # 数据在卡根目录，程序跟着留
            "switch/Checkpoint/saves/Zelda/a.bin": ("saves", KEEP, "switch/Checkpoint", "white"),
            # 自己建的 ROM 文件夹
            "PS1/ff7/ff7.cue": ("emus", KEEP, "PS1", "romdir"),
            "街机/kof97.zip": ("emus", KEEP, "街机", "romdir"),
            "disc.cue": ("emus", KEEP, "disc.cue", "white"),
            "disc.bin": ("emus", KEEP, "disc.bin", "white"),
            "payload.bin": ("rest", DEL, "payload.bin", "default"),
        }
        big = {"switch/touhou/touhou9/th09.dat": 200_000, "switch/daytona/daytona.zip": 21_000_000, "switch/logs-only/logs/big.dat": 200_000,
               "switch/tinfoil/db.dat": 200_000}
        for rel in cases:
            write(self.root, rel, bytes(big.get(rel, 100)))
        for rel in ("switch/tune/a/2.ogg", "switch/tune/a/3.ogg", "switch/tetris/save/s.json", "switch/papers_please/pp_nx.nro",
                    "switch/oldtool/config.ini", "PS1/ff7/ff7.bin", "PS1/ff7/ff7.sav", "PS1/cover.png"):
            write(self.root, rel, bytes(100))
        rs, nodes = api._rules(self.card), self.nodes()
        for group, keep, entry, why in cases.values():
            with self.subTest(entry=entry):
                verdict = rs.evaluate(rules.norm(entry))
                self.assertEqual((verdict.group, verdict.keep, verdict.why), (group, keep, why))
                self.assertEqual(nodes.get(entry, {n.lower(): k for n, k in nodes.items()}.get(entry.lower())), keep)
        # 认不出来的在页面上单独一类，勾上就留
        view = api.plan(self.card)
        shown = {g["id"]: g for g in view["groups"]}
        self.assertEqual(shown["unknown"]["checked"], "false")
        self.assertIn("switch/tiny.nro", [i["path"] for i in shown["unknown"]["items"]])
        api.set_rules(self.card, ["switch/tiny.nro"], True)
        self.assertTrue(self.verdict("switch/tiny.nro"))
        api.set_group("ports", False, self.card)
        self.assertFalse(self.verdict("switch/quake"))
        # 新整合包也带的文件不算游戏数据：旧版本照样清掉
        packed = rules.RuleSet({}, {}, [], [], ["switch/quake/id1/pak0.pak"], root=self.card)
        self.assertFalse(packed.evaluate("switch/quake").keep)

    def test_rom_folder_with_other_things(self):
        """ROM 文件夹里拷进去的整合包照样清，安装包和影音归自己的类别，关掉"模拟器"不会连带删掉。"""
        for rel in ("掌机/a.gba", "掌机/a.sav", "掌机/说明.txt", "掌机/atmosphere/package3", "掌机/switch/tool/tool.nro",
                    "掌机/switch/gta/libmain.so", "掌机/dl/Zelda.xci", "掌机/电影/m.mp4"):
            write(self.root, rel, bytes(100))
        want = {"掌机/a.gba": KEEP, "掌机/a.sav": KEEP, "掌机/说明.txt": KEEP, "掌机/atmosphere": DEL, "掌机/switch/tool": DEL,
                "掌机/switch/gta": KEEP, "掌机/dl/Zelda.xci": KEEP, "掌机/电影/m.mp4": KEEP}
        nodes = self.nodes()
        self.assertEqual({p: nodes.get(p) for p in want}, want)
        api.set_group("emus", False, self.card)
        nodes = self.nodes()
        self.assertEqual([p for p in want if nodes.get(p)], ["掌机/switch/gta", "掌机/dl/Zelda.xci", "掌机/电影/m.mp4"])

    def test_app_name_icon_and_size(self):
        icon = b"\xff\xd8\xff" + bytes(20)
        nacp = bytearray(0x4000)
        nacp[14 * 0x300:14 * 0x300 + 6] = "游戏".encode()
        nacp[0:4] = b"Game"
        nacp[0x3060:0x3065] = b"1.2.3"
        head = bytes(0x10) + b"NRO0" + bytes(4) + struct.pack("<I", 0x40) + bytes(0x24)
        assets = b"ASET" + bytes(4) + struct.pack("<6Q", 0x38, len(icon), 0x38 + len(icon), len(nacp), 0, 0)
        write(self.root, "switch/tiny/tiny.nro", head + assets + icon + bytes(nacp))
        write(self.root, "switch/bad.nro", head)
        item = next(i for g in api.plan(self.card)["groups"] if g["id"] == "unknown" for i in g["items"] if i["path"] == "switch/tiny")
        self.assertEqual((item["hint"], item["app"]), ("游戏 1.2.3 · 17 KB", True))
        self.assertTrue(api.app_icon(self.card, "switch/tiny").startswith("data:image/jpeg;base64,"))
        self.assertEqual(api.app_icon(self.card, "switch/bad.nro"), "")
        with self.assertRaises(OSError):
            api.app_icon(self.card, "../../x.nro")

    def test_plan(self):
        plan = api.plan(self.card)
        self.assertTrue(plan["card_mode"])
        ids = [g["id"] for g in plan["groups"]]
        for gid in ("emu", "keys", "saves", "cheats", "games", "emus", "media", "linux", "black", "rest"):
            self.assertIn(gid, ids)
        deletes = sum(n.files for n in rules.scan(self.card, api._rules(self.card)) if not n.verdict.keep)
        self.assertEqual(plan["totals"]["delete"], deletes)
        self.assertGreater(deletes, 0)

    def test_jksv_with_only_log_is_not_a_save(self):
        shutil.rmtree(self.root / "JKSV")
        write(self.root, "JKSV/log.txt", "log")
        (self.root / "JKSV/_TRASH_").mkdir(parents=True)
        (self.root / "JKSV/Zelda").mkdir()                             # 空的游戏文件夹也不算
        for path in ("JKSV", "switch/JKSV", "config/JKSV"):
            with self.subTest(path=path):
                self.assertEqual(self.verdict(path), DEL)
        write(self.root, "JKSV/Zelda/2026-11-15/save.bin", "save")
        self.assertEqual(self.verdict("JKSV"), KEEP)

    # (说明, 先删掉的, 再放上的文件（None = 空文件夹, b"" = 0 字节文件）, 期望)
    SMART = [
        ("JKSV 只有根目录配置和游戏文件夹里的日志", ["JKSV"],
         {"JKSV/config.json": "{}", "JKSV/Zelda/log.txt": "log"}, {"JKSV": DEL, "switch/JKSV": DEL}),
        ("JKSV 的存档是 0 字节", ["JKSV"], {"JKSV/Zelda/backup.zip": b""}, {"JKSV": DEL}),
        ("JKSV 文件夹形式的备份", ["JKSV"], {"JKSV/Zelda/2026-11-15/save.bin": "s"}, {"JKSV": KEEP, "config/JKSV": KEEP}),
        ("emuiibo 只有配置", [], {"emuiibo/config.json": "{}"}, {"emuiibo": DEL}),
        ("emuiibo 有虚拟 Amiibo", [], {"emuiibo/amiibo/Mario/amiibo.json": "{}"}, {"emuiibo": KEEP}),
        ("ROM 文件夹只有说明和空文件夹", ["roms"], {"roms/readme.txt": "r", "roms/gba": None}, {"roms": DEL}),
        ("ROM 是压缩包", ["roms"], {"roms/gba/pokemon.zip": "z"}, {"roms": KEEP}),
        ("ROM 文件夹只剩存档", ["roms"], {"roms/gba/pokemon.sav": "s"}, {"roms": KEEP}),
        ("ONS 只有字体", [], {"onsemu/game/default.ttf": "f"}, {"onsemu": DEL}),
        ("ONS 有游戏", [], {"onsemu/game/nscript.dat": "n", "onsemu/game/arc.nsa": "a"}, {"onsemu": KEEP}),
        ("网盘配置只有日志", [], {"config/cloud-file/run.log": "l", "config/cloud-file/logs/a.txt": "l"},
         {"config/cloud-file": DEL}),
        ("网盘配置有登录", [], {"config/cloud-file/token.json": "t"}, {"config/cloud-file": KEEP}),
        ("mods2 只有说明", [], {"mods2/readme.txt": "r"}, {"mods2": DEL}),
        ("mods2 有 MOD", [], {"mods2/Zelda/60fps/romfs/a.bin": "m"}, {"mods2": KEEP}),
        ("switchroot 只剩日志", ["switchroot"], {"switchroot/logs/boot.txt": "l"},
         {"switchroot": DEL, "bootloader/ini/android.ini": DEL}),
        ("金手指是 0 字节", [], {"atmosphere/contents/0100CCCC11110000/cheats/0123456789ABCDEF.txt": b""},
         {"atmosphere/contents/0100CCCC11110000": DEL}),
        ("金手指文件名不是 Build ID", [], {"atmosphere/contents/0100CCCC22220000/cheats/60fps.txt": "c"},
         {"atmosphere/contents/0100CCCC22220000": DEL}),
        ("只有 romfs 缓存", [], {"atmosphere/contents/0100CCCC33330000/romfs_metadata.bin": "c"},
         {"atmosphere/contents/0100CCCC33330000": DEL}),
        ("转存的存档文件夹是空的", ["atmosphere/saves"], {"atmosphere/saves/sysmmc": None}, {"atmosphere/saves": DEL}),
        ("RetroArch 只有配置，卡上没有游戏", ["roms"], {"retroarch/config/retroarch.cfg": "c"}, {"retroarch": DEL}),
        ("RetroArch 游戏删了，存档还在", ["roms"], {"retroarch/saves/pokemon.srm": "s"}, {"retroarch": KEEP}),
        ("RetroArch 只剩自动即时存档", ["roms"], {"retroarch/cores/savestates/mario.state.auto": "s"},
         {"retroarch": KEEP}),
        # 下面按各工具源码里的目录结构
        ("JKSV 只有导出的存档信息", ["JKSV"], {"JKSV/svi/0100.svi": "i"}, {"JKSV": DEL}),
        ("JKSV 有等着导入的存档", ["JKSV"], {"JKSV/saves/import.zip": "z"}, {"JKSV": KEEP}),
        ("AutoBack 只有日志和空的用户文件夹", [], {"AutoBack/backuplog.txt": "l", "AutoBack/Player": None,
                                          "switch/AUTOBackup-manager/AUTOBackup-manager.nro": "n"},
         {"AutoBack": DEL, "switch/AUTOBackup-manager": DEL}),
        ("AutoBack 有备份", [], {"AutoBack/Player/Zelda/Zelda_Player_20261115_1.zip": "z",
                               "switch/AUTOBackup-manager/AUTOBackup-manager.nro": "n"},
         {"AutoBack": KEEP, "switch/AUTOBackup-manager": KEEP}),
        ("mods2 只有索引", [], {"mods2/gameInfo.json": "{}", "mods2/Zelda/0100AAAA/60fps/modInfo.json": "{}",
                              "mods2/!temp_mods": None}, {"mods2": DEL}),
        ("mods2 有等着添加的 MOD", [], {"mods2/!temp_mods/new.zip": "z"}, {"mods2": KEEP}),
        ("emuiibo 只有自动导出的 Mii、日志和设置", [],
         {"emuiibo/miis/0/mii-charinfo.bin": "m", "emuiibo/emuiibo.log": "l", "emuiibo/flags/x.flag": "f",
          "emuiibo/overlay/favorites.txt": "f"}, {"emuiibo": DEL}),
        ("GBAStation 只有核心和日志", ["roms"], {"GBAStation/core/GBAStationNDSStub.nro": "n",
                                            "GBAStation/log/GBAStation.log": "l", "GBAStation/config/config.cfg": "c"},
         {"GBAStation": DEL, "switch/GBAStation.nro": DEL}),
        ("GBAStation 有存档", ["roms"], {"GBAStation/saves/GBA/pokemon/pokemon.sav": "s"},
         {"GBAStation": KEEP, "switch/GBAStation.nro": KEEP}),
        ("GBAStation 有 PS1 记忆卡", ["roms"], {"GBAStation/duckstation/memcards/shared_card_1.mcd": "m"},
         {"GBAStation": KEEP}),
        ("PPSSPP 有存档没有游戏", [], {"switch/ppsspp/PSP/SAVEDATA/ULUS10000/DATA.BIN": "d"}, {"switch/ppsspp": KEEP}),
        ("FlashNX 只剩存档", [], {"flashnx/game.abc.save.sol": "s"}, {"flashnx": KEEP}),
        ("tico 只有配置", [], {"tico/config.json": "{}", "tico/system/dolphin/x.dat": "b"}, {"tico": DEL}),
        ("tico 有游戏", [], {"tico/roms/gc/zelda.rvz": "g"}, {"tico": KEEP}),
        ("ONS 只有运行日志", [], {"onsemu/stdout.txt": "o", "onsemu/stderr.txt": "e"}, {"onsemu": DEL}),
        ("Dusklight 只有日志和 MOD 标记", [], {"switch/dusklight/cache/logs/a.txt": "l",
                                         "switch/dusklight/mods/.guard/x": "g"},
         {"switch/dusklight": DEL}),
        ("Dusklight 有光盘镜像", [], {"switch/dusklight/GZ2E01.rvz": "d", "switch/dusklight.nro": "n"},
         {"switch/dusklight": KEEP, "switch/dusklight.nro": KEEP}),
        ("JKSV 改了存档文件夹", ["JKSV"], {"config/JKSV/JKSV.json": '{"WorkingDirectory": "sdmc:/Backups/JKSV/"}',
                                       "Backups/JKSV/Zelda/a.zip": "z", "Backups/other.txt": "o"},
         {"Backups/JKSV": KEEP, "switch/JKSV": KEEP, "config/JKSV": KEEP, "Backups/other.txt": DEL}),
        ("SX OS 的 Emutendo 是虚拟系统", [], {"Emutendo/Contents/registered/a.nca": "n"}, {"Emutendo": KEEP}),
        ("emummc.ini 指到 sxos/emunand，sxos 在黑名单里", [],
         {"emummc/emummc.ini": "[emummc]\nenabled=1\npath=sxos/emunand\nnintendo_path=sxos/emunand/Nintendo\n",
          "sxos/emunand/boot0": "b", "sxos/emunand/Nintendo/Contents/a.nca": "n", "sxos/titles/x.bin": "t",
          "atmosphere/blacklist.txt": "sxos\n"},
         {"sxos/emunand": KEEP, "sxos/emunand/nintendo": KEEP, "sxos/titles": DEL}),
        ("emummc.ini 指到 switch 不算数", [],
         {"emummc/emummc.ini": "[emummc]\nnintendo_path=sdmc:/switch\n"}, {"switch/DBI": DEL}),
        ("themes 只有从主机导出的文件", [],
         {"themes/systemData/ResidentMenu.szs": "s", "themes/systemPatches/a.ips": "p", "themes/providers.json": "{}"},
         {"themes": DEL}),
        ("themes 有主题", [], {"themes/Dark/dark.nxtheme": "t"}, {"themes": KEEP}),
        ("单数的 Theme 也一样", [], {"Theme/systemData/x.szs": "s"}, {"Theme": DEL}),
        ("JKSV 存档文件夹指到 switch 不算数", ["JKSV"],
         {"config/JKSV/JKSV.json": '{"WorkingDirectory": "sdmc:/switch"}'}, {"switch/DBI": DEL, "switch/JKSV": DEL}),
    ]

    def test_smart_keep(self):
        for name, remove, files, expect in self.SMART:
            with self.subTest(name):
                shutil.rmtree(self.root)
                build_card(self.root)
                for rel in remove:
                    shutil.rmtree(self.root / rel)
                for rel, data in files.items():
                    if data is None:
                        (self.root / rel).mkdir(parents=True)
                    else:
                        write(self.root, rel, data)
                for path, keep in expect.items():
                    self.assertEqual(self.verdict(path), keep, f"{name}: {path}")

    def test_scan_keeps_emunand_inside_blacklisted_folder(self):
        write(self.root, "emummc/emummc.ini", "[emummc]\npath=sxos/emunand\n")
        write(self.root, "sxos/emunand/boot0", "b")
        write(self.root, "sxos/titles/x.bin", "t")
        write(self.root, "atmosphere/blacklist.txt", "sxos\n")
        nodes = self.nodes()
        self.assertTrue(nodes["sxos/emunand"])
        self.assertFalse(nodes["sxos/titles"])

    def test_turn_a_group_off_and_on(self):
        api.set_group("saves", False)
        self.assertEqual(self.verdict("JKSV"), DEL)
        self.assertEqual(self.verdict("switch/JKSV"), DEL)
        api.set_group("saves", True)
        self.assertEqual(self.verdict("JKSV"), KEEP)

    def test_manual_rules_win(self):
        api.set_rule(self.card, "ceshi", True)
        self.assertEqual(self.verdict("ceshi"), KEEP)
        api.set_rule(self.card, "config/sys-clk", True)            # 手动保留压过黑名单
        self.assertEqual(self.verdict("config/sys-clk"), KEEP)
        api.set_rule(self.card, "roms", False)
        self.assertEqual(self.verdict("roms"), DEL)
        api.clear_rule("ceshi")
        self.assertEqual(self.verdict("ceshi"), DEL)

    def test_rule_same_as_default_is_not_stored(self):
        api.set_rule(self.card, "ceshi", False)
        self.assertNotIn("ceshi", api._settings()["user"])

    def test_children(self):
        items = {i["path"]: i["keep"] for i in api.children(self.card, "switch")}
        self.assertEqual(items["switch/DBI"], DEL)
        self.assertEqual(items["switch/MyTool"], KEEP)
        root = [i["path"] for i in api.children(self.card, "")]
        self.assertNotIn("System Volume Information", root)


class StampTest(CardTest):
    def stamp(self) -> str:
        return api.card_stamp(self.card)["stamp"]

    def test_changes_when_files_change(self):
        before = self.stamp()
        self.assertEqual(self.stamp(), before)
        write(self.root, "Firmware 20.0.0/a.nca", "nca")
        self.assertNotEqual(self.stamp(), before)

    def test_ignores_folders_made_by_the_computer(self):
        for name in ("System Volume Information", "$RECYCLE.BIN"):
            shutil.rmtree(self.root / name, ignore_errors=True)
        before = self.stamp()
        (self.root / "System Volume Information").mkdir()
        (self.root / "$RECYCLE.BIN").mkdir()
        self.assertEqual(self.stamp(), before)


class RunOnCardTest(CardTest):
    def test_cleanup_then_restore_snapshot(self):
        plan = api.plan(self.card)
        started = api.start(self.card, plan["totals"]["delete"])
        self.assertTrue(started.get("ok"), started)
        state = wait()
        self.assertIsNone(state["error"], state)
        for path, keep in EXPECTED.items():
            with self.subTest(path=path):
                self.assertEqual((self.root / path).exists(), keep)
        self.assertTrue((self.root / "System Volume Information").exists(), "Windows 的文件夹不动")
        # 快照里有清掉的东西，恢复回来
        snaps = api.snapshots()["items"]
        self.assertTrue(snaps)
        restored = api.snapshot_restore(snaps[0]["id"], self.card)
        self.assertTrue(restored.get("ok"), restored)
        self.assertIsNone(wait()["error"])
        self.assertEqual((self.root / "ceshi/notes.txt").read_text(encoding="utf-8"), "notes")
        self.assertTrue((self.root / "switch/DBI/DBI.nro").is_file())

    def test_count_changed_since_confirm(self):
        plan = api.plan(self.card)
        result = api.start(self.card, plan["totals"]["delete"] + 1)
        self.assertTrue(result.get("replan"), result)
        self.assertTrue((self.root / "ceshi").exists())

    def test_install_package(self):
        archive = support.temp_dir(self, "nxswap_pkg_") / "package.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("atmosphere/package3", b"PK31" + bytes(60))
            z.writestr("bootloader/hekate_ipl.ini", "[new]")
            z.writestr("switch/NewTool/NewTool.nro", "new")
            z.writestr("payload.bin", "payload")
        picked = api.use_source("local", str(archive))
        self.assertEqual(picked["kind"], "local", picked)
        plan = api.plan(self.card)
        self.assertGreater(plan["totals"]["install"], 0)
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "[new]")
        self.assertTrue((self.root / "switch/NewTool/NewTool.nro").is_file())
        self.assertFalse((self.root / "ceshi").exists())
        self.assertTrue((self.root / "Nintendo/Contents/registered/a.nca").is_file())


NCA_COUNT = source.FIRMWARE_MIN_NCA + 2


def write_firmware(z: zipfile.ZipFile, folder: str) -> None:
    for i in range(NCA_COUNT):
        z.writestr(f"{folder}{i:02d}.nca", f"nca {i}")


class MixedArchiveTest(CardTest):
    """整合包和固件放在同一个压缩包里：整合包照常用，固件不装进卡根目录，可以单独拿出来加到「固件」。"""

    def setUp(self):
        super().setUp()
        for item in firmware.local():
            os.remove(item["path"])

    def archive(self, package_root: str, firmware_folder: str) -> str:
        path = support.temp_dir(self, "nxswap_mixed_") / "大气层1.9.5+固件.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(f"{package_root}atmosphere/package3", b"PK31" + bytes(60))
            z.writestr(f"{package_root}bootloader/hekate_ipl.ini", "[new]")
            z.writestr(f"{package_root}switch/NewTool/NewTool.nro", "new")
            write_firmware(z, firmware_folder)
            z.writestr(f"{firmware_folder}readme/说明.txt", "固件文件夹里的子文件夹不算固件")
        return str(path)

    def test_firmware_beside_package(self):
        path = self.archive("SD卡根目录/", "19.0.1/")
        picked = api.use_source("local", path)
        self.assertEqual(picked["kind"], "local", picked)
        self.assertEqual(picked["also_firmware"], ["19.0.1"])
        self.assertEqual(picked["archive"], path)
        self.assertFalse(any(f.endswith(".nca") for f in api._listing.files))

    def test_firmware_inside_package_root_is_not_installed(self):
        path = self.archive("", "固件/19.0.1/")
        picked = api.use_source("local", path)
        self.assertEqual(picked["also_firmware"], ["19.0.1"])
        self.assertFalse(any(f.startswith("固件/19.0.1/0") for f in api._listing.files), api._listing.files)
        plan = api.plan(self.card)
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "[new]")
        self.assertFalse((self.root / "固件/19.0.1/00.nca").exists(), "固件走「固件」，不跟着整合包装进卡")

    def test_add_firmware_part_only(self):
        path = self.archive("SD卡根目录/", "19.0.1/")
        added = api.firmware_add(path)
        self.assertTrue(added["package"], added)
        self.assertEqual(added["names"], ["19.0.1"])
        with zipfile.ZipFile(added["path"]) as z:
            self.assertEqual(sorted(z.namelist()), [f"{i:02d}.nca" for i in range(NCA_COUNT)])
        items = firmware.local()
        self.assertEqual([(i["name"], i["version"]) for i in items], [("19.0.1", "19.0.1")])
        # 加进去的固件能照常装进卡
        self.assertTrue(api.firmware_install(self.card, items[0]).get("ok"))
        state = wait()
        self.assertIsNone(state["error"], state)
        self.assertEqual(len(list((self.root / "19.0.1").iterdir())), NCA_COUNT)

    def test_firmware_without_version_in_folder_name(self):
        path = self.archive("SD/", "firmware/")
        self.assertEqual(api.use_source("local", path)["also_firmware"], ["大气层1.9.5+固件 固件"])

    def test_firmware_only_archive(self):
        path = support.temp_dir(self, "nxswap_fw_") / "Firmware 19.0.1.zip"
        with zipfile.ZipFile(path, "w") as z:
            write_firmware(z, "")
        self.assertEqual(api.use_source("local", str(path))["firmware"], str(path))
        added = api.firmware_add(str(path))
        self.assertFalse(added["package"])
        self.assertEqual(added["names"], ["Firmware 19.0.1"])

    @unittest.skipUnless(os.name == "nt", "7-Zip 只带了 Windows 版")
    def test_7z_archive(self):
        """7z 包的清单里没有 "Folder =" 这一行，文件夹要看 Attributes；中文名不能乱码。"""
        folder = support.temp_dir(self, "nxswap_7z_")
        write(folder, "src/SD/atmosphere/package3", b"PK31" + bytes(60))
        write(folder, "src/SD/bootloader/hekate_ipl.ini", "[new]")
        for i in range(NCA_COUNT):
            write(folder, f"src/固件19.0.1/{i:02d}.nca", f"nca {i}")
        path = str(folder / "包.7z")
        subprocess.run([str(archive.BIN_7Z), "a", path, str(folder / "src" / "*")], capture_output=True, check=True)
        picked = api.use_source("local", path)
        self.assertEqual(picked["kind"], "local", picked)
        self.assertEqual(picked["also_firmware"], ["固件19.0.1"])
        self.assertEqual(sorted(api._listing.files), ["atmosphere/package3", "bootloader/hekate_ipl.ini"])
        added = api.firmware_add(path)
        with zipfile.ZipFile(added["path"]) as z:
            self.assertEqual(len(z.namelist()), NCA_COUNT)

    def test_package_only_has_no_firmware(self):
        path = support.temp_dir(self, "nxswap_pkg_") / "package.zip"
        make_package(path)
        picked = api.use_source("local", str(path))
        self.assertNotIn("also_firmware", picked)
        self.assertIn("没有固件", api.firmware_add(str(path))["error"])


class FirmwareStopTest(CardTest):
    """安装固件可以停止：新建的文件夹整个删掉；卡上本来就有的同名文件夹删不了，标记出来提醒用户。"""

    def setUp(self):
        super().setUp()
        archive = support.temp_dir(self, "nxswap_fw_") / "19.0.1.zip"
        with zipfile.ZipFile(archive, "w") as z:
            write_firmware(z, "fw/")
        self.item = {"name": "19.0.1", "path": str(archive), "version": "19.0.1"}

    def install_and_stop(self) -> dict:
        real = run._write
        calls = []

        def copy_then_stop(*args):
            calls.append(args)
            real(*args)
            if len(calls) == 3:
                api.stop()

        with mock.patch.object(run, "_write", side_effect=copy_then_stop):
            self.assertTrue(api.firmware_install(self.card, self.item).get("ok"))
            return wait()

    def test_stop_removes_new_folder(self):
        state = self.install_and_stop()
        self.assertTrue(state["cancelled"], state)
        self.assertFalse(state["danger"])
        self.assertFalse((self.root / "19.0.1").exists(), "停下来的半套固件不留在卡上")

    def test_copy_progress_counts_files(self):
        """复制到卡这一步按文件数显示（下载才按 MB），最后停在「N / N 个文件」。"""
        seen = []
        real = run.Job.progress

        def record(job, frac, detail="", path="", item=""):
            seen.append((frac, detail))
            real(job, frac, detail, path, item)

        with mock.patch.object(run.Job, "progress", autospec=True, side_effect=record):
            self.assertTrue(api.firmware_install(self.card, self.item).get("ok"))
            state = wait()
        self.assertFalse(state.get("error") or state.get("cancelled"), state)
        total = NCA_COUNT
        self.assertEqual(len(list((self.root / "19.0.1").glob("*.nca"))), total)
        self.assertTrue(seen, "要有进度")
        self.assertFalse([d for _, d in seen if "MB" in d], "安装阶段不显示 MB")
        self.assertEqual(seen[-1], (1.0, f"{total} / {total} 个文件"))
        self.assertEqual([f for f, _ in seen], sorted(f for f, _ in seen), "进度只往前走")

    def test_stop_with_existing_folder_is_marked(self):
        write(self.root, "19.0.1/old.txt", "old")
        state = self.install_and_stop()
        self.assertTrue(state["cancelled"], state)
        self.assertTrue(state["danger"], "卡上本来就有这个文件夹，没法还原，要告诉用户")
        self.assertTrue((self.root / "19.0.1/old.txt").exists())


class EmuSystemTest(CardTest):
    """虚拟系统的版本：整合包不支持就提醒，认不出来也照样能换包。"""

    def setUp(self):
        super().setUp()
        api._emu.clear()
        self.addCleanup(setattr, api, "_listing", api._listing)

    def test_warns_when_package_is_older_than_the_system(self):
        with mock.patch.object(emu, "version", return_value="23.6.0") as read:
            for hos, too_new in (("23.5.0", True), ("22.10.0", True), ("23.6.0", False), ("24.0.0", False), (None, False)):
                api._listing = mock.Mock(hos=hos)
                self.assertEqual(api.emu_system(str(self.card)), {"version": "23.6.0", "too_new": too_new}, hos)
            api._listing = None                                                # 不装整合包，只清理
            self.assertFalse(api.emu_system(str(self.card))["too_new"])
            self.assertEqual(read.call_count, 1)                               # 换整合包不用重新读卡
            api.emu_system(str(self.card), True)
            self.assertEqual(read.call_count, 2)

    def test_unknown_is_silent(self):
        api._listing = mock.Mock(hos="1.0.0")
        nothing = {"version": "", "too_new": False}
        self.assertEqual(api.emu_system(str(self.card)), nothing)
        with mock.patch.dict(sys.modules, {"nxsdk.horizon": None}):            # 公开的源码里没有这部分
            self.assertEqual(api.emu_system(str(self.card), True), nothing)
        with mock.patch.object(emu, "version", side_effect=ValueError("读不懂")):
            self.assertEqual(api.emu_system(str(self.card), True), nothing)


class NotACardTest(unittest.TestCase):
    """普通文件夹（电脑硬盘、移动硬盘上的）：只在大气层自己的文件夹里清黑名单。"""

    def setUp(self):
        os.environ.pop(card.FAKE_SD_ENV, None)
        self.root = Path(tempfile.mkdtemp(prefix="nxswap_folder_"))
        build_card(self.root)
        api._save(groups={}, user={}, patch_ids=[])
        api.use_source("none")
        self.card = str(self.root)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_only_blacklist_inside_switch_folders(self):
        self.assertFalse(card.is_card(self.card))
        ruleset = api._rules(self.card)
        self.assertEqual(ruleset.evaluate("config/sys-clk").keep, DEL)
        self.assertEqual(ruleset.evaluate("atmosphere/contents/420000000007e51a").keep, DEL)
        for path in ("ceshi", "switch/dbi", "atmosphere/package3", "front.nsp", "emptyfolder"):
            with self.subTest(path=path):
                verdict = ruleset.evaluate(path)
                self.assertTrue(verdict.keep)
                self.assertEqual(verdict.why, "pc")
        self.assertFalse(ruleset.may_delete("ceshi"))

    def test_plan_says_folder_mode(self):
        plan = api.plan(self.card)
        self.assertFalse(plan["card_mode"])
        rest = next(g for g in plan["groups"] if g["id"] == "rest")
        self.assertTrue(rest.get("fixed"))

    def test_run_leaves_other_files(self):
        plan = api.plan(self.card)
        self.assertTrue(api.start(self.card, plan["totals"]["delete"]).get("ok"))
        self.assertIsNone(wait()["error"])
        self.assertFalse((self.root / "config/sys-clk").exists())
        for path in ("ceshi/notes.txt", "switch/DBI/DBI.nro", "atmosphere/package3", "front.nsp"):
            self.assertTrue((self.root / path).exists(), path)


class EmusdTest(CardTest):
    """整合包放在主机 eMMC 的 EMUSD 里，或者存储卡上放着 hekate-pro 的虚拟存储卡。"""

    def test_swap_keeps_what_hekate_pro_needs(self):
        write(self.root, ".no_boot_storage", "")
        write(self.root, "emuSD/emusd.ini", "[emusd]\nenabled=4\nsector=0x3a00000\n")
        write(self.root, "emuSD/SD00/SD/00", "image")
        archive = support.temp_dir(self, "nxswap_pkg_") / "package.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("atmosphere/package3", b"PK31" + bytes(60))
            z.writestr("bootloader/hekate_ipl.ini", "[new]")
            z.writestr("emuSD/emusd.ini", "别的主机的")
        api.use_source("local", str(archive))
        self.assertTrue(api.start(self.card, api.plan(self.card)["totals"]["delete"]).get("ok"))
        self.assertIsNone(wait()["error"])
        self.assertFalse((self.root / "ceshi").exists(), "别的照常清")
        self.assertEqual((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "[new]")
        self.assertTrue((self.root / ".no_boot_storage").exists(), "删了它 hekate-pro 会改从 EMUSD 启动")
        self.assertIn("0x3a00000", (self.root / "emuSD/emusd.ini").read_text(encoding="utf-8"))
        self.assertTrue((self.root / "emuSD/SD00/SD/00").is_file())

    def test_package_cannot_mark_a_card_as_not_bootable(self):
        self.assertFalse(api._rules(self.card).will_install(".no_boot_storage"))

    def test_empty_emusd_is_listed_and_named(self):
        from nxsdk import cards
        place = "主机 eMMC 里的 EMUSD，不是存储卡"
        os.environ.pop(card.FAKE_SD_ENV, None)
        with mock.patch.object(cards, "card_letters", lambda: ["X:\\", "Y:\\"]), \
                mock.patch.object(cards, "drive_place", lambda root: place if root.startswith("X") else ""), \
                mock.patch.object(card, "check_target", lambda path: None):
            found = api.cards()
        self.assertEqual([(c["path"], c["place"], c["looks_like_sd"]) for c in found], [("X:\\", place, True)], "空的普通卡照旧不列")

    def test_boot_area_refused(self):
        from nxsdk import cards
        with mock.patch.object(cards, "drive_is_boot_area", lambda root: True):
            self.assertIn("启动区", api.card(self.card)["error"])
            self.assertIn("error", api.start(self.card))
        self.assertTrue((self.root / "ceshi").exists())


class ComputerDriveTest(unittest.TestCase):
    """电脑硬盘和系统文件夹直接拒绝。"""

    def test_system_drive(self):
        from nxsdk import cards
        letter = cards.system_letter()
        self.assertIn("error", api.plan(letter))
        self.assertIn("error", api.start(letter))
        self.assertIn("error", api.card(letter))

    def test_folder_that_looks_like_a_pc_drive(self):
        root = Path(tempfile.mkdtemp(prefix="nxswap_pc_"))
        try:
            build_card(root)
            (root / "Windows" / "System32").mkdir(parents=True)
            (root / "Program Files").mkdir()
            self.assertIn("error", api.plan(str(root)))
            self.assertIn("error", api.start(str(root)))
            self.assertTrue((root / "ceshi").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_missing_folder(self):
        self.assertIn("error", api.card(str(Path(tempfile.gettempdir()) / "does-not-exist-nxswap")))

    def test_detect_never_lists_computer_drives(self):
        from nxsdk import cards
        os.environ.pop(card.FAKE_SD_ENV, None)
        found = [c["path"] for c in api.cards()]
        self.assertNotIn(cards.system_letter(), found)
        for path in found:
            self.assertTrue(cards.drive_is_card(path), path)


# package3 头：大气层 1.9.0，支持系统 19.0.0
PACKAGE3 = b"PK31" + bytes(0x30) + bytes([0, 0, 0, 19]) + bytes([0, 0, 9, 1])


def make_package(path: Path, extra: str = "") -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("atmosphere/package3", PACKAGE3)
        z.writestr("bootloader/hekate_ipl.ini", "[new]" + extra)
        z.writestr("switch/NewTool/NewTool.nro", "new")


class _Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if "Range" not in self.headers:      # 只数真正的下载；问文件信息（nxsdk.net.probe）带 Range: bytes=0-0
            self.server.gets += 1
        super().do_GET()


class DownloadCacheTest(unittest.TestCase):
    """在线下载的整合包和固件：没装好留着，重试不再下载；装好了、包坏了、服务器上换了就不用它。"""

    def setUp(self):
        self.web = support.temp_dir(self, "nxswap_web_")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Handler, directory=str(self.web)))
        self.server.gets = 0
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.root = support.temp_dir(self, "nxswap_empty_")      # 空卡
        os.environ[card.FAKE_SD_ENV] = str(self.root)
        self.addCleanup(os.environ.pop, card.FAKE_SD_ENV, None)
        api._save(groups={}, user={}, patch_ids=[], snapshot=True)
        self.card = str(self.root)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/package.zip"

    def use_online(self, extra: str = "") -> None:
        """在线整合包：清单从同一个文件读，网址指到本机的临时网站（测试环境里 Range 不好假扮）。"""
        make_package(self.web / "package.zip", extra)
        listing = source.list_local(str(self.web / "package.zip"))
        listing.kind, listing.location, listing.remote = "online", self.url, source.remote_identity(self.url)
        api._listing = listing

    def run_once(self, fail: bool = False) -> tuple[dict, dict]:
        plan = api.plan(self.card)
        with mock.patch.object(run, "_crc", side_effect=OSError("校验失败（测试）")) if fail else mock.MagicMock():
            started = api.start(self.card, plan["totals"]["delete"])
            self.assertTrue(started.get("ok"), started)
            state = wait()
        return started, state

    def test_failed_install_keeps_package_and_retry_skips_download(self):
        self.use_online()
        started, state = self.run_once(fail=True)
        self.assertIn(S_DOWNLOAD, started["steps"])
        self.assertTrue(state["error"])
        self.assertEqual(self.server.gets, 1)
        self.assertTrue(api.source()["downloaded"], "没装好，下载好的包要留着")

        started, state = self.run_once()
        self.assertNotIn(S_DOWNLOAD, started["steps"])
        self.assertIsNone(state["error"], state)
        self.assertEqual(self.server.gets, 1, "重试不应该再下载")
        self.assertTrue(api.source()["downloaded"], "装好了也留着，关窗口前再装不用重新下载")
        self.assertTrue(source.has(self.url))
        started, state = self.run_once()
        self.assertNotIn(S_DOWNLOAD, started["steps"])
        self.assertIsNone(state["error"], state)
        self.assertEqual(self.server.gets, 1, "再装一次也不下载")
        self.assertEqual((self.root / "bootloader/hekate_ipl.ini").read_text(encoding="utf-8"), "[new]")

    def test_every_step_says_how_much_work_it_is(self):
        """每一步都要记下有多少事，不然估不出剩余时间；进度只往前走。"""
        write(self.root, "atmosphere/package3", b"PK31" + bytes(60))
        write(self.root, "ceshi/notes.txt", "notes")
        self.use_online()
        seen, real = [], run.Job.progress

        def record(job, frac, *args, **kwargs):
            seen.append((job.snapshot()["step"], frac))
            real(job, frac, *args, **kwargs)

        with mock.patch.object(run.Job, "progress", autospec=True, side_effect=record):
            started, state = self.run_once()
        self.assertIsNone(state["error"], state)
        self.assertGreater(len(started["steps"]), 3)
        work = api._job._eta.work
        for step in started["steps"]:
            with self.subTest(step=step):
                self.assertTrue(work.get(step), "这一步没说有多少事")
                self.assertTrue(all(p.size or p.seconds for p in work[step]))
        self.assertEqual(seen, sorted(seen))

    def test_time_left_on_a_slow_card(self):
        """写卡和读回校验都放慢（读比写快一倍），看装的时候说的剩余时间和真的差多少。"""
        archive = self.web / "package.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("atmosphere/package3", b"PK31" + bytes(60))
            for n in range(60):
                z.writestr(f"switch/a/{n}.bin", bytes(1024))
            z.writestr("switch/a/big.bin", bytes(20 * 1024 * 1024))
        api._listing = source.list_local(str(archive))
        slow, real, crc, said = 5 * 1024 * 1024, run._write, run._crc, []       # 每秒 5 MB，每个文件另外 50 毫秒

        def write_slowly(files, rel, dest, check, done=None):
            time.sleep(0.05)
            before = 0

            def tick(got):
                nonlocal before
                time.sleep((got - before) / slow)
                before = got
                if done:
                    done(got)
            real(files, rel, dest, check, tick)

        def read_slowly(path):
            time.sleep(0.025 + os.path.getsize(path) / slow / 2)
            return crc(path)

        with mock.patch.object(run, "_write", side_effect=write_slowly), mock.patch.object(run, "_crc", side_effect=read_slowly):
            self.assertTrue(api.start(self.card, api.plan(self.card)["totals"]["delete"]).get("ok"))
            while (state := api.progress())["running"]:
                said.append((time.monotonic(), state["eta"]))
                time.sleep(0.1)
        self.assertIsNone(state["error"], state)
        end, numbers = time.monotonic(), [(at, e["left"]) for at, e in said if e["left"] is not None]
        self.assertEqual(said[0][1]["state"], "estimating")
        self.assertTrue(numbers, "量够几秒以后要有数")
        for at, left in numbers:
            self.assertLess(abs(left - (end - at)), 4)

    def test_changed_on_server_downloads_again(self):
        self.use_online()
        self.run_once(fail=True)
        self.use_online(extra="，服务器上换了新包")
        self.assertFalse(api.source()["downloaded"])
        started, state = self.run_once()
        self.assertIn(S_DOWNLOAD, started["steps"])
        self.assertIsNone(state["error"], state)
        self.assertEqual(self.server.gets, 2)

    def test_broken_package_is_not_kept(self):
        self.use_online()
        (self.web / "package.zip").write_bytes(b"not a zip" * 100)
        api._listing.remote = source.remote_identity(self.url)
        _, state = self.run_once()
        self.assertTrue(state["error"])
        self.assertFalse(source.has(self.url), "坏包留着没用")

    def test_empty_card_is_install_without_snapshot(self):
        self.use_online()
        plan = api.plan(self.card)
        self.assertEqual(plan["mode"], "install")
        self.assertEqual(plan["totals"]["delete"], 0)
        self.assertFalse(plan["totals"]["backup"], "空卡没有东西可备份")
        before = len(api.snapshots()["items"])
        started, state = self.run_once()
        self.assertEqual(started["steps"], [S_DOWNLOAD, S_INSTALL, S_VERIFY], "zip 直接写进卡，不用解压")
        self.assertIsNone(state["error"], state)
        self.assertEqual(state["result"]["mode"], "install")
        self.assertEqual(len(api.snapshots()["items"]), before)

    def test_card_with_old_version_is_update(self):
        write(self.root, "atmosphere/package3", b"PK31" + bytes(60))
        write(self.root, "bootloader/hekate_ipl.ini", "[old]")
        self.use_online()
        plan = api.plan(self.card)
        self.assertEqual(plan["mode"], "update")
        self.assertTrue(plan["totals"]["backup"], "会覆盖卡上的文件，要能备份")

    def test_firmware_retry_skips_download(self):
        with zipfile.ZipFile(self.web / "fw.zip", "w") as z:
            for i in range(source.FIRMWARE_MIN_NCA + 1):
                z.writestr(f"fw/{i:02d}.nca", "nca")
        item = {"name": "19.0.0", "url": self.url.replace("package.zip", "fw.zip"), "file": "fw.zip", "version": "19.0.0"}
        with mock.patch.object(run, "_write", side_effect=OSError("写不进去（测试）")):
            started = api.firmware_install(self.card, item)
            state = wait()
        self.assertIn(F_DOWNLOAD, started["steps"])
        self.assertTrue(state["error"])
        self.assertTrue(firmware.downloaded(item))
        self.assertFalse((firmware.FIRMWARE_DIR / "fw.zip").exists(), "在线下载的不进本地固件")

        started = api.firmware_install(self.card, item)
        state = wait()
        self.assertNotIn(F_DOWNLOAD, started["steps"])
        self.assertIsNone(state["error"], state)
        self.assertEqual(self.server.gets, 1)
        self.assertTrue(firmware.downloaded(item), "装好了也留着")
        self.assertTrue((self.root / "19.0.0/00.nca").is_file())
        self.assertEqual(api.firmware_install(self.card, item)["steps"], [F_COPY], "再装一次不下载，zip 也不用解压")
        self.assertIsNone(wait()["error"])
        self.assertEqual(self.server.gets, 1)

    def test_server_changed_before_reusing_download(self):
        """用这个窗口里下载好的包之前问一下服务器：换了新包就重新读清单，让用户再确认。"""
        self.use_online()
        self.run_once()
        make_package(self.web / "package.zip", "，服务器上换了新包")
        plan = api.plan(self.card)
        result = api.start(self.card, plan["totals"]["delete"])
        self.assertTrue(result.get("replan"), result)
        self.assertFalse(api.source()["downloaded"])

    def test_corrupt_zip_member_is_not_kept(self):
        """zip 直接写进卡：读出来 CRC 不对说明包坏了，报错并删掉下载，重试会重新下载。"""
        self.use_online()
        data = bytearray((self.web / "package.zip").read_bytes())
        at = data.index(b"[new]")
        data[at:at + 5] = b"[bad]"
        (self.web / "package.zip").write_bytes(bytes(data))
        api._listing.remote = source.remote_identity(self.url)
        _, state = self.run_once()
        self.assertIn("坏", state["error"])
        self.assertFalse(source.has(self.url))


class CacheFolderTest(unittest.TestCase):
    """关窗口删自己的缓存；打开时清掉已经关掉的窗口留下的，别的窗口还开着就不动。"""

    def test_close_removes_this_window_cache(self):
        folder = source.session_dir()
        write(folder, "d1/package.zip", "zip")
        source.close()
        self.assertFalse(folder.exists())

    def test_kept_downloads_are_there_next_time(self):
        self.addCleanup(tidy.set_kept, "swap", "downloads", False)
        url, folder = "https://example.com/package.zip", source.session_dir()
        path = write(folder, "d1/package.zip", "zip")
        source._entries[url] = {"path": str(path), "size": 3, "etag": "a", "modified": None}
        tidy.set_kept("swap", "downloads", True)
        api._shutdown()
        api._tidy()
        self.assertFalse(folder.exists())
        self.assertFalse(source.has(url))
        source.load_kept()
        self.assertTrue(source.lookup(url, {"size": 3, "etag": "a"}))
        api._shutdown()                                # 没有新下载的，再关一次也还在
        source.load_kept()
        self.assertIsNone(source.lookup(url, {"size": 3, "etag": "b"}), "服务器上换了")
        self.assertEqual(list(source.KEPT_DIR.glob("*")), [], "换了的就不留了")
        support.write(source.KEPT_DIR, "a/package.zip", "zip")
        tidy.set_kept("swap", "downloads", False)
        api._tidy()
        self.assertFalse(source.KEPT_DIR.exists())

    @unittest.skipUnless(os.name == "nt", "靠 Windows 上打开的文件删不掉来判断窗口还开着")
    def test_sweep_skips_windows_still_open(self):
        alive, dead = source.CACHE_DIR / "walive", source.CACHE_DIR / "wdead"
        write(dead, source.LOCK_NAME, "")
        write(dead, "d1/package.zip", "zip")
        write(alive, "d1/package.zip", "zip")
        handle = open(alive / source.LOCK_NAME, "w")
        try:
            source.sweep()
            self.assertFalse(dead.exists())
            self.assertTrue((alive / "d1/package.zip").exists())
        finally:
            handle.close()
        source.sweep()
        self.assertFalse(alive.exists())


class SnapshotTrimTest(unittest.TestCase):
    """关掉工具后快照只留最近一份；前面有没做成的，那几份也留着，里面才是卡没动过之前的样子。"""

    def setUp(self):
        snapshots.delete_all()
        self.addCleanup(snapshots.delete_all)
        self.addCleanup(tidy.set_kept, "swap", "snapshots", False)
        self.card = support.temp_dir(self, "nxsnap_")
        write(self.card, "a.txt", "1")

    def make(self, *finished) -> list[str]:
        names = []
        for number, ok in enumerate(finished):
            with mock.patch.object(snapshots.time, "strftime", side_effect=[f"20260101_00000{number}", "2026-01-01 00:00"]):
                snapshots.begin()
                names.append(snapshots.create(str(self.card), "更新", [("a.txt", False)], lambda *_: None, lambda: None)["id"])
            if ok:
                snapshots.finished()
        return names

    def left(self) -> list[str]:
        listed = [s["id"] for s in snapshots._load()]
        self.assertEqual(sorted(p.name for p in snapshots.SNAPSHOT_DIR.iterdir() if p.is_dir()), listed)
        return listed

    def test_only_the_last(self):
        names = self.make(True, True, True)
        api._tidy()
        self.assertEqual(self.left(), names[-1:])

    def test_failed_ones_before_it_stay(self):
        names = self.make(True, True, False, False, True)
        api._tidy()
        self.assertEqual(self.left(), names[2:])

    def test_last_one_failed(self):
        names = self.make(True, False)
        api._tidy()
        self.assertEqual(self.left(), names[1:])

    def test_kept(self):
        names = self.make(True, True, True)
        tidy.set_kept("swap", "snapshots", True)
        api._tidy()
        self.assertEqual(self.left(), names)

    def test_another_job_does_not_finish_it(self):
        self.make(False)
        snapshots.begin()
        snapshots.finished()
        self.assertFalse(snapshots._load()[0]["finished"])

    def test_half_made_folder_goes(self):
        names = self.make(True)
        write(snapshots.SNAPSHOT_DIR, "20250101_000000/a.txt", "1")
        api._tidy()
        self.assertEqual(self.left(), names)


if __name__ == "__main__":
    unittest.main()
