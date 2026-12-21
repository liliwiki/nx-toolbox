"""存储卡识别，所有工具共用：哪些是卡、哪些是电脑硬盘、卷在哪块磁盘上、弹出。

只用 Windows 自带的接口，不需要管理员权限（读写整块磁盘才要，那部分在各工具自己那里）。

什么算存储卡：介质可移动（读卡器里的卡、U 盘），或者挂在 SD/MMC 总线上（笔记本自带的读卡器常报成不可移动）。
系统盘、普通硬盘、USB 移动硬盘都不算。

主机的 eMMC 用 hekate 连上电脑时也报成"可移动"，和存储卡分不开，所以另外认：
- 整块磁盘：里面有 Switch 系统的分区（PRODINFO、USER 等），或者 hekate 说它不是整张存储卡，就绝不能清空、重新分区。
- 上面有盘符的分区（hekate-pro 分的 EMUSD、FAT32）可以照常放文件，只是要告诉用户这不是存储卡。
"""

from __future__ import annotations

import ctypes
import os
import string
import struct
import time
from ctypes import wintypes
from dataclasses import dataclass

BUS_USB, BUS_SD, BUS_MMC, BUS_VIRTUAL = 7, 12, 13, 15
CARD_BUSES = (BUS_SD, BUS_MMC)
MAX_DISKS = 64
DRIVE_REMOVABLE = 2

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
_SHARE_RW = 0x1 | 0x2
_OPEN_EXISTING = 3
_INVALID = wintypes.HANDLE(-1).value
_IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
_IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x700A0
_IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x560000
_IOCTL_STORAGE_EJECT_MEDIA = 0x2D4808
FSCTL_LOCK_VOLUME, FSCTL_DISMOUNT_VOLUME = 0x90018, 0x90020

# 根目录有这些就是电脑硬盘，绝不能当存储卡用
PC_MARKERS = ("windows", "program files", "program files (x86)", "programdata", "users", "documents and settings",
              "$windows.~bt", "$windows.~ws", "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr")
# 这些电脑文件夹在所选位置里面（或就是它），说明选得太靠上了
_PC_DIR_ENVS = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE", "APPDATA", "LOCALAPPDATA")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.FindFirstVolumeW.restype = wintypes.HANDLE
_k32.FindFirstVolumeW.argtypes = [wintypes.LPWSTR, wintypes.DWORD]
_k32.FindNextVolumeW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD]
_k32.FindVolumeClose.argtypes = [wintypes.HANDLE]
_k32.GetVolumePathNamesForVolumeNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                                  ctypes.POINTER(wintypes.DWORD)]
_k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
_k32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                       ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
                                       wintypes.DWORD]


# ---- 底层：打开设备、发控制码 ----

def open_device(path: str, access: int = 0):
    """打开 \\\\.\\PhysicalDriveN、\\\\.\\E: 或卷的 GUID 路径。打不开返回 None。"""
    handle = _k32.CreateFileW(path, access, _SHARE_RW, None, _OPEN_EXISTING, 0, None)
    return None if handle == _INVALID or handle is None else handle


def close(handle) -> None:
    _k32.CloseHandle(handle)


def ioctl(handle, code: int, in_data: bytes = b"", out_size: int = 0) -> bytes | None:
    """成功时返回输出（没有输出就是空的 bytes），失败返回 None。"""
    out = ctypes.create_string_buffer(out_size) if out_size else None
    returned = wintypes.DWORD(0)
    ok = _k32.DeviceIoControl(handle, code, in_data or None, len(in_data), out, out_size, ctypes.byref(returned), None)
    return out.raw[:returned.value] if ok and out else (b"" if ok else None)


def disk_path(number: int) -> str:
    return rf"\\.\PhysicalDrive{number}"


# ---- 设备是什么 ----

@dataclass(frozen=True)
class Descriptor:
    removable: bool
    bus: int
    vendor: str = ""
    product: str = ""

    @property
    def name(self) -> str:
        return " ".join(x for x in (self.vendor, self.product) if x) or "存储卡"


