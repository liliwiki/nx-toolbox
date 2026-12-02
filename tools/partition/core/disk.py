"""换卡用到的整块磁盘：按扇区读写、写之前把上面的卷锁住、写完让 Windows 重新认分区。

认卡、列卷在共用的 nxsdk.cards 里。读写整块磁盘需要管理员权限；只是列出磁盘不需要。
"""

from __future__ import annotations

import ctypes
import os
import time
from contextlib import contextmanager
from ctypes import wintypes

from core.clone import FileDevice
from nxsdk import cards
from nxsdk.cards import BUS_VIRTUAL, disk_path, volume_serial, volumes  # noqa: F401  （换卡的其他代码和测试从这里取）

VOLUME_WAIT_SECONDS = 30
EJECT_TRIES = 10
FILE_SUPPORTS_SPARSE_FILES = 0x40

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
_k32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
_k32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                       ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
                                       wintypes.DWORD]
_IOCTL_DISK_UPDATE_PROPERTIES = 0x70140
_LOCK_TRIES = 10


class DiskError(OSError):
    pass


def list_disks(include_virtual: bool = False) -> list[dict]:
    """能当存储卡用的磁盘。系统盘和普通硬盘不在里面。include_virtual 只给测试用。"""
    return cards.card_disks(include_virtual)


def open_disk(number: int, size: int, writable: bool = False) -> FileDevice:
    try:
        return FileDevice(disk_path(number), writable=writable, size=size)
    except PermissionError as exc:
        raise DiskError("没有权限读写这块磁盘，需要用管理员身份运行") from exc


@contextmanager
def locked(number: int):
    """写整块磁盘之前先把上面的卷锁住并卸下，不然 Windows 不让写卷所在的位置。"""
    handles = []
    try:
        for volume in (v for v in volumes() if v["disk"] == number):
            handle = cards.open_device(volume["guid"].rstrip("\\"), cards.GENERIC_READ | cards.GENERIC_WRITE)
            if not handle:
                raise DiskError("打不开这张卡上的分区，需要用管理员身份运行")
            handles.append(handle)
            for _ in range(_LOCK_TRIES):
                if cards.ioctl(handle, cards.FSCTL_LOCK_VOLUME) is not None:
                    break
                time.sleep(0.5)
            else:
                raise DiskError(f"这张卡{('（' + volume['letter'] + '）') if volume['letter'] else ''}正在被别的程序使用，"
                                "请关掉打开着它的窗口再试")
            cards.ioctl(handle, cards.FSCTL_DISMOUNT_VOLUME)
        yield
    finally:
        for handle in handles:
            cards.close(handle)


def rescan(number: int) -> None:
    """让 Windows 重新读这块磁盘的分区表。"""
    handle = cards.open_device(disk_path(number), cards.GENERIC_READ | cards.GENERIC_WRITE)
    if handle:
        cards.ioctl(handle, _IOCTL_DISK_UPDATE_PROPERTIES)
        cards.close(handle)




def wait_for_volume(number: int, offset: int, seconds: float = VOLUME_WAIT_SECONDS, serial: int | None = None) -> str | None:
    """等 Windows 把这个位置上的分区挂出来，返回盘符（像 "E:\\"）。
    serial 是刚格式化时写进去的卷序列号：同一张卡重新分区时，旧的卷可能还没卸掉，位置又一样，要靠它认出是新的。"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        for volume in volumes():
            if volume["disk"] == number and volume["offset"] == offset and volume["letter"]:
                if serial is None or (volume_serial(volume["letter"]) == serial and os.path.isdir(volume["letter"])):
                    return volume["letter"]
        time.sleep(0.5)
    return None


# ---- 写完之后：确保数据真的在卡上 ----

def _volume_device(letter: str) -> str:
    return "\\\\.\\" + os.path.splitdrive(letter)[0]


def flush_volume(letter: str) -> bool:
    """把这个卷还留在电脑缓存里的数据全部写到卡上。"""
    handle = cards.open_device(_volume_device(letter), cards.GENERIC_READ | cards.GENERIC_WRITE)
    if not handle:
        return False
    try:
        return bool(_k32.FlushFileBuffers(handle))
    finally:
        cards.close(handle)


def remount(letter: str, serial: int, seconds: float = VOLUME_WAIT_SECONDS) -> None:
    """先把缓存写到卡上，再让 Windows 卸下这个卷，缓存跟着清掉；下次访问时 Windows 自动重新挂上。
    之后再读到的就是卡上真正的内容，核对才有意义（不然读到的可能还是刚写进内存缓存的那份）。"""
    if not flush_volume(letter):
        raise DiskError("没法把数据写到新卡上，卡可能被拔掉了")
    handle = cards.open_device(_volume_device(letter), cards.GENERIC_READ | cards.GENERIC_WRITE)
    if not handle:
        raise DiskError("打不开新卡，卡可能被拔掉了")
    try:
        for _ in range(_LOCK_TRIES):                  # 锁不住（比如资源管理器正开着它）也照样卸下：数据刚写完、已经写到卡上了
            if cards.ioctl(handle, cards.FSCTL_LOCK_VOLUME) is not None:
                break
            time.sleep(0.3)
        cards.ioctl(handle, cards.FSCTL_DISMOUNT_VOLUME)
    finally:
        cards.close(handle)
    deadline = time.time() + seconds
    while time.time() < deadline:
        if os.path.isdir(letter) and volume_serial(letter) == serial:
            return
        time.sleep(0.5)
    raise DiskError("新卡重新挂上来的时候出了问题。把新卡拔下来重新插上，再重新开始一次")


def eject(letter: str) -> tuple[bool, str]:
    """写完缓存再弹出。有程序正开着它时多试几次。"""
    flush_volume(letter)
    message = ""
    for _ in range(EJECT_TRIES):
        ok, message = cards.eject(letter)
        if ok:
            return True, message
        time.sleep(0.5)
    return False, message


def folder_volume(folder) -> dict:
    """文件夹所在的盘：根目录、文件系统（NTFS、exFAT、FAT32……）、能不能放稀疏文件。文件夹还不存在也行。"""
    probe = os.path.abspath(folder)
    while not os.path.exists(probe) and os.path.dirname(probe) != probe:
        probe = os.path.dirname(probe)
    root = ctypes.create_unicode_buffer(261)
    if not _k32.GetVolumePathNameW(probe, root, 261):
        return {"root": "", "fs": "", "sparse": False}
    flags, fs = wintypes.DWORD(0), ctypes.create_unicode_buffer(261)
    if not _k32.GetVolumeInformationW(root.value, None, 0, None, None, ctypes.byref(flags), fs, 261):
        return {"root": root.value, "fs": "", "sparse": False}
    return {"root": root.value, "fs": fs.value, "sparse": bool(flags.value & FILE_SUPPORTS_SPARSE_FILES)}
