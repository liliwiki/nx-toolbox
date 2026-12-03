"""hekate 的几张图：开机图、Nyx 背景、启动项图标。规则照着 hekate 自己的代码来（bootloader/main.c、nyx/gui.c）。

- 开机图 bootloader/bootlogo.bmp：竖屏 720×1280、32 位。只在 hekate 自动引导（[config] 里 autoboot 不是 0）
  并且 bootwait 大于 0 时显示；从图形界面里点启动项引导时不显示。启动项写了 logopath= 的用它指定的那张。
- Nyx 背景 bootloader/res/background.bmp：1280×720、32 位，透明度会真的生效。
- 启动项图标：不超过 192×192、32 位。Nyx 找图标的顺序是 icon= 写的文件，没写就找
  bootloader/res/<启动项名>.bmp、<名>_hue_nobox.bmp、<名>_hue.bmp、<名>_nobox.bmp，都没有就用默认的 Switch 图标。
  文件名带 _hue 的图标会被 Nyx 按主题色整个染色，放彩色图会变成一块纯色。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

BOOTLOGO = "bootloader/bootlogo.bmp"
BACKGROUND = "bootloader/res/background.bmp"
RES = "bootloader/res"
MAIN_INI = "bootloader/hekate_ipl.ini"
MORE_INI = "bootloader/ini"
DEFAULT_ICONS = ("bootloader/res/icon_switch_custom.bmp", "bootloader/res/icon_switch.bmp")
PAYLOAD_ICONS = ("bootloader/res/icon_payload_custom.bmp", "bootloader/res/icon_payload.bmp")
ICON_SUFFIXES = ("", "_hue_nobox", "_hue", "_nobox")
LOGO_W, LOGO_H = 1280, 720          # 开机图给人看的横屏尺寸，存的时候转成竖屏
BG_W, BG_H = 1280, 720
ICON_SIZE = 192
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_OWN_ICON = "nxtb_"                  # 共用图标时给这个启动项另存的图标文件名前缀


@dataclass
class Entry:
    ini: str                         # 写在哪个 ini 里（卡上的相对路径）
    name: str                        # 方括号里的启动项名字
    icon: str | None                 # icon= 的值（原样）
    logopath: str | None
    payload: bool

    @property
    def id(self) -> str:
        return f"{self.ini}#{self.name}"


def rel(value: str) -> str:
    """ini 里写的路径换成卡上的相对路径（hekate 的路径都从卡的根目录算起）。"""
    return value.strip().replace("\\", "/").lstrip("/")


def _read_text(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "surrogateescape")
    except OSError:
        return None


def _sections(text: str):
    """(名字, {键: 值}) 一个个给出来，名字是 None 的是第一个方括号之前的部分。"""
    name, keys = None, {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and "]" in line:
            yield name, keys
            name, keys = line[1:line.index("]")], {}
        elif "=" in line and not line.startswith(("#", "{")):
            key, value = line.split("=", 1)
            keys.setdefault(key.strip(), value.strip())
    yield name, keys


def ini_files(sd: str) -> list[str]:
    files = [MAIN_INI] if os.path.isfile(os.path.join(sd, MAIN_INI)) else []
    more = os.path.join(sd, MORE_INI)
    try:
        files += sorted(f"{MORE_INI}/{n}" for n in os.listdir(more) if n.lower().endswith(".ini")
                        and os.path.isfile(os.path.join(more, n)))
    except OSError:
        pass
    return files


def entries(sd: str) -> list[Entry]:
    found = []
    for ini in ini_files(sd):
        text = _read_text(os.path.join(sd, ini))
        if text is None:
            continue
        for name, keys in _sections(text):
            if name is None or name == "config":
                continue
            found.append(Entry(ini, name, keys.get("icon") or None, keys.get("logopath") or None, "payload" in keys))
    return found


def config(sd: str) -> dict:
    text = _read_text(os.path.join(sd, MAIN_INI)) or ""
    return next((keys for name, keys in _sections(text) if name == "config"), {})


def logo_note(sd: str) -> str | None:
    """开机图在什么情况下根本不会显示。hekate 只在自动引导、并且有等待时间时显示开机图（bootloader/main.c）。"""
    cfg = config(sd)
    if cfg.get("autoboot", "0").strip() in ("", "0"):
        return "hekate 没有开自动引导（autoboot=0），开机图只在自动引导时显示，现在不会出现。"
    if cfg.get("bootwait", "").strip() == "0":
        return "hekate 设置了 bootwait=0，自动引导时不等待，开机图不会显示。"
    return None


def own_logos(sd: str) -> list[Entry]:
    """用别的开机图（logopath= 指向别处）的启动项，换全局开机图对它们没用。"""
    return [e for e in entries(sd) if e.logopath and rel(e.logopath).lower() != BOOTLOGO.lower()]


def _exists(sd: str, path: str) -> bool:
    return os.path.isfile(os.path.join(sd, path))


def current_icon(sd: str, entry: Entry) -> tuple[str | None, bool]:
    """(这个启动项现在用的图标文件, 是不是默认图标)。都找不到时文件是 None。"""
    if entry.icon:
        path = rel(entry.icon)
        if _exists(sd, path):
            return path, False
    else:
        for suffix in ICON_SUFFIXES:
            path = f"{RES}/{entry.name}{suffix}.bmp"
            if _exists(sd, path):
                return path, False
    for path in PAYLOAD_ICONS if entry.payload else DEFAULT_ICONS:
        if _exists(sd, path):
            return path, True
    return None, True


def _tinted(path: str) -> bool:
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    return stem.endswith(("_hue", "_hue_nobox"))


def users_of(sd: str, path: str, all_entries: list[Entry]) -> list[Entry]:
    key = path.lower()
    return [e for e in all_entries if (current_icon(sd, e)[0] or "").lower() == key]


def icon_plan(sd: str, entry: Entry, all_entries: list[Entry]) -> dict:
    """替换这个启动项的图标要写哪个文件、要不要改 ini。

    - 没写 icon=：写 bootloader/res/<启动项名>.bmp（Nyx 先找它）；
    - 写了 icon=，那个文件只有它在用、也不会被染色：直接覆盖；
    - 否则另存一个只给它用的文件，并把这一个启动项的 icon= 改过去，免得别的启动项跟着变。
    返回 {"write": 相对路径, "ini": 要改的 ini 或 None, "value": icon= 的新值, "why": 给用户看的说明}"""
    if not entry.icon and not _BAD_NAME.search(entry.name):
        path = f"{RES}/{entry.name}.bmp"
        others = [e for e in users_of(sd, path, all_entries) if e.id != entry.id]
        if not others:
            return {"write": path, "ini": None, "value": None, "why": ""}
        why = f"{path} 还有「{'」「'.join(e.name for e in others[:3])}」在用"
    elif entry.icon:
        path = rel(entry.icon)
        others = [e for e in users_of(sd, path, all_entries) if e.id != entry.id]
        if not others and not _tinted(path) and path.lower().endswith(".bmp"):
            return {"write": path, "ini": None, "value": None, "why": ""}
        why = (f"原来的图标文件还有「{'」「'.join(e.name for e in others[:3])}」在用" if others
               else "原来的图标会被 hekate 按主题色染色")
    else:
        why = "启动项的名字里有不能当文件名的字符"
    own = f"{RES}/{_OWN_ICON}{_safe(entry.name)}.bmp"
    return {"write": own, "ini": entry.ini, "value": own, "why": why + "，所以给它另存一个图标，并改了 ini 里的 icon="}


def _safe(name: str) -> str:
    cleaned = _BAD_NAME.sub("_", name).strip(" .") or "entry"
    return cleaned[:60]


def set_icon(text: str, section: str, value: str) -> str:
    """把 ini 文本里某个启动项的 icon= 改成 value，没有就加在方括号那一行后面。其余内容（注释、空行、换行符）原样保留。"""
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    start = next((i for i, line in enumerate(lines) if line.strip().startswith(f"[{section}]")), None)
    if start is None:
        raise ValueError(f"ini 里找不到启动项 [{section}]")
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    for i in range(start + 1, end):
        stripped = lines[i].strip()
        if "=" in stripped and not stripped.startswith(("#", "{")) and stripped.split("=", 1)[0].strip() == "icon":
            ending = lines[i][len(lines[i].rstrip("\r\n")):]
            lines[i] = f"icon={value}{ending or newline}"
            return "".join(lines)
    header = lines[start]
    if not header.endswith(("\n", "\r")):
        lines[start] = header + newline
    lines.insert(start + 1, f"icon={value}{newline}")
    return "".join(lines)
