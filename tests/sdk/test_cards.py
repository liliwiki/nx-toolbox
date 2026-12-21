"""共用的存储卡识别（nxsdk/cards.py）。"""

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxsdk import cards  # noqa: E402


def descriptor_bytes(removable: bool, bus: int, vendor: str = "", product: str = "") -> bytes:
    """照 STORAGE_DEVICE_DESCRIPTOR 的样子拼一段，字符串放在结构体后面。"""
    head = bytearray(40)
    tail = b""
    offsets = []
    for text in (vendor, product):
        if text:
            offsets.append(len(head) + len(tail))
            tail += text.encode("ascii") + b"\0"
        else:
            offsets.append(0)
    struct.pack_into("<II", head, 0, 1, len(head) + len(tail))
    head[10] = int(removable)
    struct.pack_into("<II", head, 12, *offsets)
    struct.pack_into("<I", head, 28, bus)
    return bytes(head) + tail


class DescriptorTest(unittest.TestCase):
    def test_parse(self):
        desc = cards.parse_descriptor(descriptor_bytes(True, cards.BUS_USB, "Generic", "SD/MMC Reader"))
        self.assertEqual(desc, cards.Descriptor(True, cards.BUS_USB, "Generic", "SD/MMC Reader"))
        self.assertEqual(desc.name, "Generic SD/MMC Reader")

    def test_name_falls_back(self):
        self.assertEqual(cards.parse_descriptor(descriptor_bytes(True, cards.BUS_USB)).name, "存储卡")

    def test_too_short(self):
        self.assertIsNone(cards.parse_descriptor(b"\0" * 20))
        self.assertIsNone(cards.parse_descriptor(None))


class WhatCountsAsCardTest(unittest.TestCase):
    def check(self, removable, bus, expected, include_virtual=False):
        desc = cards.parse_descriptor(descriptor_bytes(removable, bus))
        self.assertEqual(cards.is_card_device(desc, include_virtual), expected, (removable, bus))

    def test_card_reader_and_usb_stick(self):
        self.check(True, cards.BUS_USB, True)

    def test_builtin_sd_slot_reported_fixed(self):
        """笔记本自带的读卡器常报成不可移动，但总线是 SD/MMC。"""
        self.check(False, cards.BUS_SD, True)
        self.check(False, cards.BUS_MMC, True)

    def test_usb_hard_drive_is_not_a_card(self):
        self.check(False, cards.BUS_USB, False)

    def test_internal_disks_are_not_cards(self):
        for bus in (3, 11, 17):          # ATA、SATA、NVMe
            self.check(False, bus, False)

    def test_virtual_disks_only_for_tests(self):
        self.check(False, cards.BUS_VIRTUAL, False)
        self.check(False, cards.BUS_VIRTUAL, True, include_virtual=True)

    def test_nothing_known(self):
        self.assertFalse(cards.is_card_device(None))


READER = cards.Descriptor(True, cards.BUS_USB, "Generic", "SD/MMC Reader")
HEKATE_SD, HEKATE_GPP, HEKATE_BOOT = (cards.Descriptor(True, cards.BUS_USB, "hekate", p) for p in ("SD RAW", "eMMC GPP", "eMMC BOOT0"))
MB, TOTAL = support.MB_SECTORS, 400 * support.MB_SECTORS
EMUSD = [("emusd_mbr", MB), ("emusd", 64 * MB)]


