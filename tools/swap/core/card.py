"""换包用到的存储卡信息。认卡、防电脑硬盘、弹出在共用的 nxsdk.cards 里，这里只管和 Switch 有关的：
卡上是不是大气层、装的什么版本。"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct

from nxsdk import cards

FAKE_SD_ENV = "NXTOOLBOX_FAKE_SD"   # 开发用：把普通文件夹当成存储卡，多个用分号隔开


def is_switch_sd(path: str) -> bool:
    has = lambda name: os.path.exists(os.path.join(path, name))
    if has("atmosphere") and has("bootloader"):
        return True
    return has("emuMMC") or has("Nintendo")


def _fake_paths() -> list[str]:
    return [p for p in os.environ.get(FAKE_SD_ENV, "").split(";") if p and os.path.isdir(p)]


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def is_card(path: str) -> bool:
    """是不是一整张可移动存储卡（读卡器里的卡、U 盘）。

    本机硬盘和 USB 移动硬盘都不算；只有可移动存储卡的根目录才会按"白名单以外全部清除"处理。
    """
    if any(_same(path, p) for p in _fake_paths()):
        return True
    drive, tail = os.path.splitdrive(os.path.abspath(path))
    return tail in ("\\", "/") and cards.drive_is_card(drive + "\\")


def check_target(path: str) -> str | None:
    """返回不能操作这个位置的原因；可以操作就返回 None。"""
    if not path or not os.path.isdir(path):
        return "这个位置不存在"
    if cards.drive_is_boot_area(path):
        return "这是主机 eMMC 的启动区，只有几 MB，放不下整合包"
    return cards.pc_reason(path)


def _versions(path: str) -> tuple[str | None, str | None]:
    try:
        with open(os.path.join(path, "atmosphere", "package3"), "rb") as f:
            header = f.read(0x40)
    except OSError:
        return None, None
    if len(header) < 0x40 or header[:4] != b"PK31":
        return None, None
    _, hos_micro, hos_minor, hos_major = struct.unpack_from("<BBBB", header, 0x34)
    _, micro, minor, major = struct.unpack_from("<BBBB", header, 0x38)
    return f"{major}.{minor}.{micro}", f"{hos_major}.{hos_minor}.{hos_micro}"


def info(path: str) -> dict:
    label, fs = cards.volume_info(os.path.splitdrive(os.path.abspath(path))[0] + "\\")
    try:
        usage = shutil.disk_usage(path)
        total, free = usage.total / 1024 ** 3, usage.free / 1024 ** 3
    except OSError:
        total = free = 0.0
    ams, hos = _versions(path)
    is_root = os.path.splitdrive(os.path.abspath(path))[1] in ("\\", "/")
    place = cards.drive_place(path) if is_root else ""        # 在主机 eMMC 里（EMUSD）的话，界面上要写清楚
    return {
        "path": path, "letter": os.path.splitdrive(os.path.abspath(path))[0] + "\\" if is_root else path,
        "label": label or ("存储卡" if is_root else os.path.basename(os.path.normpath(path))), "fs": fs,
        "total_gb": round(total, 1), "free_gb": round(free, 1), "used_gb": round(total - free, 1),
        "ams": ams, "hos": hos, "looks_like_sd": bool(place) or is_switch_sd(path), "place": place, "is_drive": is_root, "is_card": is_card(path),
    }


STAMP_DEPTH = 4                  # 往下看几层：装固件、拷 MOD、删插件都会动到这几层
STAMP_MAX_ENTRIES = 20000        # 卡上东西特别多时只看前面这些，免得每次轮询都很慢
STAMP_SKIP = {"emummc", "nintendo", "emusd"}     # 系统数据很大，只看在不在
# 电脑自己建的文件夹，插上卡就可能冒出来，和换包无关，完全不看
STAMP_IGNORE = {"system volume information", "$recycle.bin", ".trashes", ".spotlight-v100", ".fseventsd", ".no_boot_storage"}


def stamp(path: str) -> str:
    """卡上内容的指纹：文件夹和文件的名字、大小、修改时间。卡上的东西变了（装了固件、在资源管理器里拷了文件），
    指纹就会变，界面据此重新计算要清哪些。只是比较用，不保证每个改动都能看到（比如很深的文件夹里改了内容）。"""
    digest, count = hashlib.blake2b(digest_size=16), 0
    stack = [(path, "", 0)]
    while stack and count < STAMP_MAX_ENTRIES:
        full, rel, depth = stack.pop()
        try:
            entries = sorted(os.scandir(full), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if depth == 0 and entry.name.lower() in STAMP_IGNORE:
                continue
            count += 1
            name = rel + "/" + entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    digest.update(f"D{name}\0".encode("utf-8", "surrogatepass"))
                    if depth + 1 < STAMP_DEPTH and not (depth == 0 and entry.name.lower() in STAMP_SKIP):
                        stack.append((entry.path, name, depth + 1))
                else:
                    st = entry.stat(follow_symlinks=False)
                    digest.update(f"F{name}\0{st.st_size}\0{int(st.st_mtime)}\0".encode("utf-8", "surrogatepass"))
            except OSError:
                continue
    return digest.hexdigest()


def detect() -> list[dict]:
    """自动识别只找可移动存储卡。电脑硬盘、移动硬盘就算有 Nintendo 文件夹也不列出来，要用只能手动选。
    主机 eMMC 里的 EMUSD 一定是给 Switch 用的，空的也列出来。"""
    paths = _fake_paths()
    for root in cards.card_letters():
        try:
            if (is_switch_sd(root) or cards.drive_place(root)) and check_target(root) is None:
                paths.append(root)
        except OSError:
            continue
    return [info(p) for p in paths]


def eject(path: str, force: bool = False) -> dict:
    return cards.eject_volume(path, force)
