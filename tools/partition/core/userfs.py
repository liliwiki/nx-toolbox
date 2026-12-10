"""虚拟系统里的 USER 分区：找出用着的簇（换卡只搬有内容的部分），搬完之后检查。

USER 是加密的 FAT32（密钥是 prod.keys 里的 bis_key_03）。旧卡只读。
"""

from __future__ import annotations

import re
import struct
from array import array
from dataclasses import dataclass
from pathlib import Path

from core.xts import UNIT, Xts
from nxsdk.api import Cancelled  # noqa: F401  （job.check 会抛出它，这里不拦）

SECTOR = 512
KEY_FILE = "switch/prod.keys"
KEY_NAMES = ("bis_key_03", "bis_key_02")           # SYSTEM 和 USER 用的是同一把
GPT_SECTORS = 33                                   # GPT 备份占的扇区：32 个表项扇区 + 1 个头
BOOT_SECTORS = 0x4000
FIRST_CLUSTER = 2
EOC_MIN, BAD = 0x0FFFFFF8, 0x0FFFFFF7
ENTRY_MASK = 0x0FFFFFFF
_ATTR_LFN, _ATTR_VOLUME, _ATTR_DIR = 0x0F, 0x08, 0x10


class UserError(Exception):
    """文字直接给用户看。"""