class WhichDiskIsTheConsoleTest(unittest.TestCase):
    """主机的 eMMC 和存储卡都报成可移动磁盘，要靠里面的分区分开。全部用内存里的假磁盘。"""

    def parts(self, tables: dict[int, bytes], total: int = TOTAL) -> list[str]:
        def read_at(offset: int, length: int) -> bytes:
            self.assertEqual((offset % 512, length % 512), (0, 0), "整块磁盘只能按扇区读")
            data = bytearray(length)
            for sector, content in tables.items():
                at = sector * 512 - offset
                if -len(content) < at < length:
                    piece = content[max(0, -at):length - at]
                    data[max(0, at):max(0, at) + len(piece)] = piece
            return bytes(data)
        return cards.switch_system_parts(read_at, total * 512)

    def test_plain_gpp(self):
        self.assertEqual(self.parts(support.emmc_tables(TOTAL)), list(support.HOS_PARTS))

    def test_gpp_with_everything_hekate_pro_can_add(self):
        extras = [("l4t", 16 * MB), ("boot", MB), ("super", 16 * MB), ("userdata", 16 * MB), ("emummc", 16 * MB),
                  ("hos_data", 16 * MB), *EMUSD, ("emusd_mbr2", MB), ("emusd2", 16 * MB)]
        self.assertEqual(self.parts(support.emmc_tables(TOTAL, extras)), list(support.HOS_PARTS))

    def test_damaged_table_falls_back_to_the_copy_at_the_end(self):
        tables = support.emmc_tables(TOTAL, EMUSD)
        for sector in (0, 1, 2):
            del tables[sector]
        self.assertEqual(self.parts(tables), list(support.HOS_PARTS))

    def test_ordinary_cards(self):
        fat = (0x0C, 0x8000, 100 * MB)
        android = [(0x8000, 100 * MB, "hos_data"), (0x8000 + 100 * MB, 16 * MB, "l4t"), (0x8000 + 116 * MB, MB, "boot"),
                   (0x8000 + 117 * MB, 16 * MB, "super"), (0x8000 + 133 * MB, 16 * MB, "userdata"), (0x8000 + 149 * MB, 16 * MB, "emummc")]
        start = 0x8000 + 100 * MB                       # 分区式虚拟系统：里面有一整套正版系统的分区表
        inner = {start + 0x8000 + 0x4000 + sector: data for sector, data in support.emmc_tables(100 * MB).items() if sector < 100 * MB - 40}
        cases = {
            "空白卡": {}, "只有 FAT32": {0: support.mbr([fat])},
            "分区式虚拟系统": {0: support.mbr([fat, (0xE0, start, 200 * MB)]), **inner},
            "安卓加虚拟系统": {0: support.mbr([fat, (0xEE, 1, 0xFFFFFFFF)]), **support.gpt_tables(TOTAL, android)},
            "电脑分的 GPT": {0: support.mbr([(0xEE, 1, 0xFFFFFFFF)]), **support.gpt_tables(TOTAL, [(0x800, 200 * MB, "Basic data partition")])},
            "只是有个分区叫 USER": support.gpt_tables(TOTAL, [(0x800, 200 * MB, "USER")]),
        }
        for name, tables in cases.items():
            for desc in (READER, HEKATE_SD):
                with self.subTest(name=name, disk=desc.name):
                    found = self.parts(tables)
                    self.assertEqual(found, [])
                    self.assertEqual((cards.no_wipe_reason(desc, found), cards.no_source_reason(desc, found)), ("", ""))

    def test_reasons(self):
        for desc in (READER, HEKATE_GPP, HEKATE_BOOT):            # eMMC 拆下来接读卡器也认得出；虚拟系统的 GPP 会报成 BOOT0
            self.assertIn("系统分区", cards.no_wipe_reason(desc, ["PRODINFO"]))
            self.assertTrue(cards.no_source_reason(desc, ["PRODINFO"]))
        # 分区表全坏了、或者只连了一个 EMUSD：看不到系统分区，照样不能清空
        self.assertTrue(cards.no_wipe_reason(HEKATE_GPP, []))
        self.assertTrue(cards.no_wipe_reason(HEKATE_BOOT, []))
        self.assertEqual(cards.no_source_reason(HEKATE_GPP, []), "", "单独连出来的 EMUSD 可以搬到存储卡上")

    def test_tiny_disk(self):
        self.assertEqual(cards.switch_system_parts(lambda offset, length: b"", 512), [])


class PlaceTest(unittest.TestCase):
    """换包、美化按盘符工作：在 EMUSD 里要写清楚，普通卡什么都不写。"""

    def place(self, desc, label="EMUSD", offset=30 << 30):
        volume = {"guid": "", "disk": 9, "offset": offset, "length": 1, "letter": "X:\\"}
        with mock.patch.object(cards, "descriptor", lambda path: desc), mock.patch.object(cards, "volumes", lambda: [volume]), \
                mock.patch.object(cards, "volume_info", lambda root: (label, "FAT32")):
            return cards.drive_place("X:\\"), cards.drive_is_boot_area("X:\\")

    def test_ordinary_card_says_nothing(self):
        for desc in (READER, HEKATE_SD, None):
            self.assertEqual(self.place(desc), ("", False))

    def test_emusd(self):
        self.assertEqual(self.place(HEKATE_GPP), ("主机 eMMC 里的 EMUSD，不是存储卡", False))
        self.assertIn("EMUSD2", self.place(HEKATE_GPP, "emusd2")[0])
        self.assertIn("FAT32 分区", self.place(HEKATE_GPP, "SWITCH EMMC")[0])
        self.assertIn("单独连出来的 EMUSD", self.place(HEKATE_GPP, offset=1 << 20)[0])

    def test_boot_area(self):
        self.assertEqual(self.place(HEKATE_BOOT), ("主机 eMMC 的启动区", True))


