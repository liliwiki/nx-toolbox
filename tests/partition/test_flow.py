"""换卡整套流程的模拟测试：不用真卡，用电脑上的镜像文件当存储卡，走页面调用的同一套接口。

每张"卡"是一个稀疏的镜像文件（分区表、FAT32、Linux、Android、虚拟系统分区都在里面），
卡上 FAT32 里的文件放在一个临时文件夹里，当作 Windows 给它分的盘符。
Windows 才有的几步（锁卷、重新认分区、等盘符、弹出）换成直接返回，其余都是真的代码：
看旧卡、检查新卡、存到电脑、写新卡、核对、改虚拟系统的扇区号、停止。
"""

import hashlib
import os
import struct
import subprocess
import sys
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

api = support.load_tool("partition")
from core import clone, disk, emucfg, fat32, layout, migrate, userfs  # noqa: E402
from core.xts import Xts  # noqa: E402
from test_partition import FILE_RUNS, IMAGE_SECTORS, KEY, USER_START, _gpt_image, _user_plain  # noqa: E402

SECTOR = 512
MB = layout.MB_SECTORS
GB = 1024 * MB
LINUX_SECTORS = 64 * MB
ANDROID_SECTORS = (32 * MB, 48 * MB)
EMU_SECTORS = layout.PROTECTIVE_SECTORS + layout.BOOT_SECTORS + IMAGE_SECTORS + MB     # 新式：开头有 16 MB 保护区
TIMEOUT = 120


def _sparse_image(path: Path, sectors: int) -> None:
    open(path, "wb").close()
    subprocess.run(["fsutil", "sparse", "setflag", str(path)], capture_output=True, check=True)
    with open(path, "r+b") as f:
        f.truncate(sectors * SECTOR)


def _digest(path: Path) -> str:
    """开头 32 MB（分区表、FAT32 开头）和末尾 256 MB（Linux、Android、虚拟系统都在这里）。整个读太慢，中间是空的 FAT32。"""
    h = hashlib.blake2b(digest_size=16)
    size = path.stat().st_size
    with open(path, "rb") as f:
        for start, length in ((0, 32 << 20), (max(0, size - (256 << 20)), 256 << 20)):
            f.seek(start)
            h.update(f.read(length))
    return h.hexdigest()