def read_keys(card_root: Path) -> tuple[bytes, bytes] | None:
    """从卡上的 prod.keys 里取 USER 分区的密钥：(加密用的, 调整值用的)。"""
    try:
        text = (Path(card_root) / KEY_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for name in KEY_NAMES:
        match = re.search(rf"^\s*{name}\s*=\s*([0-9a-fA-F]{{64}})\s*$", text, re.MULTILINE)
        if match:
            key = bytes.fromhex(match.group(1))
            return key[:16], key[16:]
    return None


# ---- 系统镜像里的分区表 ----

@dataclass(frozen=True)
class Nand:
    """虚拟系统里的系统镜像。offset 是它在设备上的起点（字节）。"""
    offset: int
    sectors: int             # 镜像一共多少扇区
    mbr: bytes
    header: bytes
    entries: bytes
    user_slot: int
    user_start: int          # USER 在镜像里的起点（扇区）
    user_sectors: int


def read_nand(device, offset: int) -> Nand:
    header = device.read_at(offset + SECTOR, SECTOR)
    if header[:8] != b"EFI PART":
        raise UserError("虚拟系统里的分区表读不出来")
    last_lba = struct.unpack_from("<Q", header, 0x20)[0]
    table_lba, count, entry_size = struct.unpack_from("<QII", header, 0x48)
    if entry_size != 128 or not 0 < count <= 128:
        raise UserError("虚拟系统里的分区表格式不常见")
    entries = device.read_at(offset + table_lba * SECTOR, 32 * SECTOR)
    for slot in range(count):
        entry = entries[slot * 128:(slot + 1) * 128]
        if entry[56:64] == "USER".encode("utf-16-le"):
            first, last = struct.unpack_from("<QQ", entry, 32)
            # 主机内部存储分过安卓区的话，表里会留着安卓分区的记录，位置在镜像外面，不算数（hekate 也是留着不管）
            if any(first < struct.unpack_from("<Q", entries, s * 128 + 32)[0] <= last_lba for s in range(count)):
                raise UserError("USER 不是虚拟系统里的最后一个分区，现在处理不了")
            return Nand(offset, last_lba + 1, device.read_at(offset, SECTOR), header, entries, slot, first, last - first + 1)
    raise UserError("虚拟系统里没有找到 USER 分区")


# ---- 解密之后的 USER ----

class Plain:
    """按明文读写 USER。base 是 USER 在设备上的起点（字节）。读写的位置和长度不用对齐。"""

    def __init__(self, device, base: int, xts: Xts) -> None:
        self._device, self._base, self._xts = device, base, xts

    def read(self, offset: int, length: int) -> bytes:
        first, last = offset // UNIT, (offset + length + UNIT - 1) // UNIT
        raw = self._device.read_at(self._base + first * UNIT, (last - first) * UNIT)
        if len(raw) != (last - first) * UNIT:
            raise OSError("读到一半读不出来了，卡可能松了或者有坏块")
        plain = self._xts.decrypt(first, raw)
        return plain[offset - first * UNIT:offset - first * UNIT + length]

    def write_units(self, first: int, data: bytes) -> None:
        self._device.write_at(self._base + first * UNIT, self._xts.encrypt(first, data))


@dataclass
class Fat:
    boot: bytes
    reserved: int            # 保留扇区数
    fats: int
    fat_sectors: int
    per_cluster: int         # 每簇扇区数
    total: int               # USER 的扇区数（文件系统自己记的）
    root: int
    info_sector: int
    backup_sector: int
    table: array             # 每个簇的 FAT 项

    @property
    def data_start(self) -> int:
        return self.reserved + self.fats * self.fat_sectors

    @property
    def clusters(self) -> int:
        return (self.total - self.data_start) // self.per_cluster

    @property
    def cluster_bytes(self) -> int:
        return self.per_cluster * SECTOR

    def used(self) -> list[int]:
        limit = min(self.clusters + FIRST_CLUSTER, len(self.table))
        return [c for c in range(FIRST_CLUSTER, limit) if self.table[c] & ENTRY_MASK]

    def offset(self, cluster: int) -> int:
        return (self.data_start + (cluster - FIRST_CLUSTER) * self.per_cluster) * SECTOR


def read_fat(plain: Plain) -> Fat:
    boot = plain.read(0, SECTOR)
    if boot[510:512] != b"\x55\xAA" or boot[82:87] != b"FAT32" or struct.unpack_from("<H", boot, 11)[0] != SECTOR:
        raise UserError("用卡上的密钥解不开这个虚拟系统。prod.keys 可能是别的机器的，或者是很久以前导出的")
    per_cluster, reserved, fats = boot[13], struct.unpack_from("<H", boot, 14)[0], boot[16]
    total, fat_sectors = struct.unpack_from("<I", boot, 32)[0], struct.unpack_from("<I", boot, 36)[0]
    root, info_sector, backup_sector = struct.unpack_from("<IHH", boot, 44)
    if not (per_cluster and reserved and fats and total and fat_sectors):
        raise UserError("USER 分区的文件系统读不懂")
    table = array("I")
    table.frombytes(plain.read(reserved * SECTOR, fat_sectors * SECTOR))
    return Fat(boot, reserved, fats, fat_sectors, per_cluster, total, root, info_sector, backup_sector, table)


# ---- 搬完之后检查 ----

def _chain(fat: Fat, first: int, limit: int):
    seen = 0
    while FIRST_CLUSTER <= first < len(fat.table) and seen <= limit:
        yield first
        first = fat.table[first] & ENTRY_MASK
        seen += 1
        if first >= BAD:
            return
    if seen > limit:
        raise UserError("USER 里的文件系统有环，可能已经损坏")


def check_tree(fat: Fat, new: Plain, check=lambda: None) -> None:
    """搬到新卡之后从新卡上读回来：大小和用着的簇数要和旧的一样，再从根目录走一遍，每个文件和文件夹的簇链都要在范围里、能走到头。"""
    again = read_fat(new)
    if again.total != fat.total or again.fat_sectors != fat.fat_sectors or again.clusters != fat.clusters:
        raise UserError("USER 分区写上去之后读回来不对")
    if len(again.used()) != len(fat.used()):
        raise UserError("USER 分区里用着的空间和旧的对不上")
    # 从根目录走一遍：每个文件和文件夹的簇链都要在范围里、能走到头
    pending, visited, limit = [again.root], set(), again.clusters + FIRST_CLUSTER
    while pending:
        start = pending.pop()
        if start in visited:
            continue
        visited.add(start)
        for cluster in _chain(again, start, again.clusters):
            check()
            if cluster >= limit:
                raise UserError("USER 分区里有文件夹指到了范围外面")
            data = new.read(again.offset(cluster), again.cluster_bytes)
            for at in range(0, len(data), 32):
                if data[at] == 0:
                    break
                attr = data[at + 11]
                if data[at] == 0xE5 or attr & 0x3F == _ATTR_LFN or attr & _ATTR_VOLUME:
                    continue
                first = struct.unpack_from("<H", data, at + 20)[0] << 16 | struct.unpack_from("<H", data, at + 26)[0]
                if first and not FIRST_CLUSTER <= first < limit:
                    raise UserError("USER 分区里有文件指到了范围外面")
                if first and data[at:at + 2] not in (b". ", b".."):
                    if attr & _ATTR_DIR:
                        pending.append(first)
                    elif sum(1 for _ in _chain(again, first, again.clusters)) * again.cluster_bytes < struct.unpack_from("<I", data, at + 28)[0]:
                        raise UserError("USER 分区里有文件的内容不完整")