class EjectTest(unittest.TestCase):
    """弹出的是整个设备：eMMC 上有两个 EMUSD 时，另一个也要先锁住。全部是假的句柄。"""

    def eject(self, letters: dict[str, int], busy: set[str] = frozenset(), force: bool = False):
        done = []

        def ioctl(handle, code, *args, **kwargs):
            if code == cards.FSCTL_LOCK_VOLUME and handle in busy:
                return None
            done.append((handle, code))
            return b""

        found = [{"guid": "", "disk": disk, "offset": 0, "length": 1, "letter": letter + "\\"} for letter, disk in letters.items()]
        flush = mock.Mock()
        with mock.patch.object(cards, "open_device", lambda path, access=0: path[-2:]), mock.patch.object(cards, "ioctl", ioctl), \
                mock.patch.object(cards, "close", lambda handle: None), mock.patch.object(cards, "volumes", lambda: found), \
                mock.patch.object(cards, "_k32", flush), mock.patch.object(cards, "LOCK_WAIT", 0):
            return cards.eject_volume("X:\\", force), done

    def test_plain_card_only_touches_itself(self):
        result, done = self.eject({"X:": 3, "Y:": 4})
        self.assertTrue(result["ok"])
        self.assertEqual({handle for handle, _ in done}, {"X:"})

    def test_second_volume_on_the_same_disk(self):
        result, done = self.eject({"X:": 3, "Y:": 3})
        self.assertTrue(result["ok"])
        self.assertIn(("Y:", cards.FSCTL_DISMOUNT_VOLUME), done)

    def test_second_volume_in_use(self):
        result, done = self.eject({"X:": 3, "Y:": 3}, busy={"Y:"})
        self.assertEqual((result["ok"], result["busy"]), (False, True))
        self.assertIn("Y:", result["message"])
        self.assertNotIn(("X:", cards._IOCTL_STORAGE_EJECT_MEDIA), done)
        self.assertTrue(self.eject({"X:": 3, "Y:": 3}, busy={"Y:"}, force=True)[0]["ok"])


class ThisComputerTest(unittest.TestCase):
    """在真机上跑：系统盘无论如何都不能被当成卡。"""

    def test_system_drive_is_never_a_card(self):
        self.assertFalse(cards.drive_is_card(cards.system_letter()))
        self.assertNotIn(cards.system_letter(), cards.card_letters())

    def test_system_disk_not_listed(self):
        system = {v["disk"] for v in cards.volumes() if v["letter"].upper() == cards.system_letter()}
        self.assertTrue(system, "应该能找到系统盘所在的磁盘")
        self.assertFalse(system & {d["number"] for d in cards.card_disks()})

    def test_volume_serial_and_info(self):
        self.assertIsNotNone(cards.volume_serial(cards.system_letter()))
        self.assertTrue(cards.volume_info(cards.system_letter())[1])      # 文件系统名，像 NTFS

    def test_not_a_drive(self):
        self.assertFalse(cards.drive_is_card("folder"))


class PcReasonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = support.temp_dir(self, "nxcards_")

    def test_plain_folder_is_fine(self):
        self.assertIsNone(cards.pc_reason(str(self.tmp)))

    def test_system_drive_root(self):
        self.assertIn("系统盘", cards.pc_reason(cards.system_letter()))

    def test_folder_with_windows_markers(self):
        for name in ("Windows", "Program Files", "pagefile.sys"):
            with self.subTest(name=name):
                folder = self.tmp / name.replace(" ", "_")
                (folder / name).mkdir(parents=True)
                self.assertIn("电脑硬盘", cards.pc_reason(str(folder)))

    def test_folder_holding_user_profile(self):
        """选到了 C:\\Users 这种层级，里面有用户文件夹。"""
        profile = os.environ.get("USERPROFILE")
        if not profile:
            self.skipTest("没有 USERPROFILE")
        self.assertIsNotNone(cards.pc_reason(str(Path(profile).parent)))

    def test_eject_folder_refused(self):
        ok, message = cards.eject(str(self.tmp))
        self.assertFalse(ok)
        self.assertIn("文件夹", message)


if __name__ == "__main__":
    unittest.main()
