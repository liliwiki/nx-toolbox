"""从换卡工具 tools/partition/core/emucfg.py 摘出来的：删掉虚拟系统分区后把 emummc.ini 改成不启用。"""

from __future__ import annotations

import re
from pathlib import Path

from core.emucfg import FOLDER, INI, ini_sector

_ENABLED_LINE = re.compile(r"^(\s*enabled\s*=\s*).*$", re.MULTILINE | re.IGNORECASE)


def disable(card_root: Path, old_sector: int) -> list[str]:
    """虚拟系统分区被删掉了：emummc.ini 正指着它的话改成不启用，开机就进正版系统，不会去读一个不存在的分区。
    它在 emuMMC 文件夹里的那些东西（存档、Nintendo 文件夹）原样留着。"""
    ini = Path(card_root) / FOLDER / INI
    if not ini.is_file() or ini_sector(card_root) != old_sector:
        return []
    text = ini.read_text(encoding="utf-8", errors="replace")
    ini.write_text(_ENABLED_LINE.sub(lambda m: f"{m.group(1)}0", text, count=1), encoding="utf-8", newline="")
    return [f"{FOLDER}/{INI}"]
