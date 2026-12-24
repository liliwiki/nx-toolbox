"""换包规则：决定存储卡上每一项是保留还是清除。

只有三条，按这个顺序判断：
  1. 你手动改过的，听你的
  2. 在黑名单里的，清除
  3. 在白名单里的，保留
其余的一律清除，然后装上新的整合包。

不是可移动存储卡（电脑硬盘、移动硬盘、卡里的子文件夹）时，"其余一律清除"不生效：
只在大气层自己的文件夹里清黑名单和你手动标记的，别的一概不动，整合包里的文件照常覆盖。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from core import patches
from core.needs import CONTENTS, REASONS, Needs, emummc_dirs

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

SYSTEM_ROOTS = ("emummc", "nintendo", "emusd")          # 整合包永远不往这里写
# emuSD 是 hekate-pro 的虚拟存储卡：emusd.ini 记着用哪个 EMUSD，文件式的整张虚拟卡也在里面
SYSTEM_ROOT_NAMES = {"emummc": "emuMMC", "nintendo": "Nintendo", "emusd": "emuSD"}
# hekate-pro 放在 EMUSD 根目录的记号：不从这里启动。删了它，hekate-pro 可能改从 EMUSD 启动，所以不看也不动
NO_BOOT_MARK = ".no_boot_storage"
IGNORED_ROOTS = {"system volume information", "$recycle.bin", ".trashes", ".spotlight-v100", ".fseventsd", NO_BOOT_MARK}
LINUX_ROOTS = ("lakka", "ubuntu", "android", "lineage")
MOD_PATCH_DIRS = patches.PATCH_DIRS   # 画质、帧率 MOD 和系统补丁混放在这里，按补丁打给谁来分，见 patches.py
SWITCH_ROOTS = ("atmosphere", "bootloader", "switch", "config")
PROGRAM_ROOTS = SWITCH_ROOTS      # 程序文件夹：里面的 wav、iso 是程序自带的，不当成用户的影音和 ROM   # 不是存储卡时，只有这些（和整合包的顶层文件夹）里能清理
LIST_FILES = ("atmosphere/whitelist.txt", "atmosphere/blacklist.txt", "whitelist.txt", "blacklist.txt")
SD_LIST_DIRS = ("atmosphere", "")
STORE_DIR = "switch/appstore/.get/packages"   # 软件商店每装一个软件，在这里记一个文件夹，manifest.install 里是装了哪些文件
# 商店软件只留这两处的（软件本身、插件、它们的设置）。系统模块、补丁、SaltySD 这些跟着系统版本走，旧的可能让游戏或系统崩，
# 照原来的规则判断（系统模块按 atmosphere/contents 的规矩、补丁按补丁的规矩）
STORE_KEEP_ROOTS = ("switch", "config")

# kind: guard = 白名单，取消保留前要再确认一次；keep = 白名单；clear = 默认清除
GROUPS = [
    {"id": "emu", "kind": "guard", "icon": "game", "name": "正版系统和虚拟系统", "desc": "正版数据和虚拟系统"},
    {"id": "keys", "kind": "guard", "icon": "key", "name": "密钥和联网证书", "desc": "刷机救砖要用"},
    {"id": "saves", "kind": "keep", "icon": "save", "name": "存档备份", "desc": "备份下来的游戏存档"},
    {"id": "cheats", "kind": "keep", "icon": "spark", "name": "金手指和 MOD", "desc": "各个游戏的金手指和 MOD"},
    {"id": "games", "kind": "guard", "icon": "box", "name": "游戏安装包", "desc": "放在卡上还没安装的游戏"},
    {"id": "emus", "kind": "keep", "icon": "pad", "name": "模拟器和 ROM", "desc": "模拟器和里面的游戏、存档"},
    {"id": "media", "kind": "guard", "icon": "file", "name": "视频和音乐", "desc": "自己放进卡里的视频和音乐"},
    {"id": "amiibo", "kind": "keep", "icon": "tag", "name": "Amiibo 数据", "desc": "模拟的 Amiibo"},
    {"id": "apps", "kind": "keep", "icon": "grid", "name": "商店装的软件", "desc": "在 Switch 软件商店里装的软件和插件"},
    {"id": "linux", "kind": "keep", "icon": "layers", "name": "安卓和 Linux", "desc": "装在卡上的安卓、Linux 系统"},
    {"id": "misc", "kind": "keep", "icon": "list", "name": "白名单里的其他内容", "desc": "插件设置、主题等"},
    {"id": "black", "kind": "clear", "icon": "plug", "name": "黑名单", "desc": "旧插件和主题，留着可能开不了机"},
    {"id": "rest", "kind": "clear", "icon": "folder", "name": "其他文件", "desc": "旧整合包的文件，会换成新的"},
]
NO_SNAPSHOT = ("emu", "games", "media")     # 动辄几十 GB，不进快照
GROUP_DEFAULTS = {g["id"]: g["kind"] != "clear" for g in GROUPS}

# 内置白名单里每条路径属于哪个类别；没列出的归 misc
_WHITE_GROUP = {
    "atmosphere/contents": "cheats", "config/nx-mod-manager": "cheats", "mods2": "cheats",
    "atmosphere/automatic_backups": "keys", "switch/prod.keys": "keys", "switch/prod_emummc.keys": "keys",
    "atmosphere/saves": "saves",
    "config/jksv": "saves", "switch/jksv": "saves", "jksv": "saves", "autoback": "saves", "switch/autobackup-manager": "saves",
    "switch/jksv.nro": "saves", "switch/.overlays/ftpautoback.ovl": "saves",
    "switchroot": "linux", "bootloader/ini": "linux", "emuiibo": "amiibo",
    "emutendo": "emu",     # SX OS 的虚拟系统把 SD 卡上的 Nintendo 文件夹叫 Emutendo
    **{p: "emus" for p in (
        "switch/gbastation.nro", "switch/gbastation", "switch/ppsspp", "switch/noods", "switch/noods.nro",
        "switch/flashnx.nro", "switch/flashnx", "switch/dusklight.nro", "switch/dusklight", "roms", "rom", "onsemu",
        "sloop+", "retroarch",
        "switch/retroarch_switch.nro", "switch/retroarch_switch", "switch/retroarch.nro", "switch/retroarch",
        "nds", "tico", "flashnx", "gbastation", "dusk", "twilitrealm")},
}
# 按扩展名认出来的用户文件，在卡上哪里都保留（拆分的大游戏是一个叫 xxx.nsp 的文件夹，也算）
_EXT_GROUP = {
    **{e: "games" for e in ("nsp", "nsz", "xci", "xcz")},
    **{e: "emus" for e in (
        "nes", "fds", "sfc", "smc", "gb", "gbc", "gba", "nds", "3ds", "cia", "n64", "z64", "v64", "gen", "smd",
        "sms", "gg", "pce", "ngp", "ngc", "ws", "wsc", "a26", "lnx", "32x", "iso", "cso", "chd", "pbp", "gcm", "rvz",
        "wbfs", "cue")},
    **{e: "media" for e in (
        "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "rmvb", "mp3", "flac", "wav", "aac", "m4a", "ogg",
        "ape", "wma", "opus")},
}

_EXTRA_WHITE = ("bootloader/ini", "switch/JKSV.nro", "switch/retroarch_switch.nro", "switch/retroarch_switch", "switch/retroarch.nro",
                "switch/retroarch")

WHY = {"user": "你的设置", "black": "黑名单", "white": "白名单", "default": "不在白名单", "on": "整组保留", "off": "整组不保留",
       "pc": "不是存储卡，不清理", "patchmod": "游戏补丁", **REASONS}
DEFAULT_WHYS = {"default", *REASONS}     # 这些都是"白名单没管到"，按其余一律清除处理


def ext_group(path: str) -> str | None:
    """按扩展名认出来的类别（游戏、ROM、影音），认不出来返回 None。

    path 是卡上的相对路径。程序文件夹里的 ROM、影音扩展名不算（插件自带的音效、资源）；
    nsp 在程序文件夹里也不算（大气层的 exefs.nsp 是系统模块，switch 里的多半是插件前端），xci、nsz、xcz 哪里都算。
    """
    path = norm(path)
    _, dot, ext = path.rpartition("/")[2].rpartition(".")
    group = _EXT_GROUP.get(ext) if dot else None
    top = path.split("/", 1)[0]
    if group and top in PROGRAM_ROOTS and (group != "games" or ext == "nsp"):
        return None
    return group


def norm(path: str) -> str:
    return path.replace("\\", "/").strip().strip("/").lower()


def under(path: str, base: str) -> bool:
    return path == base or path.startswith(base + "/")


def read_list(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    return [line.strip().strip("/\\") for line in lines if line.strip() and not line.lstrip().startswith("#")]


def builtin_lists() -> tuple[list[str], list[str]]:
    white = read_list(DATA_DIR / "whitelist.txt") + list(_EXTRA_WHITE)
    return list(dict.fromkeys(white)), list(dict.fromkeys(read_list(DATA_DIR / "blacklist.txt")))


def sd_lists(sd_root: str) -> tuple[list[str], list[str]]:
    white: list[str] = []
    black: list[str] = []
    for sub in SD_LIST_DIRS:
        white += read_list(Path(sd_root, sub, "whitelist.txt"))
        black += read_list(Path(sd_root, sub, "blacklist.txt"))
    return list(dict.fromkeys(white)), list(dict.fromkeys(black))


@dataclass
class Verdict:
    keep: bool
    why: str
    group: str
    overwritten: bool = False    # 保留下来，但整合包里的同名文件会盖上去


@dataclass
class Node:
    """存储卡上处理方式一致的一项：一个文件，或者整个文件夹。"""
    path: str
    is_dir: bool
    verdict: Verdict
    files: int = 1
    size: int = 0


class RuleSet:
    def __init__(self, groups: dict[str, bool], user: dict[str, str],
                 extra_white: list[tuple[str, str]], extra_black: list[tuple[str, str]],
                 package_files: list[str] | None, card: bool = True, root: str | None = None,
                 known_patch_ids: set[str] | None = None) -> None:
        """extra_white / extra_black 是 (路径, 来源)，来源是 "SD 卡" 或 "整合包"。

        card=False 表示不是可移动存储卡，只清大气层文件夹里的黑名单和手动标记的。
        root 是存储卡的位置；给了就会看卡上的实际情况，空的、用不上的白名单项不留（见 needs.py）。
        """
        self.card = card
        self.groups = {**GROUP_DEFAULTS, **{k: v for k, v in groups.items() if k in GROUP_DEFAULTS}}
        self.user = {norm(p): v for p, v in user.items() if norm(p)}
        white, black = builtin_lists()
        # (小写路径, 来源, 类别, 原始写法)
        self.white = [(r, "内置", "emu", SYSTEM_ROOT_NAMES[r]) for r in SYSTEM_ROOTS]
        self.white += [(norm(p), "内置", _WHITE_GROUP.get(norm(p), "misc"), p) for p in white]
        self.white += [(norm(p), src, "misc", p) for p, src in extra_white if norm(p)]
        self.white += [(p, "内置", "misc", p) for p in LIST_FILES]
        self.black = [(norm(p), "内置", p) for p in black]
        self.black += [(norm(p), src, p) for p, src in extra_black if norm(p)]
        package = {norm(f) for f in package_files or []}
        self._package = package | _ancestors(package)
        self.store: dict[str, str] = store_apps(root, package) if root else {}   # 商店装的：路径 → 商店里的软件名
        self.store_latest: dict[str, str] = {}   # 商店里现在的版本（软件名 → 版本），plan 读到菜单时填
        self.white += [(p, "软件商店", "apps", p) for p in self.store]
        self._package_tops = {f.split("/", 1)[0] for f in package if "/" in f}
        self._package_dirs = {"/".join(f.split("/")[:2]) for f in package if f.count("/") >= 2}   # config/ultrahand 这种两层的文件夹
        # 系统模块的 Build ID：新整合包带的，加上以前读过的整合包里见过的
        self._system_ids = patches.package_ids(package) | set(known_patch_ids or ())
        self._root = root
        self._patch_folders: dict[str, tuple[patches.PatchFolder, str | None]] = {}
        self._switch_copies: dict[str, bool] = {}
        self._switch_roots = set(SWITCH_ROOTS) | self._package_tops
        self._user_inner = _ancestors(self.user)
        self._inner = (_ancestors(p for p, *_ in self.white) | _ancestors(p for p, *_ in self.black)
                       | self._user_inner | {"atmosphere", *MOD_PATCH_DIRS})
        emu_exts = {e for e, g in _EXT_GROUP.items() if g == "emus"}
        self._emummc: list[str] = []
        self.needs = Needs(root, self._package, emu_exts, lambda p: self._evaluate(p).keep) if root else None
        if self.needs:
            self._inner.add("bootloader/ini")     # 启动项一个个看
            # emummc.ini 指到的虚拟系统文件夹：比黑名单优先，在黑名单文件夹里（比如 sxos/emunand）也不能删
            self._emummc = emummc_dirs(root)
            for path in self._emummc:
                self.white.insert(0, (path, "emummc.ini", "emu", path))
                self._inner |= _ancestors([path])
            if self.needs.jksv_dir:               # JKSV 设置里改过存档文件夹，那里也是存档
                self.white.insert(0, (self.needs.jksv_dir, "JKSV 设置", "saves", self.needs.jksv_dir))
                self._inner |= _ancestors([self.needs.jksv_dir])

    def _black(self, path: str) -> bool:
        hits = [b for b, *_ in self.black if under(path, b)]
        if hits and all(b in MOD_PATCH_DIRS for b in hits) and self._patch_mod(path):
            # 整合包（包括卡上旧包留下的名单）常把整个 exefs_patches 拉黑，本意是清掉旧的系统补丁；
            # 里面用户自己装的游戏 MOD 不跟着清，系统补丁照样按黑名单清
            return False
        return bool(hits)

    def _patch_mod(self, path: str) -> bool:
        parts = path.split("/")
        return (len(parts) > 2 and "/".join(parts[:2]) in MOD_PATCH_DIRS and bool(self._root)
                and self.patch_folder("/".join(parts[:3]))[1] is None)

    def group_of(self, path: str) -> str:
        return self._classify(path)[0]

    def _classify(self, path: str) -> tuple[str, str | None]:
        """返回 (类别, 用不上的原因)。白名单管到了但留着没用的，归到"其他文件"，原因见 needs.REASONS。"""
        if any(under(path, p) for p in self._emummc):
            return "emu", None
        if self._black(path):
            return "black", None
        parts = path.split("/")
        hit = next((w for w in self.white if under(path, w[0])), None)
        if hit:
            entry = hit[0]
            if entry in (CONTENTS, "bootloader/ini") and len(parts) > 2:
                entry = "/".join(parts[:3])       # 金手指按每个游戏、启动项按每个文件看
            why = self.needs.reason(entry, hit[2]) if self.needs and entry != CONTENTS else None
            return ("rest", why) if why else (hit[2], None)
        ext = ext_group(path)
        if ext == "media" and parts[0] in self._package_tops:
            return "rest", "plugmedia"      # 整合包自己的文件夹里的音乐、视频是插件带的
        if ext in ("media", "emus") and self._nested_copy(parts):
            return "rest", "nested"         # 比如「新建文件夹/config/ultrahand/sounds/x.wav」：拷错地方的插件文件，不是自己放的影音
        if ext == "games" and self.needs and path.endswith(".nsp") and not self.needs.official_nsp(path):
            return "rest", "front"
        if ext:
            return ext, None
        if parts[0].startswith("l4t-") or parts[0] in LINUX_ROOTS:
            return self._unless_empty("linux", parts[0])
        if "/".join(parts[:2]) in MOD_PATCH_DIRS and len(parts) > 2 and self._root:
            why = self.patch_folder("/".join(parts[:3]))[1]
            return ("rest", why) if why else ("cheats", None)
        return "rest", None

    def _nested_copy(self, parts: list[str]) -> bool:
        """路径里面套着一份大气层、hekate 或者插件的文件夹（不在卡的最外层）。按里面的路径认，不因为外面多一层文件夹就当成影音、ROM 保留。"""
        for i in range(1, len(parts) - 1):
            if parts[i] in ("atmosphere", "bootloader") or (parts[i] == "config" and len(parts) - i >= 3):
                return True
            if parts[i] in PROGRAM_ROOTS and "/".join(parts[i:i + 2]) in self._package_dirs:
                return True
            if parts[i] == "switch" and self._switch_copy("/".join(parts[:i + 1])):
                # 和卡根的 switch 一样：只有白名单里的模拟器，里面的游戏才算自己的
                inner = "/".join(parts[i:])
                return not any(group == "emus" and under(inner, p) for p, _, group, _ in self.white)
        return False

    def _switch_copy(self, folder: str) -> bool:
        """别的文件夹里的 switch 是不是从卡上或整合包里拷来的：旁边有 atmosphere、bootloader，或者里面有插件（.nro、.overlays）。
        都没有就可能是自己起名叫 Switch 的影音文件夹，不算。"""
        if folder not in self._switch_copies:
            self._switch_copies[folder] = bool(self._root) and _looks_like_switch(os.path.join(self._root, *folder.split("/")))
        return self._switch_copies[folder]

    def patch_folder(self, entry: str) -> tuple[patches.PatchFolder, str | None]:
        """exefs_patches/<名字>：里面有什么补丁，和不用留的原因（是游戏 MOD 就是 None）。"""
        if entry not in self._patch_folders:
            full = os.path.join(self._root, *entry.split("/"))
            info = patches.read_folder(full) if os.path.isdir(full) else patches.PatchFolder()
            self._patch_folders[entry] = (info, patches.judge(entry.rsplit("/", 1)[1], info, self._system_ids))
        return self._patch_folders[entry]

    def _unless_empty(self, group: str, entry: str) -> tuple[str, str | None]:
        if self.needs and not self.needs.has_data(entry):
            return "rest", self.needs.profile(entry).why
        return group, None

    def user_rule(self, path: str) -> str | None:
        best = max((p for p in self.user if under(path, p)), key=len, default=None)
        return self.user[best] if best else None

    def evaluate(self, path: str) -> Verdict:
        verdict = self._evaluate(path)
        if not self.card and not verdict.keep and (verdict.why in DEFAULT_WHYS or path.split("/", 1)[0] not in self._switch_roots):
            return Verdict(True, "pc", verdict.group, path in self._package)
        return verdict

    def _evaluate(self, path: str) -> Verdict:
        group, idle = self._classify(path)
        rule = self.user_rule(path)
        if rule:
            # 手动保留的，连整合包的同名文件也不让盖
            return Verdict(rule == "keep", "user", group)
        on = self.groups[group]
        if group == "black":
            return Verdict(True, "on", group, path in self._package) if on else Verdict(False, "black", group)
        if group == "rest":
            return Verdict(True, "on", group, path in self._package) if on else Verdict(False, idle or "default", group)
        kept = "patchmod" if group == "cheats" and "/".join(path.split("/")[:2]) in MOD_PATCH_DIRS else "white"
        return Verdict(True, kept, group, path in self._package) if on else Verdict(False, "off", group)

    def needs_descent(self, path: str) -> bool:
        """文件夹里面有没有处理方式不一样的东西；没有就整个当一项。"""
        if path in self._user_inner:
            return True
        if any(under(p, path) and p != path for p in self._emummc):
            return True                         # 黑名单文件夹里有虚拟系统，往里走
        if path in MOD_PATCH_DIRS:
            return True                         # 补丁文件夹被整个拉黑时也往里走，游戏 MOD 要单独留
        if self._black(path):
            return False
        return path in self._inner

    def may_delete(self, path: str) -> bool:
        """最后一道关：不是存储卡时，大气层文件夹以外的东西绝不删。"""
        return self.card or norm(path).split("/", 1)[0] in self._switch_roots

    def will_install(self, package_path: str) -> bool:
        path = norm(package_path)
        return path.split("/", 1)[0] not in SYSTEM_ROOTS and path != NO_BOOT_MARK and self.user_rule(path) != "keep"

    def listing(self) -> list[dict]:
        """给"规则"表格用。整合包和存储卡自带的名单常和内置的重复，同一条只留最先出现的。"""
        rows = [{"act": "keep" if v == "keep" else "del", "path": p, "src": "你的设置"} for p, v in self.user.items()]
        rows += [{"act": "del", "path": raw, "src": src} for _, src, raw in self.black]
        rows += [{"act": "keep", "path": raw, "src": src} for _, src, group, raw in self.white if self.groups[group]]
        return list({(r["act"], norm(r["path"])): r for r in reversed(rows)}.values())[::-1]


def store_version(root: str, name: str) -> str:
    """商店装的软件是哪个版本（商店记在 info.json 里）。"""
    try:
        with open(os.path.join(root, *STORE_DIR.split("/"), name, "info.json"), encoding="utf-8-sig") as f:
            version = json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        return ""
    return str(version).strip() if version is not None else ""


def store_apps(root: str, package: set[str]) -> dict[str, str]:
    """在 Switch 软件商店里装的软件：商店记的每个软件装了哪些文件（只认 switch/ 和 config/ 里的），连同这条记录。
    软件自己的文件夹（switch/<名字>/）整个算它的，里面有它的设置。新整合包里也带了的软件不算（整合包会装新的）。
    不是从商店装的（自己拷进去的）没有记录，照原来的规则。"""
    folder = os.path.join(root, *STORE_DIR.split("/"))
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return {}
    found: dict[str, str] = {}
    for name in names:
        record = f"{STORE_DIR}/{name}"
        if norm(record + "/manifest.install") in package:
            continue
        try:
            with open(os.path.join(folder, name, "manifest.install"), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        found.setdefault(norm(record), name)
        for line in lines:
            if len(line) < 3 or line[1] != ":":
                continue
            path = norm(line[2:].strip())
            parts = path.split("/")
            if len(parts) > 2 and parts[0] == "switch" and not parts[1].startswith("."):
                path = "/".join(parts[:2])
            if path and path.split("/", 1)[0] in STORE_KEEP_ROOTS:
                found.setdefault(path, name)
    return found


def _ancestors(paths) -> set[str]:
    result: set[str] = set()
    for path in paths:
        parts = path.split("/")
        for i in range(1, len(parts)):
            result.add("/".join(parts[:i]))
    return result


def _looks_like_switch(folder: str) -> bool:
    def entries(path: str) -> list[os.DirEntry]:
        try:
            with os.scandir(path) as found:
                return list(found)
        except OSError:
            return []

    if any(e.name.lower() in ("atmosphere", "bootloader") and e.is_dir() for e in entries(os.path.dirname(folder))):
        return True
    inside = entries(folder)
    if any(e.name.lower() in (".overlays", ".packages") or e.name.lower().endswith(".nro") for e in inside):
        return True
    return any(f.name.lower().endswith(".nro") for e in inside if e.is_dir(follow_symlinks=False) for f in entries(e.path))


def _measure(path: str) -> tuple[int, int]:
    files = size = 0
    for root, _, names in os.walk(path):
        for name in names:
            files += 1
            try:
                size += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return files, size


def _holds_ext(folder: str, rel: str) -> bool:
    """文件夹里有没有按扩展名认得出的游戏、影音。

    不管那一类开没开都往里走：开着就留下，关着也要单独算进那一类，免得几十 GB 的游戏被当成普通文件夹存进快照。
    """
    for here, dirs, names in os.walk(folder):
        sub = os.path.relpath(here, folder).replace("\\", "/")
        base = rel if sub == "." else f"{rel}/{sub}"
        if any(ext_group(f"{base}/{n}") for n in dirs + names):
            return True
    return False


def scan(sd_root: str, rules: RuleSet) -> list[Node]:
    """走一遍存储卡。处理方式一致的文件夹不往里走，所以大的存档、游戏目录不会被遍历。"""
    nodes: list[Node] = []

    def walk(folder: str, rel: str) -> None:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            return
        for entry in entries:
            if not rel and entry.name.lower() in IGNORED_ROOTS:
                continue
            path = f"{rel}/{entry.name}" if rel else entry.name
            key = path.lower()
            is_dir = entry.is_dir(follow_symlinks=False)
            if is_dir and rules.needs_descent(key):
                walk(entry.path, path)
                continue
            verdict = rules.evaluate(key)
            if is_dir and not verdict.keep and verdict.why in DEFAULT_WHYS and _holds_ext(entry.path, key):
                # 一个普通文件夹里放了游戏、视频：往里走，只清别的，游戏留下
                walk(entry.path, path)
                continue
            node = Node(path, is_dir, verdict)
            if is_dir and not verdict.keep:
                node.files, node.size = _measure(entry.path)
            elif not is_dir and (not verdict.keep or verdict.overwritten):
                try:
                    node.size = entry.stat().st_size
                except OSError:
                    pass
            nodes.append(node)

    walk(sd_root, "")
    return nodes
