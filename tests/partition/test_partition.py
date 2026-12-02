"""换卡：认卡改用共用的 nxsdk.cards 之后，换卡这边的接口和读写部分还在、还对。

真正读写磁盘的测试要管理员身份和虚拟磁盘，不在这里跑。
"""

import ctypes
import os
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402

api = support.load_tool("partition")
from core import clone, disk, fat32, layout, migrate, userfs  # noqa: E402  （要在加载工具之后，core 才是换卡的）
from core.xts import UNIT, Xts  # noqa: E402
from nxsdk import cards  # noqa: E402

MB = 0x800


class DiskModuleTest(unittest.TestCase):
    def test_lists_same_disks_as_shared_module(self):
        self.assertEqual([d["number"] for d in api.cards()], [d["number"] for d in cards.card_disks()])

    def test_shared_names_still_reachable(self):
        for name in ("volumes", "volume_serial", "disk_path", "BUS_VIRTUAL", "list_disks", "open_disk", "locked",
                     "rescan", "wait_for_volume", "DiskError"):
            self.assertTrue(hasattr(disk, name), name)
        self.assertEqual(disk.disk_path(3), "\\\\.\\PhysicalDrive3")

    def test_no_card_found_for_missing_disk(self):
        self.assertIn("error", api.inspect(999))


class LayoutOnImageTest(unittest.TestCase):
    """在一个稀疏的镜像文件上建 FAT32，再让换卡认出来，确认读写部分没被改坏。"""

    def test_format_and_scan(self):
        folder = support.temp_dir(self, "nxpart_")
        path = folder / "card.img"
        total = 1024 * MB
        open(path, "wb").close()
        subprocess.run(["fsutil", "sparse", "setflag", str(path)], capture_output=True, check=True)   # 稀疏文件，不真的占磁盘
        with open(path, "r+b") as f:
            f.truncate(total * 512)
        device = clone.FileDevice(str(path), writable=True)
        try:
            fat = layout.Partition(0x8000, total - 0x8000 - MB, layout.TYPE_FAT32, mbr_slot=0)
            device.write_at(0, layout.mbr_bytes([fat]))
            info = fat32.format_partition(device, fat.start, fat.size)
            self.assertIn("serial", info)
            card = layout.scan(device)
            self.assertEqual(card.fat.start, 0x8000)
            self.assertEqual(card.extras, [])
            plan = layout.plan(2048 * MB, card)
            self.assertEqual(plan.fat.start, 0x8000)
        finally:
            device.close()


# ---- 大小没变的分区式虚拟系统：只复制有内容的部分 ----

SECTOR = 512
KEY = bytes(range(32))                                   # 假的 bis_key_02：前 16 字节加密、后 16 字节调整值
PER_CLUSTER, RESERVED, FATS, FAT_SECTORS = 32, 32, 2, 32 # 16 KB 的簇，和 Switch 一样
USER_SECTORS = 32 * MB                                   # 32 MB 的 USER
USER_START = 2 * MB                                      # 镜像里 USER 前面放 1 MB 多一点的"系统分区"
IMAGE_SECTORS = USER_START + USER_SECTORS + userfs.GPT_SECTORS
PART_SECTORS = layout.BOOT_SECTORS + IMAGE_SECTORS       # 虚拟系统从分区开头开始（没有保护区）
FILE_RUNS = [(10, 3), (1500, 2)]                         # 一个文件分在两段：簇 10~12、1500~1501
GARBAGE = 0xA5


class Mem:
    """内存里的设备。writes 记下写过哪些位置。"""

    def __init__(self, size: int, fill: int = 0) -> None:
        self.data = bytearray([fill]) * size
        self.writes: list[tuple[int, int]] = []

    def read_at(self, offset: int, length: int) -> bytes:
        return bytes(self.data[offset:offset + length])

    def write_at(self, offset: int, data: bytes) -> None:
        self.data[offset:offset + len(data)] = data
        self.writes.append((offset, len(data)))

    def flush(self) -> None:
        pass