def _text(data: bytes, offset: int) -> str:
    if not 0 < offset < len(data):
        return ""
    end = data.find(b"\0", offset)
    return data[offset:end if end >= 0 else len(data)].decode("ascii", "replace").strip()


def parse_descriptor(data: bytes | None) -> Descriptor | None:
    """STORAGE_DEVICE_DESCRIPTOR：第 10 字节是否可移动，12/16 是厂商、型号字符串的位置，28 是总线类型。"""
    if not data or len(data) < 32:
        return None
    vendor, product = (_text(data, struct.unpack_from("<I", data, off)[0]) for off in (12, 16))
    return Descriptor(bool(data[10]), struct.unpack_from("<I", data, 28)[0], vendor, product)


def descriptor(path: str) -> Descriptor | None:
    handle = open_device(path)
    if not handle:
        return None
    try:
        return parse_descriptor(ioctl(handle, _IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<II4x", 0, 0), 1024))
    finally:
        close(handle)


# ---- 主机的 eMMC ----

SECTOR = 512
GPT_MAGIC = b"EFI PART"
_GPT_MAX_ENTRIES, _GPT_ENTRY_SIZES = 128, (128, 256, 512)
_MIN_GPT_DISK = 64 * SECTOR
EMUSD_ALONE_OFFSET = 1024 * 1024        # hekate-pro 单独连出 EMUSD 时，前面只有 1 MB 放分区表


def hekate_part(desc: Descriptor | None) -> str:
    """hekate 连到电脑的是什么："sd" 整张存储卡，"gpp" 主机 eMMC 或者里面的一块，"boot" 启动区；不是 hekate 就是空的。

    名字只当补充用：hekate-pro 连虚拟系统时，GPP 和 BOOT0 的名字是反的。除了 SD RAW，哪个都不是整张存储卡。"""
    if desc is None or desc.vendor.strip().lower() != "hekate":
        return ""
    product = desc.product.strip().upper()
    if product == "SD RAW":
        return "sd"
    return "boot" if "BOOT" in product else "gpp"


def _gpt_names(read_at, header_at: int) -> list[str] | None:
    """这个位置的 GPT 里各分区的名字；不是 GPT 返回 None。"""
    header = read_at(header_at, SECTOR)
    if len(header) < SECTOR or header[:8] != GPT_MAGIC:
        return None
    table, count, size = struct.unpack_from("<QII", header, 0x48)
    if size not in _GPT_ENTRY_SIZES:
        return []
    entries = read_at(table * SECTOR, -(-min(count, _GPT_MAX_ENTRIES) * size // SECTOR) * SECTOR)
    names = []
    for start in range(0, len(entries) - size + 1, size):
        entry = entries[start:start + size]
        if entry[:16] != bytes(16):
            names.append(entry[56:128].decode("utf-16-le", "replace").split("\0")[0])
    return names


def switch_system_parts(read_at, size: int) -> list[str]:
    """磁盘最外层的分区表里有哪些 Switch 系统的分区；没有就是空的。read_at(位置, 长度) 按字节读。

    开头的 GPT 坏了就看末尾那份备份。存储卡上的虚拟系统不会误中：它整个装在一个叫 emummc 的分区里，这些名字在那个分区里面。"""
    if size < _MIN_GPT_DISK:
        return []
    names = _gpt_names(read_at, SECTOR)
    if names is None:
        names = _gpt_names(read_at, size // SECTOR * SECTOR - SECTOR) or []
    sure = [n for n in names if n.startswith(("PRODINFO", "BCPKG2"))]
    return [n for n in names if n in sure or n in ("SAFE", "SYSTEM", "USER")] if sure or {"SYSTEM", "USER"} <= set(names) else []


def no_wipe_reason(desc: Descriptor | None, system_parts: list[str]) -> str:
    """这块磁盘为什么不能整个清空、重新分区；可以的话返回空字符串。"""
    if system_parts:
        return "这是主机的 eMMC，里面有系统分区，不能当存储卡清空"
    if hekate_part(desc) in ("gpp", "boot"):
        return "这是 hekate 连出来的主机 eMMC 或其中一部分，不是整张存储卡，不能清空"
    return ""


def no_source_reason(desc: Descriptor | None, system_parts: list[str]) -> str:
    """为什么不能当旧卡整张搬走。hekate-pro 单独连出来的 EMUSD 里面就是一张卡的样子，可以。"""
    if system_parts or hekate_part(desc) == "boot":
        return "这是主机的 eMMC，不是存储卡，不能整个搬"
    return ""


def _read_system_parts(number: int, size: int) -> list[str]:
    """看这块磁盘的分区表。没有管理员权限时读不了，当作不知道（那时也写不了整块磁盘）。"""
    try:
        fd = os.open(disk_path(number), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        return []

    def read_at(offset: int, length: int) -> bytes:
        os.lseek(fd, offset, os.SEEK_SET)
        return os.read(fd, length)

    try:
        return switch_system_parts(read_at, size)
    except OSError:
        return []
    finally:
        os.close(fd)


def place_text(desc: Descriptor | None, label: str, offset: int | None) -> str:
    """这个盘符在主机 eMMC 里的话，说清楚是哪里；普通存储卡返回空字符串。offset 是它在磁盘上的位置。"""
    part = hekate_part(desc)
    if part == "boot":
        return "主机 eMMC 的启动区"
    if part != "gpp":
        return ""
    if offset == EMUSD_ALONE_OFFSET:
        return "hekate 单独连出来的 EMUSD，不是整张存储卡"
    name = label.strip().upper()
    if not name.startswith("EMUSD"):
        name = "FAT32 分区"
    return f"主机 eMMC 里的 {name}，不是存储卡"


def drive_place(root: str) -> str:
    """盘符（像 "E:\\"）在主机 eMMC 里的话说清楚是哪里，见 place_text。不需要管理员权限。"""
    drive = os.path.splitdrive(os.path.abspath(root))[0].upper()
    if len(drive) != 2:
        return ""
    desc = descriptor(f"\\\\.\\{drive}")
    if hekate_part(desc) not in ("gpp", "boot"):
        return ""
    offset = next((v["offset"] for v in volumes() if v["letter"].upper() == drive + "\\"), None)
    return place_text(desc, volume_info(drive + "\\")[0], offset)


def drive_is_boot_area(root: str) -> bool:
    """是不是主机 eMMC 的 BOOT0、BOOT1：只有几 MB，关系到能不能开机。"""
    drive = os.path.splitdrive(os.path.abspath(root))[0]
    return len(drive) == 2 and hekate_part(descriptor(f"\\\\.\\{drive}")) == "boot"


def is_card_device(desc: Descriptor | None, include_virtual: bool = False) -> bool:
    if desc is None:
        return False
    return desc.removable or desc.bus in CARD_BUSES or (include_virtual and desc.bus == BUS_VIRTUAL)


# ---- 卷和盘符 ----

def system_letter() -> str:
    """系统盘，像 "C:\\"。"""
    return os.path.splitdrive(os.environ.get("SystemRoot", r"C:\Windows"))[0].upper() + "\\"


def volumes() -> list[dict]:
    """所有的卷：在哪块磁盘的什么位置、盘符是什么（可能没有）。"""
    found = []
    name = ctypes.create_unicode_buffer(260)
    search = _k32.FindFirstVolumeW(name, 260)
    if search == _INVALID or search is None:
        return found
    try:
        while True:
            guid = name.value                                   # \\?\Volume{...}\
            handle = open_device(guid.rstrip("\\"))
            if handle:
                data = ioctl(handle, _IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, out_size=1024)
                close(handle)
                if data and len(data) >= 32 and struct.unpack_from("<I", data)[0] >= 1:
                    disk, _, offset, length = struct.unpack_from("<IIqq", data, 8)
                    paths = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(0)
                    _k32.GetVolumePathNamesForVolumeNameW(guid, paths, 1024, ctypes.byref(size))
                    letter = paths.value if len(paths.value) == 3 else ""
                    found.append({"guid": guid, "disk": disk, "offset": offset, "length": length, "letter": letter})
            if not _k32.FindNextVolumeW(search, name, 260):
                break
    finally:
        _k32.FindVolumeClose(search)
    return found


def volume_info(root: str) -> tuple[str, str]:
    """(卷标, 文件系统)，读不到就是两个空字符串。"""
    label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
    ok = _k32.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261)
    return (label.value, fs.value) if ok else ("", "")


def volume_serial(root: str) -> int | None:
    serial = wintypes.DWORD(0)
    if _k32.GetVolumeInformationW(root, None, 0, ctypes.byref(serial), None, None, None, 0):
        return serial.value
    return None


def drive_is_card(root: str) -> bool:
    """这个盘符（像 "E:\\"）是不是一张存储卡。"""
    drive = os.path.splitdrive(root)[0].upper()
    if not drive.endswith(":") or drive + "\\" == system_letter():
        return False
    if _k32.GetDriveTypeW(drive + "\\") == DRIVE_REMOVABLE:
        return True
    return is_card_device(descriptor(f"\\\\.\\{drive}"))


def card_letters() -> list[str]:
    """插着的存储卡的盘符。"""
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    found = []
    for i, letter in enumerate(string.ascii_uppercase):
        root = f"{letter}:\\"
        if mask >> i & 1:
            try:
                if drive_is_card(root):
                    found.append(root)
            except OSError:
                continue
    return found


# ---- 整块磁盘 ----

def card_disks(include_virtual: bool = False) -> list[dict]:
    """插着的存储卡（整块磁盘）：编号、容量、名字、总线、上面的盘符。include_virtual 只给测试用。

    主机的 eMMC 也在里面（让用户看得见），no_wipe 写着为什么不能清空它，no_source 写着为什么不能当旧卡；都是空的才是普通存储卡。"""
    all_volumes = volumes()
    system_disks = {v["disk"] for v in all_volumes if v["letter"].upper() == system_letter()}
    disks = []
    for number in range(MAX_DISKS):
        handle = open_device(disk_path(number))
        if not handle:
            continue
        try:
            desc = parse_descriptor(ioctl(handle, _IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<II4x", 0, 0), 1024))
            geometry = ioctl(handle, _IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, out_size=64)
        finally:
            close(handle)
        if not geometry or len(geometry) < 32:
            continue                                            # 读卡器里没插卡时读不到容量
        if number in system_disks or not is_card_device(desc, include_virtual):
            continue
        size = struct.unpack_from("<q", geometry, 24)[0]
        system = _read_system_parts(number, size)
        disks.append({"number": number, "size": size, "name": desc.name, "bus": desc.bus,
                      "no_wipe": no_wipe_reason(desc, system), "no_source": no_source_reason(desc, system),
                      "letters": sorted(v["letter"] for v in all_volumes if v["disk"] == number and v["letter"])})
    return disks


# ---- 电脑硬盘的保护 ----

def pc_markers(path: str) -> list[str]:
    """所选位置的根目录里有哪些电脑硬盘才有的东西。"""
    try:
        names = {e.name.lower(): e.name for e in os.scandir(path)}
    except OSError:
        return []
    return [names[m] for m in PC_MARKERS if m in names]


def pc_reason(path: str) -> str | None:
    """这个位置看起来是电脑硬盘或电脑上的重要文件夹的话，返回原因；不是就返回 None。"""
    full = os.path.abspath(path)
    drive, tail = os.path.splitdrive(full)
    if (drive.upper() + "\\" == system_letter() and tail in ("\\", "/", "")) or os.path.isdir(os.path.join(full, "Windows", "System32")):
        return "这是系统盘，不能当存储卡用"
    for env in _PC_DIR_ENVS:
        important = os.environ.get(env)
        if important and os.path.isdir(important):
            important = os.path.abspath(important)
            try:
                inside = os.path.commonpath([os.path.normcase(important), os.path.normcase(full)]) == os.path.normcase(full)
            except ValueError:         # 不在同一个盘
                inside = False
            if inside:
                return f"{important} 在这个位置里面，这是电脑上的重要文件夹，不能当存储卡用"
    found = pc_markers(full)
    if found:
        return f"这里有 {'、'.join(found[:3])}，看起来是电脑硬盘，不能当存储卡用"
    return None


# ---- 弹出 ----

LOCK_TRIES, LOCK_WAIT = 5, 0.2              # 杀毒软件、索引服务常常只是短暂占用，多试几次
_IOCTL_STORAGE_MEDIA_REMOVAL = 0x2D4804
_k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]


def _lock_volume(handle) -> bool:
    for _ in range(LOCK_TRIES):
        if ioctl(handle, FSCTL_LOCK_VOLUME) is not None:
            return True
        time.sleep(LOCK_WAIT)
    return False


def _other_letters(drive: str) -> list[str]:
    """同一块磁盘上别的盘符（像 "F:"）。普通存储卡没有；主机 eMMC 上可以有两个 EMUSD，弹出一个会连另一个一起断开。"""
    found = volumes()
    disk = next((v["disk"] for v in found if v["letter"].upper() == drive.upper() + "\\"), None)
    return [] if disk is None else [v["letter"][:2] for v in found
                                    if v["disk"] == disk and v["letter"] and v["letter"].upper() != drive.upper() + "\\"]


def eject_volume(root: str, force: bool = False) -> dict:
    """弹出存储卡，返回 {"ok", "message", "busy"}。

    先把缓存写回卡，再锁住卷（锁得住说明没有别的程序开着卡上的文件）、卸载、弹出。
    锁不住时 busy 为真；force 为真就像资源管理器的"仍然弹出"那样强制卸载：别的程序手上开着的文件会失效，
    它们还没写完的内容会丢。"""
    drive = os.path.splitdrive(os.path.abspath(root))[0]
    if os.path.splitdrive(os.path.abspath(root))[1] not in ("\\", "/"):
        return {"ok": False, "busy": False, "message": "这是一个文件夹，不是存储卡，不需要弹出"}
    handle = open_device(f"\\\\.\\{drive}", GENERIC_READ | GENERIC_WRITE)
    if not handle:
        return {"ok": False, "busy": False, "message": f"打不开 {drive}，可能已经拔掉了"}
    others = []
    try:
        _k32.FlushFileBuffers(handle)
        locked = _lock_volume(handle)
        if not locked and not force:
            return {"ok": False, "busy": True, "message": "有程序正在使用这张卡"}
        for letter in _other_letters(drive):
            other = open_device(f"\\\\.\\{letter}", GENERIC_READ | GENERIC_WRITE)
            if not other:
                continue
            others.append(other)
            _k32.FlushFileBuffers(other)
            if not _lock_volume(other) and not force:
                return {"ok": False, "busy": True, "message": f"{letter} 和它在同一块磁盘上，有程序正在使用"}
            ioctl(other, FSCTL_DISMOUNT_VOLUME)
        ioctl(handle, FSCTL_DISMOUNT_VOLUME)
        if not locked:
            ioctl(handle, FSCTL_LOCK_VOLUME)            # 卸载之后别的程序的句柄都失效了，通常就锁得住了
        ioctl(handle, _IOCTL_STORAGE_MEDIA_REMOVAL, b"\x00")
        if ioctl(handle, _IOCTL_STORAGE_EJECT_MEDIA) is not None:
            return {"ok": True, "busy": False, "message": f"{drive} 已{'安全' if locked else '强制'}弹出"}
        return {"ok": False, "busy": False, "message": f"弹出失败（错误 {ctypes.get_last_error()}）"}
    finally:
        for other in others:
            close(other)
        close(handle)


def eject(root: str) -> tuple[bool, str]:
    """不强制的弹出，(成功没有, 给用户看的话)。"""
    result = eject_volume(root)
    return result["ok"], "有程序正在使用这张卡，关掉后再试" if result["busy"] else result["message"]
