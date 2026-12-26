"""认出 switch 文件夹里的移植游戏。

程序文件里没写自己是游戏还是工具，位置也一样（switch/<名字>/），只能看文件夹里有什么：工具大多只有一个 .nro，
最多再带几个设置、说明和图标；移植游戏要自己放游戏文件。下面有一种就算（look 按这个顺序看）：

  so      安卓移植：lib*.so、.obb
  console 主机移植：default.xex、default.xbe、sys/main.dol、.rpx、eboot.bin
  engine  游戏引擎的数据包：.pak、.wad、.pck、data.win、game.droid……
  music   三个以上的音乐、视频
  layout  两个以上游戏常用的文件夹：assets、music、save、mods……
  data    少见类型的数据文件（不是设置、说明、图片、字体）加起来超过 100 KB
  big     除了 .nro 还有 20 MB 以上的数据，用来兜底

日志、缓存、隐藏文件，还有新整合包自己带的文件都不算。认不出的（整个游戏只有一个 .nro 的）由页面列出来让用户选。
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass

from core.needs import NOISE_DIRS, noise

MUSIC_MIN, LAYOUT_MIN = 3, 2
DATA_MIN, BIG_MIN = 100_000, 20_000_000

_SO = re.compile(r"(^|/)lib[^/]*\.so$|\.obb$")
_CONSOLE = re.compile(r"(^|/)default\.(xex|xbe)$|(^|/)sys/main\.dol$|\.rpx$|(^|/)eboot\.bin$")
# ROM 和光盘镜像（.z64、.iso）不放在这里：够大的归 data，空壳、几 KB 的不算
_ENGINE_NAMES = {"data.win", "game.droid", "globalgamemanagers", "global-metadata.dat"}
_ENGINE = set("pak pk3 pk4 wad pck rpf vpk bsp bsa esm cpk afs grp rpa rpyc xp3 love o2r otr swf unity3d obb big "
              "hpi mix xnb gro lvl tmx spvpack rgssad rxdata ldb kart srb".split())
_MUSIC = set("ogg mp3 wav flac opus mid midi xm mod it s3m bik webm mp4 usm ogv aac m4a".split())
_LAYOUT = set("assets game gamedata game_root data levels level maps music sound sounds audio sfx movies video videos textures models "
              "save saves savedata dlc mods lib songs stages characters scripts id1 baseq3 base main".split())
# 工具也常有的类型，多大都不算游戏数据（太大的归 big）
_COMMON = set("txt md html htm json ini cfg conf config log png jpg jpeg gif bmp svg ico ttf otf zip 7z xml db sqlite nacp pem "
              "crt cer sha256sum yml yaml toml css js csv lang po mo elf ovl bin nsp nro bak tmp key keys url pdf".split()) | {""}

# 常见的工具：文件夹里有下载缓存、数据库、图片，看着像游戏，也不当成移植游戏
TOOLS = set("aerofoil aioswitchupdater appstore atmosphereupdater awooinstaller batterydesync breeze chiakiswitch cyberfoil daybreak daybreaks dbi "
            "deepsea edizon edizonse eventraidinjector ftpd goldleaf haze hbmenu hekatetoolbox kefirupdater linkalho lockpick lockpickrcm "
            "moonlight moonlightswitch ncminstaller nxactivitylog nxgallery nxmp nxmtp nxovlloader nxplaza nxshell nxthemesinstaller "
            "simplemodmanager sphaira supermodysseyloader switchcheatsupdater switchtime switchwave sysclkmanager themezer themezernx tinfoil "
            "tinwoo tsvitch ultrahandreload wiliwili".split())

# 数据放在卡根目录的程序：文件夹 → (类别, 程序名字里有的字)。文件夹里有东西就留，switch 里的程序跟着一起留
ROOT_DATA = {
    "kirikiri": ("emus", ("kirikir",)), "p8carts": ("emus", ("fake08", "switchp8")), "reicast": ("emus", ("reicast",)),
    "vita2hos": ("emus", ("vita2hos",)), "3ds": ("emus", ()),
    "wipeout": ("ports", ("wipeout", "wipegame")), "ren'py data": ("ports", ("renpy",)),
}


@dataclass(frozen=True)
class Folder:
    why: str | None      # 是移植游戏的理由（上面那七种），不是就是 None
    size: int = 0
    files: int = 0


def key(name: str) -> str:
    """文件夹名、程序名去掉大小写、符号和结尾的 nx 再比：Abc_NX.nro 和 abc 是一对。"""
    name = name.lower().removesuffix(".nro")
    short = re.sub(r"[ _\-.]+nx$", "", name)
    return re.sub(r"[\W_]+", "", short or name)


def _ext(name: str) -> str:
    return name.rpartition(".")[2] if "." in name else ""


def look(folder: str, skip=lambda rel: False) -> Folder:
    """看一个文件夹。skip(相对路径) 说哪些文件是新整合包带的，不算。大小照实全部算上。"""
    size = files = music = odd = data = 0
    so = console = engine = False
    layout: set[str] = set()
    stack = [(folder, "", True)]
    while stack:
        here, rel, counts = stack.pop()
        try:
            with os.scandir(here) as found:
                entries = list(found)
        except OSError:
            continue
        for e in entries:
            name = e.name.lower()
            path = f"{rel}{name}"
            if e.is_dir(follow_symlinks=False):
                stack.append((e.path, path + "/", counts and name not in NOISE_DIRS and not name.startswith(".")))
                continue
            try:
                amount = e.stat(follow_symlinks=False).st_size
            except OSError:
                amount = 0
            files += 1
            size += amount
            ext = _ext(name)
            if not counts or not amount or ext in ("nro", "nsp") or noise(name) or skip(path):
                continue
            data += amount
            so = so or bool(_SO.search(path))
            console = console or bool(_CONSOLE.search(path))
            engine = engine or ext in _ENGINE or name in _ENGINE_NAMES
            music += ext in _MUSIC
            odd += 0 if ext in _COMMON else amount
            layout.update(p for p in path.split("/")[:-1] if p in _LAYOUT)
    signs = (("so", so), ("console", console), ("engine", engine), ("music", music >= MUSIC_MIN), ("layout", len(layout) >= LAYOUT_MIN),
             ("data", odd >= DATA_MIN), ("big", data > BIG_MIN))
    return Folder(next((why for why, hit in signs if hit), None), size, files)


# ---------- .nro 里带的名字、版本和图标 ----------

@dataclass(frozen=True)
class App:
    name: str = ""
    version: str = ""
    icon: tuple[int, int] = (0, 0)      # 图标在文件里的位置和大小

    @property
    def label(self) -> str:
        return f"{self.name} {self.version}".strip()


_LANGS = (14, 13, 0, 1)      # 名字按这个顺序取：简体中文、繁体中文、英文（美、英），都没有就用第一个有的
MAX_ICON = 1 << 20


def read_app(path: str) -> App:
    """读 .nro 结尾附带的信息（格式见 switchbrew 的 NRO、NACP）。没有或者读不出来就是空的。"""
    try:
        with open(path, "rb") as f:
            head = f.read(0x1C)
            if len(head) < 0x1C or head[0x10:0x14] != b"NRO0":
                return App()
            base = struct.unpack_from("<I", head, 0x18)[0]
            f.seek(base)
            assets = f.read(0x28)
            if len(assets) < 0x28 or assets[:4] != b"ASET":
                return App()
            icon_at, icon_size, nacp_at, nacp_size = struct.unpack_from("<4Q", assets, 8)
            icon = (base + icon_at, icon_size) if 0 < icon_size <= MAX_ICON else (0, 0)
            if nacp_size < 0x3070:
                return App(icon=icon)
            f.seek(base + nacp_at)
            nacp = f.read(0x3070)
    except (OSError, OverflowError, ValueError):
        return App()
    names = [_text(nacp[i * 0x300:i * 0x300 + 0x200]) for i in range(16)]
    name = next((names[i] for i in _LANGS if names[i]), next((n for n in names if n), ""))
    return App(name, _text(nacp[0x3060:0x3070]), icon)


def read_icon(path: str) -> bytes:
    """图标（JPEG）。没有就是空的。"""
    at, size = read_app(path).icon
    if not size:
        return b""
    try:
        with open(path, "rb") as f:
            f.seek(at)
            data = f.read(size)
    except OSError:
        return b""
    return data if data[:3] == b"\xff\xd8\xff" else b""


def _text(raw: bytes) -> str:
    text = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    return "" if "\ufffd" in text else " ".join(text.split())


def newer(have: str, latest: str) -> bool:
    """latest 是不是比 have 新。只比数字，有一边没有数字就当不是。"""
    a, b = ([int(n) for n in re.findall(r"\d+", v)] for v in (have, latest))
    width = max(len(a), len(b))
    return bool(a and b) and b + [0] * (width - len(b)) > a + [0] * (width - len(a))