def _gpt_image() -> dict[int, bytes]:
    """镜像里的分区表：只有一项 USER，在最后。(扇区, 内容)。"""
    entries = bytearray(32 * SECTOR)
    struct.pack_into("<QQ", entries, 32, USER_START, USER_START + USER_SECTORS - 1)
    entries[56:64] = "USER".encode("utf-16-le")
    header = bytearray(SECTOR)
    header[:8] = b"EFI PART"
    struct.pack_into("<I", header, 0x0C, 92)
    struct.pack_into("<Q", header, 0x20, IMAGE_SECTORS - 1)
    struct.pack_into("<QII", header, 0x48, 2, 128, 128)
    backup = bytearray(b"backup-gpt") * (userfs.GPT_SECTORS * SECTOR // 10) + bytearray(userfs.GPT_SECTORS * SECTOR % 10)
    return {0: b"\x55" * SECTOR, 1: bytes(header), 2: bytes(entries), IMAGE_SECTORS - userfs.GPT_SECTORS: bytes(backup)}


def _user_plain() -> tuple[bytes, bytes]:
    """USER 的明文和里面那个文件的内容。"""
    data_start = RESERVED + FATS * FAT_SECTORS
    clusters = (USER_SECTORS - data_start) // PER_CLUSTER
    user = bytearray(USER_SECTORS * SECTOR)
    boot = bytearray(SECTOR)
    boot[11:13], boot[13], boot[14:16], boot[16] = struct.pack("<H", SECTOR), PER_CLUSTER, struct.pack("<H", RESERVED), FATS
    struct.pack_into("<II", boot, 32, USER_SECTORS, FAT_SECTORS)
    struct.pack_into("<IHH", boot, 44, 2, 1, 6)
    boot[82:90], boot[510:512] = b"FAT32   ", b"\x55\xAA"
    user[:SECTOR] = boot
    table = [0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF] + [0] * (clusters - 1)   # 簇 2 是根目录
    chain = [c for first, n in FILE_RUNS for c in range(first, first + n)]
    for a, b in zip(chain, chain[1:] + [0x0FFFFFFF]):
        table[a] = b
    fat = struct.pack(f"<{len(table)}I", *table).ljust(FAT_SECTORS * SECTOR, b"\0")
    for i in range(FATS):
        user[(RESERVED + i * FAT_SECTORS) * SECTOR:(RESERVED + (i + 1) * FAT_SECTORS) * SECTOR] = fat
    cluster_bytes = PER_CLUSTER * SECTOR
    content = os.urandom(len(chain) * cluster_bytes - 100)
    entry = bytearray(b"A       BIN") + bytes(21)
    entry[11] = 0x20
    struct.pack_into("<H", entry, 20, chain[0] >> 16)
    struct.pack_into("<H", entry, 26, chain[0] & 0xFFFF)
    struct.pack_into("<I", entry, 28, len(content))
    offset = lambda c: (data_start + (c - 2) * PER_CLUSTER) * SECTOR      # noqa: E731
    user[offset(2):offset(2) + 32] = entry
    padded = content.ljust(len(chain) * cluster_bytes, b"\0")
    for i, c in enumerate(chain):
        user[offset(c):offset(c) + cluster_bytes] = padded[i * cluster_bytes:(i + 1) * cluster_bytes]
    return bytes(user), content


class SparseEmummcCopyTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_dir(self, "nxemu_")
        support.write(self.root, "switch/prod.keys", f"bis_key_02 = {KEY.hex()}\n")
        self.xts = Xts(KEY[:16], KEY[16:])
        source = Mem(PART_SECTORS * SECTOR)
        source.data[:layout.BOOT_SECTORS * SECTOR] = os.urandom(layout.BOOT_SECTORS * SECTOR)     # BOOT0/1
        image = layout.BOOT_SECTORS * SECTOR
        for sector, data in _gpt_image().items():
            source.write_at(image + sector * SECTOR, data)
        source.data[image + 34 * SECTOR:image + USER_START * SECTOR] = os.urandom((USER_START - 34) * SECTOR)  # "系统分区"
        plain, self.content = _user_plain()
        userfs.Plain(source, image + USER_START * SECTOR, self.xts).write_units(0, plain)
        self.source_dev = source
        part = layout.Partition(0x100000, PART_SECTORS, layout.TYPE_EMUMMC, mbr_slot=1)
        fat = layout.Partition(0x8000, 0x10000, layout.TYPE_FAT32, mbr_slot=0)
        self.card = layout.Card(0x200000, fat, [part], [layout.RawEmummc(part, part.start, PART_SECTORS)], bytes(SECTOR))
        self.source = SimpleNamespace(card=self.card, root=self.root, open_part=lambda index: (source, 0), name="旧卡",
                                      number=1, close=lambda: None)
        self.target_start = 7 * MB * SECTOR
        self.plan = SimpleNamespace(moves=[layout.Move(part, 7 * MB, PART_SECTORS, PART_SECTORS, "emummc")])
        self.notes = []
        self.job = SimpleNamespace(check=lambda: None, progress=lambda *a: None, note=self.notes.append, step=lambda *a, **k: None)

    def _new_card(self):
        return Mem(self.target_start + PART_SECTORS * SECTOR + MB * SECTOR, fill=GARBAGE)

    def test_only_used_parts_are_copied_and_card_reads_back(self):
        target = self._new_card()
        migrate.write_partitions(self.job, self.source, self.plan, target, verify=False)
        ranges = migrate.used_ranges(self.source, 0, PART_SECTORS)
        copied = sum(n for _, n in ranges)
        self.assertLess(copied, PART_SECTORS * SECTOR // 2, "空簇应该被跳过")
        for start, n in ranges:                                           # 有内容的部分一字不差
            self.assertEqual(target.read_at(self.target_start + start, n), self.source_dev.read_at(start, n))
        image = layout.BOOT_SECTORS * SECTOR
        user = image + USER_START * SECTOR
        data_start = (RESERVED + FATS * FAT_SECTORS) * SECTOR
        gap = user + data_start + 100 * PER_CLUSTER * SECTOR                # 两段文件中间的空簇：没写，还是新卡原来的样子
        self.assertEqual(target.read_at(self.target_start + gap, UNIT), bytes([GARBAGE]) * UNIT)
        tail = image + (IMAGE_SECTORS - userfs.GPT_SECTORS) * SECTOR      # 镜像末尾的备份分区表搬了
        self.assertEqual(target.read_at(self.target_start + tail, 10), b"backup-gpt")
        new = userfs.Plain(target, self.target_start + user, self.xts)    # 在新卡上解密读出那个文件
        fat = userfs.read_fat(new)
        chain = [c for first, n in FILE_RUNS for c in range(first, first + n)]
        got = b"".join(new.read(fat.offset(c), fat.cluster_bytes) for c in chain)[:len(self.content)]
        self.assertEqual(got, self.content)
        self.assertTrue(any("没有复制" in n for n in self.notes), self.notes)

    def test_without_keys_copies_everything(self):
        (self.root / "switch" / "prod.keys").unlink()
        target = self._new_card()
        migrate.write_partitions(self.job, self.source, self.plan, target, verify=False)
        self.assertEqual(target.read_at(self.target_start, PART_SECTORS * SECTOR), bytes(self.source_dev.data))

    def test_bad_write_is_caught(self):
        target = self._new_card()
        write = target.write_at

        def flaky(offset, data):                                          # 新卡把一段文件内容写坏了
            if offset > self.target_start + layout.BOOT_SECTORS * SECTOR + USER_START * SECTOR + 1024 * 1024:
                data = bytes([data[0] ^ 1]) + data[1:]
            write(offset, data)

        target.write_at = flaky
        with self.assertRaises(migrate.MigrateError):
            migrate.write_partitions(self.job, self.source, self.plan, target, verify=False)

    def _read_file_on(self, target):
        new = userfs.Plain(target, self.target_start + (layout.BOOT_SECTORS + USER_START) * SECTOR, self.xts)
        fat = userfs.read_fat(new)
        chain = [c for first, n in FILE_RUNS for c in range(first, first + n)]
        return b"".join(new.read(fat.offset(c), fat.cluster_bytes) for c in chain)[:len(self.content)]

    def test_save_to_pc_keeps_only_used_parts_in_a_sparse_file_and_writes_back(self):
        support.write(self.root, "atmosphere/config/a.ini", "x=1")
        folder = support.temp_dir(self, "nxstage_") / "stage"
        with mock.patch.object(migrate, "DiskSource", lambda number: self.source), \
                mock.patch.object(migrate, "_find_disk", lambda number: {"number": number, "size": self.card.total * SECTOR}):
            result = migrate.save(self.job, 1, folder, verify=True)
        self.assertTrue(result["saved"])
        part = folder / "part_0.bin"
        self.assertEqual(part.stat().st_size, PART_SECTORS * SECTOR)
        if disk.folder_volume(folder)["sparse"]:                         # NTFS 上空的地方不占空间
            high = ctypes.c_ulong(0)
            low = ctypes.windll.kernel32.GetCompressedFileSizeW(str(part), ctypes.byref(high))
            self.assertLess((high.value << 32) | low, PART_SECTORS * SECTOR // 2)
        summary = migrate.stage_summary(folder)
        self.assertLess(summary["copy_bytes"], summary["full_bytes"])
        staged = migrate.StagedSource(folder)                            # 从电脑上存的这份写到新卡
        try:
            target = self._new_card()
            migrate.write_partitions(self.job, staged, self.plan, target, verify=False)
        finally:
            staged.close()
        self.assertEqual(self._read_file_on(target), self.content)
        self.assertTrue(any("没有复制" in n for n in self.notes), self.notes)

    def test_saved_copy_that_was_damaged_is_caught(self):
        folder = support.temp_dir(self, "nxstage_") / "stage"
        real_copy = migrate.copy_ranges

        def damaged(reader, offset, target, target_offset, ranges, tick):  # 电脑硬盘把存下来的内容写坏了
            digests = real_copy(reader, offset, target, target_offset, ranges, tick)
            start, size = ranges[-1]
            target.write_at(target_offset + start, b"\xff" * 16)
            target.flush()
            return digests

        with mock.patch.object(migrate, "DiskSource", lambda number: self.source), \
                mock.patch.object(migrate, "_find_disk", lambda number: {"number": number, "size": self.card.total * SECTOR}), \
                mock.patch.object(migrate, "copy_ranges", damaged):
            with self.assertRaises(migrate.MigrateError):
                migrate.save(self.job, 1, folder, verify=True)

    def test_ranges_are_sorted_merged_and_clipped(self):
        ranges = migrate.used_ranges(self.source, 0, PART_SECTORS)
        self.assertEqual(ranges[0][0], 0)
        self.assertTrue(all(a[0] + a[1] + migrate.RANGE_MERGE < b[0] for a, b in zip(ranges, ranges[1:])))
        self.assertLessEqual(ranges[-1][0] + ranges[-1][1], PART_SECTORS * SECTOR)
        clipped = migrate.used_ranges(self.source, 0, PART_SECTORS - userfs.GPT_SECTORS)
        self.assertLessEqual(clipped[-1][0] + clipped[-1][1], (PART_SECTORS - userfs.GPT_SECTORS) * SECTOR)


class UncachedReadTest(unittest.TestCase):
    """核对用的读取：绕过 Windows 缓存，位置和长度不用对齐。"""

    def test_reads_match_normal_reads(self):
        folder = support.temp_dir(self, "nxraw_")
        data = os.urandom(clone.CHUNK + 12345)
        path = folder / "a.bin"
        path.write_bytes(data)
        with clone.UncachedFile(str(path)) as f:
            self.assertEqual(f.read_at(0, 100), data[:100])
            self.assertEqual(f.read_at(4095, 9000), data[4095:13095])
            self.assertEqual(f.read_at(5, clone.CHUNK + 100), data[5:clone.CHUNK + 105])     # 跨过一次读的上限
            self.assertEqual(f.read_at(len(data) - 10, 100), data[-10:])                   # 读到末尾就短一些
            self.assertEqual(f.read_at(len(data) + 4096, 10), b"")

    def test_stage_folder_volume_is_known(self):
        info = disk.folder_volume(support.temp_dir(self, "nxvol_") / "not" / "made" / "yet")
        self.assertTrue(info["fs"])
        self.assertIsNone(migrate.stage_problem(support.temp_dir(self, "nxvol_")))


if __name__ == "__main__":
    unittest.main()