def _tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.md5(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def _gpt(total: int, parts: list[tuple[int, int, str]]) -> list[tuple[int, bytes]]:
    """卡上的 GPT（有 Android 分区时 hekate 会建）：(扇区, 内容)。"""
    entries = bytearray(32 * SECTOR)
    for slot, (start, size, name) in enumerate(parts):
        entry = bytearray(128)
        entry[:16] = os.urandom(16)
        entry[16:32] = os.urandom(16)
        struct.pack_into("<QQ", entry, 32, start, start + size - 1)
        entry[56:56 + 2 * len(name)] = name.encode("utf-16-le")
        entries[slot * 128:(slot + 1) * 128] = entry
    header = bytearray(SECTOR)
    header[:8] = b"EFI PART"
    struct.pack_into("<IIIIQQQQ", header, 8, 0x10000, 92, 0, 0, 1, total - 1, 34, total - 34)
    header[0x38:0x48] = os.urandom(16)
    struct.pack_into("<QIII", header, 0x48, 2, 128, 128, 0)
    return [(1, bytes(header)), (2, bytes(entries))]


class FakeCards:
    """几张模拟的存储卡，以及把 Windows 的那几步换成直接返回。"""

    def __init__(self, test) -> None:
        self.test = test
        self.folder = support.temp_dir(test, "nxflow_")
        self.cards: dict[int, dict] = {}
        self.plugged: set[int] = set()

    def add(self, number: int, sectors: int, name: str) -> dict:
        image = self.folder / f"card{number}.img"
        _sparse_image(image, sectors)
        root = self.folder / f"card{number}_files"
        root.mkdir()
        card = {"number": number, "name": name, "size": sectors * SECTOR, "image": image, "root": root, "fat": None}
        self.cards[number] = card
        self.plugged.add(number)
        return card

    def list_disks(self, include_virtual: bool = False) -> list[dict]:
        return [{"number": c["number"], "name": c["name"], "size": c["size"], "letters": [str(c["root"])]}
                for n, c in sorted(self.cards.items()) if n in self.plugged]

    def open_disk(self, number: int, size: int, writable: bool = False):
        card = self.cards[number]
        if number not in self.plugged or size != card["size"]:
            raise OSError("拔掉了")
        return clone.FileDevice(str(card["image"]), writable=writable, size=size)

    def volumes(self) -> list[dict]:
        out = []
        for number in self.plugged:
            card = self.cards[number]
            device = clone.FileDevice(str(card["image"]))
            try:
                fat = layout.scan(device).fat
            except layout.LayoutError:
                continue
            finally:
                device.close()
            out.append({"disk": number, "offset": fat.start * SECTOR, "letter": str(card["root"]), "guid": ""})
        return out

    def wait_for_volume(self, number: int, offset: int, seconds: float = 0, serial=None) -> str:
        root = self.cards[number]["root"]
        root.mkdir(exist_ok=True)
        return str(root)

    @contextmanager
    def patched(self):
        with mock.patch.object(disk, "list_disks", self.list_disks), mock.patch.object(disk, "open_disk", self.open_disk), \
                mock.patch.object(disk, "volumes", self.volumes), mock.patch.object(disk, "locked", lambda n: _nothing()), \
                mock.patch.object(disk, "rescan", lambda n: None), mock.patch.object(disk, "wait_for_volume", self.wait_for_volume), \
                mock.patch.object(disk, "remount", lambda letter, serial, seconds=0: None), \
                mock.patch.object(disk, "eject", lambda letter: (True, "")):
            yield


@contextmanager
def _nothing():
    yield


class FlowBase(unittest.TestCase):
    """旧卡：FAT32（文件）+ Linux + 新式的分区式虚拟系统（USER 里有一个文件）。有 android=True 时再加两个 Android 分区和 GPT。"""
    android = False

    def setUp(self):
        self.fake = FakeCards(self)
        ctx = self.fake.patched()
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.stage = self.fake.folder / "stage" / "NXToolbox 换卡"
        patch = mock.patch.object(api, "_stage_dir", lambda: self.stage)
        patch.start()
        self.addCleanup(patch.stop)
        api.set_option("verify", True)
        self.addCleanup(api.set_option, "verify", True)
        self.old = self._make_old(1, 1 * GB)
        self.old_digest = _digest(self.old["image"])

    def tearDown(self):
        if api.progress().get("running"):                                    # 测试失败时别让任务在后台接着跑
            api.stop()
            self.wait()

    # ---- 造旧卡 ----

    def _make_old(self, number: int, total: int) -> dict:
        card = self.fake.add(number, total, "旧卡")
        extras_size = LINUX_SECTORS + EMU_SECTORS + (sum(ANDROID_SECTORS) if self.android else 0)
        end = total - MB
        cursor = end - extras_size
        linux = layout.Partition(cursor, LINUX_SECTORS, layout.TYPE_LINUX, mbr_slot=1 if not self.android else -1)
        cursor += LINUX_SECTORS
        androids = []
        if self.android:
            for i, size in enumerate(ANDROID_SECTORS):
                androids.append(layout.Partition(cursor, size, 0))
                cursor += size
        emu = layout.Partition(cursor, EMU_SECTORS, layout.TYPE_EMUMMC, mbr_slot=2)
        fat = layout.Partition(0x8000, linux.start - 0x8000, layout.TYPE_FAT32, mbr_slot=0)
        mbr = [fat, emu]
        if self.android:
            mbr.append(layout.Partition(1, total - 1, layout.TYPE_GPT, mbr_slot=1))
            emu = layout.Partition(cursor, EMU_SECTORS, layout.TYPE_EMUMMC, mbr_slot=2)
        else:
            mbr.append(linux)
        device = clone.FileDevice(str(card["image"]), writable=True)
        try:
            device.write_at(0, layout.mbr_bytes(mbr))
            if self.android:
                parts = [(fat.start, fat.size, "hos_data"), (linux.start, linux.size, "l4t"),
                         *[(p.start, p.size, f"android{i}") for i, p in enumerate(androids)], (emu.start, emu.size, "emummc")]
                for sector, data in _gpt(total, parts):
                    device.write_at(sector * SECTOR, data)
            fat32.format_partition(device, fat.start, fat.size)
            self.linux_mark = os.urandom(MB * SECTOR)
            device.write_at(linux.start * SECTOR, self.linux_mark)
            device.write_at((linux.end - MB) * SECTOR, self.linux_mark)
            self.android_marks = []
            for p in androids:
                mark = os.urandom(SECTOR * 8)
                device.write_at(p.start * SECTOR, mark)
                self.android_marks.append(mark)
            # 虚拟系统：保护区 + BOOT0/1 + 系统镜像（GPT + "系统分区" + 加密的 USER）
            base = emu.start + layout.PROTECTIVE_SECTORS
            self.boot = os.urandom(layout.BOOT_SECTORS * SECTOR)
            device.write_at(base * SECTOR, self.boot)
            image = (base + layout.BOOT_SECTORS) * SECTOR
            for sector, data in _gpt_image().items():
                device.write_at(image + sector * SECTOR, data)
            self.system = os.urandom((USER_START - 34) * SECTOR)
            device.write_at(image + 34 * SECTOR, self.system)
            plain, self.user_file = _user_plain()
            userfs.Plain(device, image + USER_START * SECTOR, Xts(KEY[:16], KEY[16:])).write_units(0, plain)
        finally:
            device.close()
        root = card["root"]
        support.write(root, "switch/prod.keys", f"bis_key_02 = {KEY.hex()}\n")
        support.write(root, "atmosphere/package3", os.urandom(300_000))
        support.write(root, "bootloader/hekate_ipl.ini", "[config]\nautoboot=0\n")
        support.write(root, "Nintendo/Contents/registered/a.nca", os.urandom(2_000_000))
        support.write(root, "空的文件夹/中文 名字.txt", "你好")
        support.write(root, "emuMMC/RAW1/raw_based", struct.pack("<I", base))
        support.write(root, "emuMMC/RAW1/Nintendo/save.bin", os.urandom(5000))
        support.write(root, "emuMMC/emummc.ini", f"[emummc]\nenabled=1\nsector=0x{base:x}\npath=emuMMC/RAW1\nid=0x0000\n")
        # 文件式虚拟系统：在 FAT32 里，跟着文件一起搬
        support.write(root, "emuMMC/SD00/file_based", "")
        support.write(root, "emuMMC/SD00/eMMC/BOOT0", os.urandom(4 * MB * SECTOR // 64))
        support.write(root, "emuMMC/SD00/eMMC/00", os.urandom(3_000_000))
        (root / "System Volume Information").mkdir()
        support.write(root, "System Volume Information/IndexerVolumeGuid", "x")
        self.old_files = {k: v for k, v in _tree(root).items() if not k.startswith("System Volume Information")}
        self.emu_sector = base
        return card

    # ---- 走页面的那几步 ----

    def wait(self) -> dict:
        deadline = time.time() + TIMEOUT
        while time.time() < deadline:
            state = api.progress()
            if not state["running"]:
                return state
            time.sleep(0.05)
        self.fail("任务没有结束")

    def write_to(self, source: dict, target: dict) -> dict:
        checked = api.check(source, target["number"])
        self.assertTrue(checked.get("ok"), checked)
        started = api.start_write(source, target["number"], target["size"])
        self.assertTrue(started.get("ok"), started)
        self.assertEqual(started["steps"][0], migrate.STEP_FORMAT)
        state = self.wait()
        self.assertIsNone(state["error"], state["error"])
        self.assertFalse(state["cancelled"])
        return state["result"]

    # ---- 检查新卡 ----

    def assert_new_card(self, target: dict, result: dict) -> None:
        self.assertEqual(_digest(self.old["image"]), self.old_digest, "旧卡不能被改动")
        device = clone.FileDevice(str(target["image"]))
        try:
            card = layout.scan(device)
            self.assertEqual(card.fat.start, 0x8000)
            kinds = [card.kind(p) for p in card.extras]
            expect = ["linux"] + ["android"] * (len(ANDROID_SECTORS) if self.android else 0) + ["emummc"]
            self.assertEqual(kinds, expect)
            usable = target["size"] // SECTOR // layout.ALIGN_SECTORS * layout.ALIGN_SECTORS
            self.assertTrue(usable - 2 * MB < card.extras[-1].end <= usable - MB, "分区排在卡的末尾，至少留 1 MB")
            self.assertEqual(card.fat.end, card.extras[0].start, "多出来或少掉的空间都给 FAT32")
            self.assertEqual(bool(card.gpt_header), self.android)
            linux = card.extras[0]
            self.assertEqual(linux.size, LINUX_SECTORS)
            self.assertEqual(device.read_at(linux.start * SECTOR, MB * SECTOR), self.linux_mark)
            self.assertEqual(device.read_at((linux.end - MB) * SECTOR, MB * SECTOR), self.linux_mark)
            for part, mark in zip(card.extras[1:-1], self.android_marks):
                self.assertEqual(device.read_at(part.start * SECTOR, len(mark)), mark)
            self.assertEqual(len(card.emummcs), 1)
            emu = card.emummcs[0]
            self.assertEqual(emu.partition.size, EMU_SECTORS)
            self.assertEqual(emu.sector, emu.partition.start + layout.PROTECTIVE_SECTORS)
            base = emu.sector
            self.assertEqual(device.read_at(base * SECTOR, len(self.boot)), self.boot)
            image = (base + layout.BOOT_SECTORS) * SECTOR
            self.assertEqual(device.read_at(image + 34 * SECTOR, len(self.system)), self.system)
            new = userfs.Plain(device, image + USER_START * SECTOR, Xts(KEY[:16], KEY[16:]))
            fat = userfs.read_fat(new)
            chain = [c for first, n in FILE_RUNS for c in range(first, first + n)]
            got = b"".join(new.read(fat.offset(c), fat.cluster_bytes) for c in chain)[:len(self.user_file)]
            self.assertEqual(got, self.user_file, "虚拟系统里的文件要完整")
        finally:
            device.close()
        files = _tree(target["root"])
        changed = {"emuMMC/emummc.ini", "emuMMC/RAW1/raw_based"}
        self.assertEqual(set(files), set(self.old_files), "文件一个不多一个不少（System Volume Information 不搬）")
        for rel, digest in self.old_files.items():
            if rel not in changed:
                self.assertEqual(files[rel], digest, rel)
        root = target["root"]
        self.assertEqual(emucfg.ini_sector(root), base, "emummc.ini 指向新卡上的位置")
        self.assertEqual(struct.unpack("<I", (root / "emuMMC/RAW1/raw_based").read_bytes()[:4])[0], base)
        self.assertIn("enabled=1", (root / "emuMMC/emummc.ini").read_text(encoding="utf-8"))
        self.assertEqual(sorted(result["changed"]), sorted(changed))
        self.assertEqual(result["parts"], len(card.extras))
        self.assertEqual(result["fat_bytes"], card.fat.size * SECTOR)
        self.assertTrue(result["ejected"])


class CardToCardTest(FlowBase):
    def test_inspect_lists_partitions_as_they_are(self):
        info = api.inspect(1)
        self.assertNotIn("error", info)
        labels = [p["label"] for p in info["parts"]]
        self.assertEqual(labels, ["Linux", "虚拟系统（分区式）", "虚拟系统（文件式 · SD00）"])
        self.assertTrue(all(set(p) >= {"id", "kind", "label", "bytes"} for p in info["parts"]))
        self.assertFalse(any("resizable" in p or "min_bytes" in p for p in info["parts"]), "换卡不再算能调多少")
        self.assertLess(info["copy_bytes"], info["full_bytes"], "虚拟系统里空着的部分不用存")
        self.assertEqual(info["files"]["files"], len(self.old_files))

    def test_bigger_card(self):
        new = self.fake.add(2, 2 * GB, "新卡")
        result = self.write_to({"kind": "disk", "number": 1}, new)
        self.assert_new_card(new, result)
        self.assertGreater(result["fat_bytes"], self.old["size"] // 2)

    def test_smaller_card_that_still_fits(self):
        new = self.fake.add(2, 768 * MB, "小一点的新卡")
        result = self.write_to({"kind": "disk", "number": 1}, new)
        self.assert_new_card(new, result)

    def test_without_verifying(self):
        api.set_option("verify", False)
        new = self.fake.add(2, 2 * GB, "新卡")
        self.assertTrue(api.check({"kind": "disk", "number": 1}, 2).get("ok"))
        started = api.start_write({"kind": "disk", "number": 1}, 2, new["size"])
        self.assertNotIn(migrate.STEP_VERIFY, started["steps"])
        state = self.wait()
        self.assertIsNone(state["error"])
        self.assert_new_card(new, state["result"])

    def test_without_keys_copies_whole_emummc(self):
        (self.old["root"] / "switch/prod.keys").unlink()
        del self.old_files["switch/prod.keys"]
        new = self.fake.add(2, 2 * GB, "新卡")
        result = self.write_to({"kind": "disk", "number": 1}, new)
        self.assert_new_card(new, result)

    def test_card_too_small(self):
        self.fake.add(2, 600 * MB, "太小的卡")
        checked = api.check({"kind": "disk", "number": 1}, 2)
        self.assertRegex(checked.get("error", ""), "放不下|太小")

    def test_same_card_is_refused(self):
        self.assertIn("同一张", api.check({"kind": "disk", "number": 1}, 1).get("error", ""))

    def test_new_card_with_messy_partition_table(self):
        new = self.fake.add(2, 2 * GB, "用过的卡")
        device = clone.FileDevice(str(new["image"]), writable=True)
        device.write_at(0, os.urandom(SECTOR * 64))                          # 原来的分区表是乱的
        device.close()
        self.assert_new_card(new, self.write_to({"kind": "disk", "number": 1}, new))

    def test_stop_then_start_again(self):
        new = self.fake.add(2, 2 * GB, "新卡")
        real = fat32.format_partition

        def slow(*args, **kwargs):
            time.sleep(0.6)
            return real(*args, **kwargs)

        with mock.patch.object(fat32, "format_partition", slow):
            self.assertTrue(api.check({"kind": "disk", "number": 1}, 2).get("ok"))
            self.assertTrue(api.start_write({"kind": "disk", "number": 1}, 2, new["size"]).get("ok"))
            time.sleep(0.2)
            self.assertIn("error", api.start_write({"kind": "disk", "number": 1}, 2, new["size"]), "同时只能有一个任务")
            api.stop()
            state = self.wait()
        self.assertTrue(state["cancelled"])
        self.assertTrue(state["danger"], "新卡已经开始写了")
        self.assertEqual(_digest(self.old["image"]), self.old_digest)
        result = self.write_to({"kind": "disk", "number": 1}, new)
        self.assert_new_card(new, result)

    def test_new_card_pulled_out_before_start(self):
        new = self.fake.add(2, 2 * GB, "新卡")
        self.assertTrue(api.check({"kind": "disk", "number": 1}, 2).get("ok"))
        self.fake.plugged.discard(2)
        self.assertIn("error", api.check({"kind": "disk", "number": 1}, 2))
        started = api.start_write({"kind": "disk", "number": 1}, 2, new["size"])
        if started.get("ok"):
            self.assertIsNotNone(self.wait()["error"])

    def test_different_card_with_same_number_is_refused(self):
        new = self.fake.add(2, 2 * GB, "新卡")
        self.assertTrue(api.check({"kind": "disk", "number": 1}, 2).get("ok"))
        before = _digest(new["image"])
        started = api.start_write({"kind": "disk", "number": 1}, 2, new["size"] - GB * SECTOR)   # 确认时看到的不是这张
        if started.get("ok"):
            self.assertIn("不是同一张", self.wait()["error"])
        self.assertEqual(_digest(new["image"]), before, "没开始写")


class ThroughComputerTest(FlowBase):
    """只有一个读卡器：先存到电脑，拔掉旧卡，插上新卡，再从电脑写进去。"""

    def save(self) -> dict:
        stage = api.stage()
        self.assertFalse(stage["saved"])
        self.assertEqual(stage["problem"], "")
        started = api.start_save(1)
        self.assertTrue(started.get("ok"), started)
        state = self.wait()
        self.assertIsNone(state["error"], state["error"])
        self.assertTrue(state["result"]["saved"])
        saved = api.stage()["saved"]
        self.assertEqual(saved["name"], "旧卡")
        self.assertEqual(saved["files"]["files"], len(self.old_files))
        return saved

    def test_save_then_write(self):
        self.save()
        self.fake.plugged.discard(1)
        new = self.fake.add(2, 2 * GB, "新卡")
        result = self.write_to({"kind": "stage"}, new)
        self.assert_new_card(new, result)
        self.assertTrue(api.stage()["saved"], "写完之后电脑上那份还留着，确认没问题再删")
        api.discard()
        self.assertFalse(api.stage()["saved"])

    def test_old_card_still_plugged_is_not_a_target(self):
        self.save()
        self.assertIn("同一张", api.check({"kind": "stage"}, 1).get("error", ""))

    def test_save_twice_replaces(self):
        self.save()
        support.write(self.old["root"], "后来加的.txt", "1")
        self.old_files = {**self.old_files, "后来加的.txt": hashlib.md5(b"1").hexdigest()}
        started = api.start_save(1)
        self.assertTrue(started.get("ok"))
        self.assertIsNone(self.wait()["error"])
        self.assertEqual(api.stage()["saved"]["files"]["files"], len(self.old_files))
        self.fake.plugged.discard(1)
        new = self.fake.add(2, 2 * GB, "新卡")
        self.assert_new_card(new, self.write_to({"kind": "stage"}, new))

    def test_stop_while_saving_leaves_nothing_usable(self):
        real = migrate.copy_tree

        def slow(*args, **kwargs):
            time.sleep(0.6)
            return real(*args, **kwargs)

        with mock.patch.object(migrate, "copy_tree", slow):
            self.assertTrue(api.start_save(1).get("ok"))
            time.sleep(0.2)
            api.stop()
            state = self.wait()
        self.assertTrue(state["cancelled"])
        self.assertFalse(state["danger"], "存到电脑时停下，卡不受影响")
        self.assertFalse(api.stage()["saved"], "没存完的不能拿来写新卡")
        self.assertEqual(_digest(self.old["image"]), self.old_digest)
        self.save()


class AndroidCardTest(FlowBase):
    """有 Android 分区的卡（hekate 会多建一份 GPT）。"""
    android = True

    def test_bigger_card(self):
        new = self.fake.add(2, 2 * GB, "新卡")
        result = self.write_to({"kind": "disk", "number": 1}, new)
        self.assert_new_card(new, result)
        device = clone.FileDevice(str(new["image"]))
        try:
            card = layout.scan(device)
            names = [p.name for p in card.extras]
        finally:
            device.close()
        self.assertEqual(names, ["l4t", "android0", "android1", "emummc"], "GPT 里的名字原样带过去")

    def test_through_computer(self):
        started = api.start_save(1)
        self.assertTrue(started.get("ok"))
        self.assertIsNone(self.wait()["error"])
        self.fake.plugged.discard(1)
        new = self.fake.add(2, 1 * GB + 512 * MB, "新卡")
        self.assert_new_card(new, self.write_to({"kind": "stage"}, new))


if __name__ == "__main__":
    unittest.main()
