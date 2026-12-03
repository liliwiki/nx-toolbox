"""美化工具用到的存储卡信息：认出 Switch 的卡、给每张卡一个固定的标识（修改记录按卡分开）。

认卡、防电脑硬盘、弹出用共用的 nxsdk.cards。工具之间不能互相引用，所以"像不像 Switch 卡"这几行和换包工具各写一份。
"""

from __future__ import annotations

import os
import shutil

from nxsdk import cards

FAKE_SD_ENV = "NXTOOLBOX_FAKE_SD"   # 开发用：把普通文件夹当成存储卡，多个用分号隔开


def is_switch_sd(path: str) -> bool:
    has = lambda name: os.path.exists(os.path.join(path, name))
    if has("atmosphere") or has("bootloader"):
        return True
    return has("emuMMC") or has("Nintendo")


def _fake_paths() -> list[str]:
    return [p for p in os.environ.get(FAKE_SD_ENV, "").split(";") if p and os.path.isdir(p)]


def check_target(path: str) -> str | None:
    """返回不能操作这个位置的原因；可以操作就返回 None。"""
    if not path or not os.path.isdir(path):
        return "这个位置不存在"
    return cards.pc_reason(path)


def _root(path: str) -> tuple[str, bool]:
    drive, tail = os.path.splitdrive(os.path.abspath(path))
    return drive + "\\", tail in ("\\", "/")


def key(path: str) -> str:
    """这张卡的标识。换个读卡器、盘符变了也认得出来：用卷序列号；文件夹就用路径。"""
    root, is_root = _root(path)
    if is_root:
        serial = cards.volume_serial(root)
        if serial is not None:
            return f"vol-{serial:08X}"
    return "dir-" + os.path.normcase(os.path.abspath(path))


def info(path: str) -> dict:
    root, is_root = _root(path)
    label, fs = cards.volume_info(root) if is_root else ("", "")
    try:
        usage = shutil.disk_usage(path)
        total, free = usage.total / 1024 ** 3, usage.free / 1024 ** 3
    except OSError:
        total = free = 0.0
    return {"path": path, "letter": root if is_root else path, "key": key(path),
            "label": label or ("存储卡" if is_root else os.path.basename(os.path.normpath(path))), "fs": fs,
            "total_gb": round(total, 1), "free_gb": round(free, 1), "used_gb": round(total - free, 1),
            "looks_like_sd": is_switch_sd(path), "is_drive": is_root}


def detect() -> list[dict]:
    """自动识别只找可移动存储卡上的 Switch 卡。电脑硬盘、移动硬盘不列出来，要用只能手动选。"""
    paths = _fake_paths()
    for root in cards.card_letters():
        try:
            if is_switch_sd(root) and check_target(root) is None:
                paths.append(root)
        except OSError:
            continue
    return [info(p) for p in paths]


def eject(path: str) -> tuple[bool, str]:
    return cards.eject(path)
