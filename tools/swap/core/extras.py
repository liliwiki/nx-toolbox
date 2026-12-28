"""附加功能：整合包菜单里能在电脑上做的设置和下载，按类别列出来。

整合包的 switch/.packages 是究极手（Ultrahand）的菜单（脚本怎么照做见 core/ultra.py）。这里读两处：

- 「大气层设置」（More Menu/package.ini）：卡上的（换包时用整合包里的），顺着 package_source 一页页往下读。
  开关（;mode=toggle）、选项（json_source / json_file_source / ini_file_source 列出来的几个选一个）都列出来。
- 「在线下载」：整合包里只有一个「点这刷新一下」，真正的菜单要联网下载一个 zip（现在是 nswiki 的
  hahappify/xlcj/my.zip）解压进 switch/.packages。这里照样下载这个 zip（MENU_URL，地址先从整合包里的
  More/package.ini 找），把里面的文件当成已经在 switch/.packages 里。下载页里每一项是一个「附加内容」（勾选）。
- 另外加了两项菜单里没有、但常有人问的（BUILTIN）：hekate 开机画面停留时间、大气层报错后自动重启的时间。

每一项有三种：toggle（开关）、choice（选一个）、action（做一次，比如下载 amiibo）。
开关和选项的「现在是什么」从卡上读：脚本写了 toggle_state_condition 的按条件；选项只改一个 ini 值的，看那个值；
其余看究极手自己记在 config.ini 里的 footer。整合包里的同一个菜单在主机上看到的也是这个状态。

不能在电脑上做的（要主机的游戏 ID、手动拖动的滑块、要先在主机上选东西……）不列出来，名字放进 skipped 告诉用户；
只是主机上的操作（重启、关机、打开插件）的直接略过。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import struct
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from core import ultra
from core.ultra import Disk, Failure, Runner, Section, Unsupported
from nxsdk import net

MENU_URL = "https://download.nswiki.cn/hahappify/xlcj/my.zip"
PACKAGES = "switch/.packages"
MORE_INI = "More/package.ini"               # 相对 switch/.packages：「在线下载」
SETTINGS_INI = "More Menu/package.ini"      # 相对 switch/.packages：「大气层设置」
DOWNLOAD_INI = "More/download/package.ini"  # 「额外功能下载」那一页：里面的都算「下载内容」
BUILTIN_INI = "builtin/settings.ini"
MENU_MAX = 8 * 1024 * 1024                  # 菜单 zip 现在 25 KB，大得离谱就不是菜单
PROBE_TIMEOUT = 8
TEXT_EXTS = (".ini", ".json", ".txt")

# 分类照整合包自己的菜单分：「大气层设置」那一页（按它的小标题再分）、在线菜单里的「额外功能下载」「应用管理」，
# 「游戏修复」「相册修改」两个小的并成一类
SETTINGS_GROUP = "大气层设置"
DOWNLOADS = "额外功能下载"
REMOVE = "应用管理"            # 菜单里「检查软件更新」「删除应用」：卡上装了的软件，看版本、点一下就删
FIX_GROUP = "游戏和相册"
CATEGORIES = [SETTINGS_GROUP, DOWNLOADS, REMOVE, FIX_GROUP]
SETTINGS_HEADS = {"大气层设置": "常用"}         # 那一页第一段的小标题就是页名，换个说法
MORE_PLACES = {"额外功能下载": (DOWNLOADS, ""), "应用管理": (REMOVE, ""),
               "游戏修复": (FIX_GROUP, "游戏修复"), "相册修改": (FIX_GROUP, "相册修改")}
MORE_GROUP = "更多"            # 在线菜单里上面几样都对不上的小标题，就用小标题本身当分类
BUILTIN_HEADS = {"开机画面停留时间": "系统", "报错后自动重启": "系统", "金手指默认开启": "常用"}
# 菜单里的名字不好懂的，换个说法（存设置用的还是菜单里的名字）
TITLES = {
    "开启记录上次金手指状态": "金手指记忆", "USB3.0开关": "USB 3.0", "UTF8路径支持-虚拟系统": "中文补丁：虚拟系统",
    "UTF8路径支持-真实系统": "中文补丁：真实系统", "极限超频总开关": "极限超频", "硬件改8G专属大气层": "8G 内存专属大气层",
    "插件入口修改": "插件入口", "是否需要按住R": "按住 R 才进插件", "高级重启防误触功能": "防误触",
    "开机默认启动": "开机自动进入", "修复游戏报错问题": "修复游戏报错", "正版系统": "正版系统入口", "虚拟系统": "虚拟系统入口",
    "真实系统": "真实系统入口", "虚拟安全模式": "虚拟安全模式入口", "真实安全模式": "真实安全模式入口", "风扇增强": "风扇曲线",
    "自定义曲线": "自定义风扇曲线",
}
DESCRIPTIONS = {
    "正版系统": "hekate 里的「正版系统」启动项，不加载大气层",
    "虚拟系统": "hekate 里的「虚拟系统」启动项",
    "真实系统": "hekate 里的「真实系统」启动项",
    "虚拟安全模式": "不加载插件和超频的虚拟系统，进不了系统时用",
    "真实安全模式": "不加载插件和超频的真实系统，进不了系统时用",
    "开机默认启动": "开机直接进入选的系统，不停在 hekate 的选择页面",
    "开机画面停留时间": "hekate 开机图显示几秒，这段时间里按住音量减可以进 hekate 菜单",
    "报错后自动重启": "大气层出错（停在报错画面）后，过多久自动重启",
    "UTF8路径支持-虚拟系统": "装上中文补丁，在 hekate 里虚拟系统旁边加一个「虚拟系统-中文路径」启动项，从它进系统就能用中文文件夹、中文存档名。原来的入口不动；主机系统要 18.5.0 或更新",
    "UTF8路径支持-真实系统": "装上中文补丁，在 hekate 里真实系统旁边加一个「真实系统-中文路径」启动项，从它进系统就能用中文文件夹、中文存档名。原来的入口不动；主机系统要 18.5.0 或更新",
    "金手指默认开启": "进游戏时金手指默认就是开着的。默认关，免得金手指让游戏一开就崩",
    "极限超频总开关": "打开会按卡上大气层的版本下载极限超频，关掉换回普通超频插件。超频有风险，进不了系统时到 hekate 的安全模式改回来",
    "硬件改8G专属大气层": "只给硬件改过 8G 内存的主机用",
    "风扇增强": "风扇在什么温度转多快，超静音是整合包默认的",
    "充电速度": "最大充电电流",
    "省电模式": "关掉后台联网服务，减少待机耗电。会影响真实系统联网，建议只在虚拟系统里用",
    "USB3.0开关": "底座的 USB 3.0。手柄有延迟、断连，或者 DBI 连不上电脑时关掉试试",
    "开启记录上次金手指状态": "记住每个游戏上次开了哪些金手指。默认关，免得自动开金手指让游戏崩溃",
    "修复补丁": "系统补丁（sigpatches 等），装游戏、开游戏要用。关掉会删掉这些补丁",
    "没虚拟必开": "没有虚拟系统时打开：真实系统也能装游戏，同时屏蔽序列号、连不上任天堂服务器",
    "高级重启防误触功能": "究极手里的关机、进 hekate、SD 卡挂载要长按才执行",
    "插件入口修改": "从哪个图标进入插件（相册）",
    "是否需要按住R": "打开后要按住 R 再点入口才进插件，不按进原来的功能",
    "修复商店国内源": "把相册里软件商店（sphaira）的源改回国内源",
    "更换相册版本": "相册用新版 sphaira 还是原版 hbmenu",
    "修复游戏报错问题": "游戏打不开、报错时用：删掉 SaltyNX 的例外名单，重装调试插件",
    "防炸大气层保险": "在卡上留一份大气层和重装用的程序，进不了系统时到 hekate 的「更多设置」点「重装大气层」。要先有黑白名单",
}
# 要在主机上先选东西、或者是主机上看信息的页，整页不列，告诉用户
# 值是 True 的列进 skipped 告诉用户；None 的直接略过：更新大气层、下载固件，换包工具本身就是做这个的
SKIP_PAGES = {"创建双虚拟入口": None, "开启单游戏金手指记忆": None, "检查软件更新": None, "软件版本信息": None,
              "更新大气层": None, "旧大气层": None, "更新公告": None, "大型游戏": None}   # 大型游戏文件下载：上游一直是空的，用户说不要
NO_AUTOBOOT = "不自动进入"
CUSTOM = "自定义"              # 风扇曲线拖过滑块以后，预设记成这个
AUTOBOOT, AUTOBOOT_TOGGLE = "*开机默认启动", "自动进入系统"
# 点一次做一次的修复，不是「装了就一直在」的内容：它们写的文件（签名补丁、名单、商店设置）很多整合包本来就带，
# 看文件在不在认不出装没装过。所以不标「卡上已有」，换包也不自动装回，用户自己勾了才做
ONE_OFF = {"修复游戏报错", "在线更新黑白名单", "修复商店国内源"}
# 只对带「在线下载」菜单的整合包有用的（保险留的就是这个包的大气层）：别家的包不列出来
OWN_ONLY = ONE_OFF | {"防炸大气层保险"}
TAIL = re.compile(r"\s*[-–]\s*(\[.*\])?\s*$|\s*(下载|更新)$")

REMOVE_DIR = f"{PACKAGES}/More/Del/"
REMOVE_TAIL = re.compile(r"\s*[-–]\s*(整个)?删除\s*$")
NRO_VERSIONS = "config/ultrahand/NroVersion.ini"     # 商店装软件时记下的版本（[商店里的名字] old=版本）
REPO_JSON = f"{PACKAGES}/More/Dlm/repo.json"
REPO_URL = re.compile(r"download\s+'(https?://[^']+/repo\.json)'\s+'\./Dlm/'")
CONTENTS = "atmosphere/contents"
TITLE_ID = re.compile(r"[0-9A-Fa-f]{16}")
CHEATS_INI = "builtin/cheats.ini"     # 不在卡上，是工具箱按卡上的游戏现生成的
CHEATS_PAGE = "单游戏金手指记忆"

BUILTIN = """[菜单里没有的]
[开机画面停留时间]
;mode=option
json_source '[{"name":"不停留","value":"0"},{"name":"1 秒","value":"1"},{"name":"2 秒","value":"2"},{"name":"3 秒","value":"3"},{"name":"5 秒","value":"5"}]' name
set-ini-val /bootloader/hekate_ipl.ini config bootwait {json_source(*,value)}

[报错后自动重启]
;mode=option
json_source '[{"name":"不自动重启","value":"u64!0x0"},{"name":"5 秒","value":"u64!0x1388"},{"name":"10 秒","value":"u64!0x2710"},{"name":"30 秒","value":"u64!0x7530"},{"name":"1 分钟","value":"u64!0xEA60"}]' name
set-ini-val /atmosphere/config/system_settings.ini atmosphere fatal_auto_reboot_interval {json_source(*,value)}

[金手指默认开启]
;mode=toggle
;toggle_state_condition=matching_ini_val /atmosphere/config/system_settings.ini atmosphere dmnt_cheats_enabled_by_default u8!0x1
on:
set-ini-val /atmosphere/config/system_settings.ini atmosphere dmnt_cheats_enabled_by_default u8!0x1
off:
set-ini-val /atmosphere/config/system_settings.ini atmosphere dmnt_cheats_enabled_by_default u8!0x0
"""
# 整合包菜单自己的问题，读菜单时顺手改掉（键是小写的卡上路径，值是 (原文, 改成)；原文对不上就不改）：
# 极限超频现在下载的是 atmosphere/kips/loader.kip，菜单只认 hoc.kip：打开后还显示关，关掉也不删 loader.kip
FIXES = {
    "switch/.packages/more menu/package.ini": [
        ("toggle_state_condition=path_exists '/atmosphere/kips/hoc.kip'",
         "toggle_state_condition=path_exists '/atmosphere/kips/hoc.kip|/atmosphere/kips/loader.kip'"),
        ("off:\nexec {local_ip}\nexec 极限超频关\n", "off:\nexec {local_ip}\nexec 极限超频关\ndel /atmosphere/kips/loader.kip\n"),
    ],
}


def fix_menu(rel: str, text: str) -> str:
    """把 FIXES 里的改动用到这个菜单文件上（换行是 \\r\\n 的也认）。"""
    fix = FIXES.get(_key(rel), [])
    if callable(fix):
        return fix(text)
    for old, new in fix:
        if "\r\n" in text:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        text = text.replace(old, new)
    return text


def _clean(name: str) -> str:
    return name.lstrip("*@").strip()


def _title(name: str) -> str:
    """菜单里的名字去掉前面的 *、后面的「 - [说明]」「下载」。"""
    clean = _clean(name)
    return TAIL.sub("", clean).strip() or clean


def _key(rel: str) -> str:
    return rel.strip("/").lower()


def _join(base: str, rel: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), rel))


def _table_text(sections: list[Section]) -> str:
    """[$] 表格里给人看的字：一行的左右两半连起来，行与行之间用逗号。带 {变量} 的、空的不要。"""
    rows = []
    for section in sections:
        if section.name != "$" and section.options.get("mode") != "table":
            continue
        for line in section.lines:
            if not line.startswith(("'", '"')):
                continue            # list_file_source 这类命令不是字
            parts = re.findall(r"'([^']*)'|\"([^\"]*)\"", line)
            text = "".join(a or b for a, b in parts).strip()
            if text and "{" not in text and "耐心等待" not in text and "以下" not in text:   # 「目前保留以下文件夹」后面跟的列表不带过来
                rows.append(text.rstrip("，。,. "))
    return "，".join(rows) + ("。" if rows else "")


def _int(text: str | None, default: int) -> int:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return default


def _size_text(size: int | None) -> str:
    if not size:
        return ""
    if size < 1048576:
        return f"{max(1, round(size / 1024))} KB"
    return f"{size / 1048576:.1f} MB"


# ---------- 一项 ----------

@dataclass
class Choice:
    name: str                      # 存设置、写 footer 用的原名
    lines: list[str]
    pick: dict | None = None       # {json_source(*,key)} 这类变量取的那一项

    @property
    def label(self) -> str:
        return re.sub(r"\s+", " ", self.name).strip()


@dataclass
class Item:
    id: str                        # 菜单文件（相对 switch/.packages）#节名
    kind: str                      # toggle / choice / action
    name: str                      # 菜单里的节名
    title: str
    group: str                     # 第一层的分类
    desc: str
    here: str                      # 菜单文件所在的文件夹（卡上的相对路径），./ 从这里算
    section: Section
    builtin: bool = False
    presets: list[Choice] = field(default_factory=list)    # 一组「点一下就换成某个预设」的项合成的选项（风扇曲线）
    extra: list[Choice] = field(default_factory=list)      # 加在选项最前面的（开机自动进入的「不自动进入」）
    size: int | None = None
    sub: str = ""                  # 放在分类下面的哪一页里（自定义风扇曲线、单游戏金手指记忆）；空的直接列在分类里
    part: str = ""                 # 那一页里的小标题（手持、底座）
    low: int = 0                   # 数值（滑块）的范围
    high: int = 255
    suggest: list[str] = field(default_factory=list)    # 自建入口：可以用的名字
    remove: bool = False           # 删除软件：点一下马上做，不记、不跟着换包
    pick: dict | None = None       # 一个选项拆出来的 action（删除其它杂项里的每一项）：选的是哪个
    head: str = ""                 # 分类页里的小标题（照整合包菜单：常用、系统、功能开关）

    @property
    def label(self) -> str:
        """说做了什么时用的名字：分页里的带上页名（自定义风扇曲线：手持 33°C）。"""
        return f"{self.sub}：{(self.part + ' ') if self.part else ''}{self.title}" if self.sub else self.title

    @property
    def content(self) -> bool:
        """装了就一直在卡上的下载内容（补丁、amiibo），看文件就知道装没装过。"""
        return self.kind == "action" and not self.remove and self.title not in ONE_OFF

    def accepts(self, value, disk: Disk | None = None) -> bool:
        """value 是不是这一项能设的值。"""
        if self.kind == "toggle":
            return isinstance(value, bool)
        if self.kind == "number":
            return isinstance(value, int) and not isinstance(value, bool) and self.low <= value <= self.high
        if self.kind == "choice":
            return isinstance(value, str) and value in [c.name for c in (self.choices(disk) if disk else self.presets + self.extra)]
        return False

    def conflicts(self, other: "Item") -> bool:
        """改了这一项，另一项记着的值就作废：风扇曲线的预设和自定义滑块改的是同一份曲线。"""
        return self.here == other.here and {self.kind, other.kind} == {"number", "choice"} and bool(self.presets or other.presets)

    # ---- 开关 ----
    def toggle_lines(self, on: bool) -> list[str]:
        head, on_lines, off_lines = ultra.toggle_parts(self.section.lines)
        return head + (on_lines if on else off_lines)

    # ---- 选项 ----
    def source(self) -> tuple[list[str], list[str]]:
        """(列选项的那一行和 filter, 选了以后做的命令)。"""
        src, rest = [], []
        for line in self.section.lines:
            word = ultra.split_command(line)[0].lower()
            (src if word in ultra.SOURCES or word == "filter" else rest).append(line)
        return src, rest

    def choices(self, disk: Disk, read=None) -> list[Choice]:
        """read：读菜单自带的文件（在线菜单里的 json）用的，默认读卡上的。"""
        if self.presets:
            return list(self.presets)
        src, rest = self.source()
        if not src:
            return list(self.extra)
        tokens = ultra.split_command(src[0])
        kind, arg = tokens[0].lower(), tokens[1] if len(tokens) > 1 else ""
        key = tokens[2] if len(tokens) > 2 else "name"
        found: list[Choice] = []
        if kind in ("json_source", "json_file_source"):
            text = arg if kind == "json_source" else (read or disk.read_text)(Runner.path(arg, self.here))
            for entry in ultra.load_json(text):
                if key in entry:
                    found.append(Choice(str(entry[key]), rest, {**{k: str(v) for k, v in entry.items()}, "*": str(entry[key])}))
        elif kind == "ini_file_source":
            skip = {ultra.split_command(l)[1] for l in src[1:] if len(ultra.split_command(l)) > 1}
            for name, _ in ultra.ini_sections(disk.read_text(Runner.path(arg, self.here)) or ""):
                if name not in skip:
                    found.append(Choice(name, rest, {"*": name}))
        elif kind == "list_file_source":
            for line in (disk.read_text(Runner.path(arg, self.here)) or "").splitlines():
                if line.strip() and "{" not in line:
                    found.append(Choice(line.strip(), rest, {"*": line.strip()}))
        return self.extra + found

    def footer_file(self) -> str:
        return posixpath.join(self.here, "config.ini")

    def footer(self, disk: Disk, name: str | None = None, key: str = "footer") -> str | None:
        return ultra.ini_get(disk.read_text(self.footer_file()), name or self.name, key)

    def value(self, disk: Disk) -> bool | str | None:
        """卡上现在是什么：开关 True/False，选项是选项的原名（对不上任何一个是 None），action 是 None。"""
        runner = Runner(disk)
        if self.kind == "toggle":
            condition = self.section.options.get("toggle_state_condition")
            if condition:
                try:
                    return runner.condition(ultra.split_command(condition), self.here)
                except Unsupported:
                    return None
            saved = self.footer(disk)
            if saved in ("On", "Off"):
                return saved == "On"
            return self.section.options.get("mode", "").lower() == "toggle?on"
        if self.kind == "number":
            saved = self.footer(disk, key="value")
            return int(saved) if saved is not None and saved.strip().lstrip("-").isdigit() else None
        if self.kind != "choice":
            return None
        choices = self.choices(disk)
        names = [c.name for c in choices]
        if self.name == AUTOBOOT:
            return self._autoboot(disk, names)
        if self.presets:
            key = self._preset_key()
            saved = self.footer(disk, key) if key else None
            return saved if saved in names or saved == CUSTOM else None
        inferred = self._from_ini(disk, choices)
        if inferred is not None:
            return inferred
        saved = self.footer(disk)
        if saved in names:
            return saved
        default = self.section.options.get("footer")
        return next((n for n in names if default and (n == default or n.startswith(default + " "))), None)

    def _autoboot(self, disk: Disk, names: list[str]) -> str | None:
        text = disk.read_text("bootloader/hekate_ipl.ini") or ""
        index = ultra.ini_get(text, "config", "autoboot")
        if index is None or not index.strip().isdigit():
            return None
        if int(index) == 0:
            return NO_AUTOBOOT if NO_AUTOBOOT in names else None
        entries = [n for n, _ in ultra.ini_sections(text) if n != "config"]
        name = entries[int(index) - 1] if int(index) <= len(entries) else None
        return name if name in names else None

    def _from_ini(self, disk: Disk, choices: list[Choice]) -> str | None:
        """选项只是把一个 ini 值改成选的那一项的某个字段：看卡上那个值是哪一项的。"""
        _, rest = self.source()
        pattern = re.compile(r"\{(json_source|json_file_source)\(\*,(\w+)\)\}")
        sets = [t for t in map(ultra.split_command, rest) if t[0].lower() in ("set-ini-val", "set-ini-value")
                and len(t) == 5 and pattern.fullmatch(t[4]) and "{" not in "".join(t[1:4])]
        if len(sets) != 1:
            return None
        field_name = pattern.fullmatch(sets[0][4]).group(2)
        current = ultra.ini_get(disk.read_text(Runner.path(sets[0][1], self.here)), sets[0][2], sets[0][3])
        for choice in choices:
            pick = choice.pick or {}
            if current is None and "remove" in pick.get("command", ""):
                return choice.name         # 删掉这个键的那一项（比如充电速度的「默认」）
            if current is not None and ultra.same_value(current, pick.get(field_name)):
                return choice.name
        return None

    def _preset_key(self) -> str | None:
        first = ultra.split_command(self.presets[0].lines[0]) if self.presets and self.presets[0].lines else []
        return first[2] if len(first) >= 5 else None

    # ---- 照做 ----
    def apply(self, runner: Runner, value=None) -> None:
        """在 runner 的虚拟卡上做这一项。value：开关 True/False，选项是选项原名。"""
        disk = runner.disk
        if self.kind == "action":
            before = disk.changes
            runner.message = ""
            runner.pick = self.pick
            try:
                runner.run(self.section.lines, self.here)
            finally:
                runner.pick = None
            if disk.changes == before and runner.message:
                raise Failure(runner.message)       # 什么也没做、只提示了一句（比如「请先下载黑白名单」）
            return
        if self.kind == "number":
            # 和主机上拖滑块一样：值记在这一页的 config.ini（[节名] value=），再照做这一节（{value} 换成这个值）
            self._set_footer(disk, str(int(value)), "value")
            runner.number = int(value)
            try:
                runner.run(self.section.lines, self.here)
            finally:
                runner.number = None
            return
        if self.kind == "toggle":
            runner.run(self.toggle_lines(bool(value)), self.here)
            if not self.builtin and not self.section.options.get("toggle_state_condition"):
                self._set_footer(disk, "On" if value else "Off")
            return
        choice = next((c for c in self.choices(disk) if c.name == value), None)
        if choice is None:
            raise Failure(f"「{self.title}」没有「{value}」这一项了")
        runner.pick = choice.pick
        try:
            runner.run(choice.lines, self.here)
        finally:
            runner.pick = None
        if not self.builtin and not self.presets and choice not in self.extra:
            mode = self.section.options.get("mode", "")
            if mode == "named_step_trackbar":
                index = [c.name for c in self.choices(disk)].index(choice.name)
                self._set_footer(disk, str(index), "index")
                self._set_footer(disk, choice.name, "value")
            else:
                self._set_footer(disk, choice.name)

    def _set_footer(self, disk: Disk, value: str, key: str = "footer") -> None:
        ini = ultra.IniText(disk.read(self.footer_file()))
        ini.set(self.name, key, value)
        disk.write_bytes(self.footer_file(), ini.encode())

    def public(self, disk: Disk | None, values: bool = True) -> dict:
        """给页面的样子。values=False：卡上的状态读不到（没插卡，disk 是空的），只列选项不给当前值。"""
        data = {"id": self.id, "kind": self.kind, "title": self.title, "group": self.group, "head": self.head, "desc": self.desc,
                "size": _size_text(self.size), "sub": self.sub, "part": self.part, "remove": self.remove}
        if self.kind == "number":
            data.update(low=self.low, high=self.high)
        if self.kind == "choice":
            choices = self.choices(disk) if disk else self.presets + self.extra
            data["choices"] = [{"value": c.name, "label": c.label} for c in choices]
        if disk and values and self.kind != "action":
            data["value"] = self.value(disk)
        return data

    @property
    def urls(self) -> list[str]:
        """第一段要下载的（不带变量的）地址，用来问大小。"""
        head, blocks = ultra.split_try(self.section.lines)
        lines = head + (blocks[0] if blocks else [])
        return [t[1] for t in map(ultra.split_command, lines)
                if t[0].lower() in ("download", "download-no-retry") and len(t) > 2 and "{" not in t[1]
                and t[1].lower().startswith(("http://", "https://"))]


HEKATE = "bootloader/hekate_ipl.ini"
CREATE_DIR = f"{PACKAGES}/More Menu/create"
ENTRY_NAME = re.compile(r"[^\[\]'\"=\r\n\\]{1,24}")


class EntriesItem(Item):
    """自建虚拟系统入口（菜单里的「创建双虚拟入口」）：卡上有好几个虚拟系统（emuMMC 下的文件夹）时，给每个在 hekate 里加一个启动项。
    值是 [{"name": 入口名, "folder": emuMMC 下的文件夹}]，就是 hekate 里写了 emupath 的那些启动项。
    主机上要先选文件夹、再从名字列表里选，这里一次填好；写法照菜单里的「再选择入口名称」「选择删除系统入口」。"""

    @classmethod
    def make(cls, builder: "_Builder") -> "EntriesItem | None":
        text = builder.read(f"{CREATE_DIR}/create.ini")
        if text is None:
            return None
        names = builder.read(f"{CREATE_DIR}/name.txt") or ""
        item = cls(f"{PACKAGES}/More Menu/create/create.ini#entries", "entries", "创建双虚拟入口", "自建虚拟系统入口",
                   SETTINGS_GROUP, "卡上有好几个虚拟系统时，给每个在 hekate 里加一个启动项", CREATE_DIR, Section("entries", {}, []),
                   head="系统")
        item.suggest = [n.strip() for n in names.splitlines() if n.strip() and "{" not in n]
        return item

    def value(self, disk: Disk) -> list[dict]:
        found = []
        for name, _ in ultra.ini_sections(disk.read_text(HEKATE) or ""):
            path = ultra.ini_get(disk.read_text(HEKATE), name, "emupath")
            if name != "config" and path:
                found.append({"name": name, "folder": path.strip().strip("/").split("/", 1)[-1]})
        return sorted(found, key=lambda e: e["name"])

    def accepts(self, value, disk: Disk | None = None) -> bool:
        if not isinstance(value, list) or len(value) > 16:
            return False
        names = [e.get("name") for e in value if isinstance(e, dict)]
        return len(names) == len(value) == len(set(names)) and all(
            isinstance(e.get("folder"), str) and isinstance(e.get("name"), str) and ENTRY_NAME.fullmatch(e["name"])
            and e["name"] != "config" and re.fullmatch(r"[^/\\]+", e["folder"]) for e in value)

    @staticmethod
    def normal(value: list[dict]) -> list[dict]:
        return sorted(({"name": e["name"].strip(), "folder": e["folder"]} for e in value), key=lambda e: e["name"])

    @staticmethod
    def folders(disk: Disk) -> list[str]:
        return sorted(n for n in disk.children("emuMMC") if disk.is_dir(f"emuMMC/{n}")) if disk.is_dir("emuMMC") else []

    def apply(self, runner: Runner, value=None) -> None:
        disk = runner.disk
        want = {e["name"]: e["folder"] for e in value or []}
        have = {e["name"]: e["folder"] for e in self.value(disk)}
        lines = []
        for name in have:
            if name not in want:
                lines += [f"remove-ini-section /{HEKATE} '{name}'", f"remove-ini-section '/{PACKAGES}/More Menu/SPC/config.ini' '{name}'"]
        for name, folder in want.items():
            if have.get(name) == folder:
                continue
            if not ENTRY_NAME.fullmatch(name) or name == "config":
                raise Failure(f"入口名「{name}」不能用")
            if not disk.is_dir(f"emuMMC/{folder}"):
                raise Failure(f"卡上没有虚拟系统文件夹 emuMMC/{folder}")
            lines += [f"remove-ini-section /{HEKATE} '{name}'"] + [f"set-ini-val /{HEKATE} '{name}' {k} '{v}'" for k, v in (
                ("emummcforce", "1"), ("pkg3", "atmosphere/package3"), ("cal0blank", "1"), ("kip1", "atmosphere/kips/*"),
                ("emupath", f"emuMMC/{folder}"), ("atmosphere", "1"), ("logopath", "bootloader/bootlogo.bmp"),
                ("icon", "bootloader/res/icon_Atmosphere_emunand.bmp"))]
        if lines:
            lines.append(f"exec data '/{PACKAGES}/More Menu/boot_package.ini'")    # 菜单里每次改完入口都重排开机自动进入的序号
            runner.run(lines, self.here)

    def public(self, disk: Disk | None, values: bool = True) -> dict:
        data = super().public(None)
        data.update(names=self.suggest, folders=self.folders(disk) if disk and values else [])
        if disk and values:
            data["value"] = self.value(disk)
        return data


# ---------- 读菜单 ----------

@dataclass
class Catalog:
    items: list[Item]
    skipped: list[str]             # 菜单里有、但在电脑上做不了的（名字）
    settings: bool                 # 卡上（或整合包里）有「大气层设置」的菜单
    missing: list[str] = field(default_factory=list)    # 菜单里有入口、但指向的那页文件不在（整合包作者还没放）

    def find(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)

    def hide_own(self) -> None:
        """整合包和卡上都没有「在线下载」菜单，用的是默认那份：去掉只对带这个菜单的包有用的。"""
        self.items = [i for i in self.items if i.title not in OWN_ONLY]

    def groups(self, disk: Disk | None, values: bool = True) -> list[dict]:
        order = {name: i for i, name in enumerate(CATEGORIES)}
        groups: dict[str, list[dict]] = {}
        for item in self.items:
            groups.setdefault(item.group, []).append(item.public(disk, values))
        names = sorted(groups, key=lambda g: (order.get(g, len(CATEGORIES)), g))
        return [{"name": name, "items": groups[name]} for name in names]


class _Reader:
    """读菜单文件：texts（在线菜单、内置的）优先，没有再读卡上的。"""

    def __init__(self, disk: Disk, texts: dict[str, str]) -> None:
        self.disk, self.texts = disk, texts

    def __call__(self, rel: str) -> str | None:
        text = self.texts.get(_key(rel))
        text = text if text is not None else self.disk.read_text(rel)
        return fix_menu(rel, text) if text is not None else None


def _problem(lines: list[str], here: str, read, sources: set[str], seen: set | None = None) -> str | None:
    """这些命令在电脑上能不能做：不能的话返回原因（不认识的命令或变量），只是主机上的操作返回 device。
    exec 到的节也看（每一节只看一次：脚本里互相 exec 的很多，不记着会看很多遍）。"""
    seen = set() if seen is None else seen
    names = ultra.command_names(lines)
    real = [n for n in names if not n.startswith("{")]
    unknown = [n for n in real if n not in ultra.COMMANDS]
    if unknown:
        return unknown[0]
    bad = ultra.placeholders(lines) - ultra.FUNCTIONS - sources
    if bad:
        return "{" + sorted(bad)[0] + "}"
    if real and all(n in ultra.DEVICE_ONLY or n in ultra.IGNORED for n in real) and any(n in ultra.DEVICE_ONLY for n in real):
        return "device"
    for line in lines:
        tokens = ultra.split_command(line)
        if tokens[0].lower() != "exec" or len(tokens) < 2 or "{local_ip}" in tokens[1]:
            continue
        try:
            file = Runner.path(tokens[2], here) if len(tokens) > 2 and "{" not in tokens[2] else posixpath.join(here, "boot_package.ini")
        except Unsupported as exc:
            return str(exc)
        text = read(file)
        if text is None:
            continue
        targets = [s for s in ultra.parse_menu(text) if "{" in tokens[1] or s.name == tokens[1]]
        for target in targets:
            key = (_key(file), target.name)
            if key in seen:
                continue
            seen.add(key)
            reason = _problem(target.lines, posixpath.dirname(file), read, sources, seen)
            if reason and reason != "device":
                return reason
    return None


def _refreshes_menu(lines: list[str]) -> bool:
    """「点这刷新一下」：下载菜单 zip 解压进 switch/.packages，不算附加功能。"""
    for tokens in map(ultra.split_command, lines):
        if tokens[0].lower() == "unzip" and len(tokens) > 2 and tokens[2].strip("/").lower() == PACKAGES:
            return True
    return False


class _Builder:
    def __init__(self, disk: Disk, texts: dict[str, str]) -> None:
        self.disk, self.read = disk, _Reader(disk, texts)
        self.items: list[Item] = []
        self.skipped: list[str] = []
        self.seen: set[str] = set()
        self._repo: dict | None = None
        self.missing: list[str] = []

    def visible(self, section: Section, here: str) -> bool:
        condition = section.options.get("visibility_condition")
        if not condition:
            return True
        try:
            return Runner(self.disk).condition(ultra.split_command(condition), here)
        except Unsupported:
            return False

    def page(self, rel: str, title: str, place: tuple[str, str], builtin: bool = False, heads=None) -> list[Item]:
        """读一页，返回这一页（连同它下面的页）列出来的项。place 是放在哪：(分类, 小标题)；
        heads 给了的话（第一层的两页），这一页里每个小标题按它换 place，下面的页跟着外面的走。"""
        if _key(rel) in self.seen:
            return []
        self.seen.add(_key(rel))
        text = self.read(rel)
        if text is None:
            return []
        sections = ultra.parse_menu(text)
        here = posixpath.dirname(rel)
        page_id = rel[len(PACKAGES) + 1:] if rel.lower().startswith(PACKAGES.lower() + "/") else rel
        found: list[Item] = []
        header = title
        for section in sections:
            name, opts = section.name, section.options
            if name == "$" or opts.get("mode") == "table":
                continue
            if not section.lines:
                header = _clean(name) or header
                if heads:
                    place = heads(header)
                continue
            if not self.visible(section, here):
                continue
            clean = _title(name)
            skip = next((SKIP_PAGES[w] for w in SKIP_PAGES if w in _clean(name)), False)
            if skip is not False:
                if skip:
                    self.skipped.append(_clean(name))
                continue
            if "hos_version" in opts:
                self.skipped.append(_clean(name))   # 按主机系统版本决定的
                continue
            source = next((ultra.split_command(l) for l in section.lines if l.lower().startswith("package_source")), None)
            if source:
                sub_rel = _join(rel, source[1]) if len(source) > 1 else ""
                is_download = sub_rel.lower().endswith(DOWNLOAD_INI.lower())
                before = len(self.skipped)
                sub = self.page(sub_rel, clean, (DOWNLOADS, "") if is_download else place, builtin) if sub_rel else []
                if not sub and sub_rel and self.read(sub_rel) is None:
                    del self.skipped[before:]        # 指向的菜单文件不在（作者还没放上来）
                    self.missing.append(_clean(name))
                elif not sub and (len(self.skipped) > before or not sub_rel):
                    del self.skipped[before:]        # 整页都做不了：只报这一页的名字
                    self.skipped.append(_clean(name))
                if len(sub) == 1 and sub[0].kind == "action" and not sub[0].builtin and not sub[0].remove:
                    only = sub[0]                    # 一页只有一项（下载页里的每一项）：用外面的名字和那页的说明
                    only.title = TITLES.get(clean, _title(clean))
                    only.desc = DESCRIPTIONS.get(clean) or DESCRIPTIONS.get(only.name) or _table_text(
                        ultra.parse_menu(self.read(sub_rel) or "")) or only.desc
                found += sub
                continue
            item = self.item(section, page_id, here, header, place, builtin, title)
            if item and rel.lower().startswith(REMOVE_DIR.lower()):
                found += self._removals(item)
            elif item:
                found.append(item)
        found = self._merge(found, sections, page_id, title, place)
        self.items += [i for i in found if i not in self.items]
        return found

    def item(self, section: Section, page_id: str, here: str, header: str, place: tuple[str, str], builtin: bool,
             page_title: str = "") -> Item | None:
        name, opts = section.name, section.options
        clean = _title(name)
        mode = opts.get("mode", "").lower()
        words = ultra.command_names(section.lines)
        has_source = any(w in ultra.SOURCES for w in words)
        if mode.startswith("toggle"):
            kind = "toggle"
        elif mode == "trackbar":
            kind = "number"
        elif has_source:
            kind = "choice"
        elif mode in ("", "default"):
            kind = "action"
        else:
            self.skipped.append(_clean(name))        # 滑块（音量、自定义风扇曲线）只能在主机上拖
            return None
        if kind == "action" and _refreshes_menu(section.lines):
            return None
        if "file_source" in words:
            self.skipped.append(_clean(name))
            return None
        sources = {w for w in words if w in ultra.SOURCES} if kind == "choice" else {"value"} if kind == "number" else set()
        lines = section.lines
        if kind == "choice":
            lines = [l for l in lines if ultra.split_command(l)[0].lower() not in ultra.SOURCES | {"filter"}]
        reason = _problem(lines, here, self.read, sources)
        if reason == "device":
            return None
        if reason:
            self.skipped.append(_clean(name))
            return None
        title = TITLES.get(_clean(name), clean)
        item = Item(f"{page_id}#{name}", kind, name, title, place[0], DESCRIPTIONS.get(_clean(name), ""), here, section,
                    builtin=builtin, head=place[1])
        if kind == "number":
            # 自定义风扇曲线这种一页滑块：单独放一页，按小标题（手持、底座）分开；「33°C?H」显示成「33°C」
            item.sub = TITLES.get(page_title, page_title)
            item.part = header if header != page_title else ""
            item.title = re.sub(r"\?[A-Za-z]$", "", clean)
            item.low, item.high = _int(opts.get("min_value"), 0), _int(opts.get("max_value"), 100)
        return item

    def _removals(self, item: Item) -> list[Item]:
        """「删除应用」里的项：每个装了的软件一项（看得见的才是卡上有的）。「删除其它杂项」是一个选项，拆成每项一个，
        卡上有它的路径才列。"""
        item.group, item.head, item.remove, item.desc = REMOVE, "", True, ""
        item.title = REMOVE_TAIL.sub("", _clean(item.name)).strip() or item.title
        if item.kind == "action":
            item.desc = self._version(item)
            return [item]
        if item.kind != "choice":
            return []
        found = []
        for choice in item.choices(self.disk, self.read):
            pick = choice.pick or {}
            paths = [v for k, v in sorted(pick.items()) if k.startswith("path") and v]
            if not any(self.disk.exists(Runner.path(p, item.here).rstrip("/")) for p in paths):
                continue
            found.append(Item(f"{item.id}#{choice.name}", "action", choice.name, REMOVE_TAIL.sub("", choice.name).strip(),
                              REMOVE, "", item.here, Section(choice.name, {}, choice.lines), remove=True, pick=pick))
        return found

    def _version(self, item: Item) -> str:
        """检查软件更新：商店装的软件，卡上记着装的是哪个版本，和商店里现在的版本比一下。"""
        names = [t[2] for t in map(ultra.split_command, item.section.lines)
                 if t[0].lower() == "remove-ini-section" and len(t) > 2 and t[1].strip("/").lower() == NRO_VERSIONS.lower()]
        if not names:
            return ""
        have = ultra.ini_get(self.disk.read_text(NRO_VERSIONS), names[0], "old")
        if self._repo is None:
            try:
                data = json.loads(self.read(REPO_JSON) or "")
                self._repo = {str(p.get("title")): str(p.get("version")) for p in data.get("packages", []) if isinstance(p, dict)}
            except (ValueError, AttributeError):
                self._repo = {}
        latest = self._repo.get(names[0])
        if have and latest and have != latest:
            return f"有新版本：装的是 {have}，商店里是 {latest}"
        if have:
            return f"版本 {have}" + ("，是最新的" if latest == have else "")
        return f"商店里的最新版本 {latest}" if latest else ""

    def _merge(self, found: list[Item], sections: list[Section], page_id: str, title: str, place: tuple[str, str]) -> list[Item]:
        # 开机自动进入：「自动进入系统」开关关掉就是「不自动进入」，并进「开机默认启动」的选项里
        boot = next((i for i in found if i.name == AUTOBOOT and i.kind == "choice"), None)
        toggle = next((i for i in found if i.name == AUTOBOOT_TOGGLE and i.kind == "toggle"), None)
        if boot and toggle:
            boot.extra = [Choice(NO_AUTOBOOT, toggle.toggle_lines(False))]
            found = [i for i in found if i is not toggle]
        # 一页里几个「点一下换成某个预设」的项，都只是改同一个 footer：合成一个选项（风扇曲线）
        presets = [i for i in found if i.kind == "action" and self._preset_of(i)]
        keys = {self._preset_of(i)[0] for i in presets}
        if len(presets) >= 2 and len(keys) == 1:
            first = presets[0]
            merged = Item(f"{page_id}#presets", "choice", next(iter(keys)), TITLES.get(title, title),
                          place[0], DESCRIPTIONS.get(title, ""), first.here, first.section,
                          presets=[Choice(self._preset_of(i)[1], i.section.lines) for i in presets], head=place[1])
            index = found.index(first)
            found = [i for i in found if i not in presets]
            found.insert(index, merged)
        return found

    @staticmethod
    def _preset_of(item: Item) -> tuple[str, str] | None:
        first = ultra.split_command(item.section.lines[0]) if item.section.lines else []
        if len(first) == 5 and first[0].lower() in ("set-ini-val", "set-ini-value") and first[3] == "footer" \
                and posixpath.basename(first[1]) == "config.ini" and first[1].startswith("./"):
            return first[2], first[4]
        return None


def _cheat_games(disk: Disk) -> list[tuple[str, int]]:
    """卡上放了金手指的游戏：(游戏 ID, 金手指文件数)。"""
    games = []
    for name in sorted(disk.children(CONTENTS), key=str.upper) if disk.is_dir(CONTENTS) else []:
        cheats = f"{CONTENTS}/{name}/cheats"
        if TITLE_ID.fullmatch(name) and disk.is_dir(cheats):
            count = len([n for n in disk.children(cheats) if n.lower().endswith(".txt") and n.lower() != "toggles.txt"])
            if count:
                games.append((name.upper(), count))
    return games


def _cheats_menu(games: list[tuple[str, int]]) -> str:
    """单游戏金手指记忆：每个有金手指的游戏一个开关，开着就是有 cheats/toggles.txt（大气层见到它就记住这个游戏的金手指开关）。"""
    parts = []
    for tid, _ in games:
        toggles = f"/{CONTENTS}/{tid}/cheats/toggles.txt"
        parts.append(f"[{tid}]\n;mode=toggle\n;toggle_state_condition=path_exists '{toggles}'\non:\ntouch '{toggles}'\noff:\ndel '{toggles}'\n")
    return "\n".join(parts)


def build(disk: Disk, texts: dict[str, str] | None = None) -> Catalog:
    """读卡上（disk）和 texts（在线菜单，键是小写的卡上路径）里的菜单。"""
    games = _cheat_games(disk)
    texts = {**(texts or {}), _key(BUILTIN_INI): BUILTIN, _key(CHEATS_INI): _cheats_menu(games)}
    builder = _Builder(disk, texts)
    settings_rel = f"{PACKAGES}/{SETTINGS_INI}"
    has_settings = builder.read(settings_rel) is not None
    if has_settings:
        builder.page(settings_rel, SETTINGS_GROUP, (SETTINGS_GROUP, "常用"),
                     heads=lambda h: (SETTINGS_GROUP, SETTINGS_HEADS.get(h, h)))
        for item in builder.page(BUILTIN_INI, "菜单里没有的", (SETTINGS_GROUP, "系统"), builtin=True):
            item.head = BUILTIN_HEADS.get(item.name, item.head)
        entries = EntriesItem.make(builder)
        if entries:
            builder.items.append(entries)
        counts = dict(games)
        for item in builder.page(CHEATS_INI, CHEATS_PAGE, (SETTINGS_GROUP, "常用"), builtin=True):
            item.title, item.sub = item.name, CHEATS_PAGE
            item.desc = f"{counts.get(item.name, 0)} 个金手指文件"
    builder.page(f"{PACKAGES}/{MORE_INI}", "在线下载", (MORE_GROUP, ""), heads=lambda h: MORE_PLACES.get(h, (h, "")))
    for item in builder.items:
        if item.builtin:
            item.desc = DESCRIPTIONS.get(item.name, item.desc)
    skipped = list(dict.fromkeys(s for s in builder.skipped if s))
    return Catalog(builder.items, skipped, has_settings, list(dict.fromkeys(builder.missing)))


# ---------- 在线菜单 ----------

@dataclass
class Menu:
    url: str
    texts: dict[str, str]          # 小写的卡上路径（switch/.packages/...）→ 内容


def menu_url_from(more_ini: str) -> str | None:
    """More/package.ini 里「下载一个文件，再把它解压到 /switch/.packages/」的那个地址。"""
    for section in ultra.parse_menu(more_ini):
        head, blocks = ultra.split_try(section.lines)
        for block in [head] + blocks:
            downloads = {}
            for cmd in map(ultra.split_command, block):
                name = cmd[0].lower()
                if name == "download" and len(cmd) == 3:
                    downloads[cmd[2].strip("/").lower()] = cmd[1]
                elif name == "unzip" and len(cmd) == 3 and cmd[2].strip("/").lower() == PACKAGES:
                    url = downloads.get(cmd[1].strip("/").lower())
                    if url and url.lower().startswith(("http://", "https://")):
                        return url
    return None


def texts_of_zip(archive: zipfile.ZipFile, prefix: str) -> dict[str, str]:
    """zip 里的菜单文件（小文件），键是小写的卡上路径（prefix + zip 里的路径）。"""
    texts = {}
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir() or not name.lower().endswith(TEXT_EXTS) or info.file_size > 512 * 1024:
            continue
        texts[_key(prefix + name)] = archive.read(info).decode("utf-8-sig", "replace")
    return texts


def load(url: str) -> Menu:
    """下载在线菜单 zip（解压到 switch/.packages 的那个）。"""
    with net.open_url(url, {"Accept-Encoding": "identity"}, timeout=20) as resp:
        data = resp.read(MENU_MAX + 1)
    if len(data) > MENU_MAX:
        raise ValueError("下载菜单太大了，不像是菜单")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        texts = texts_of_zip(archive, PACKAGES + "/")
    if _key(f"{PACKAGES}/{DOWNLOAD_INI}") not in texts:
        raise ValueError("下载菜单里没有「额外功能下载」这一页")
    # 商店的软件清单：删除软件时要用它找软件在商店记录里的文件夹名（主机上是「点这刷新一下」时下载的）
    found = REPO_URL.search(texts.get(_key(f"{PACKAGES}/{MORE_INI}"), ""))
    if found:
        try:
            with net.open_url(found.group(1), {"Accept-Encoding": "identity"}, timeout=20) as resp:
                texts[_key(REPO_JSON)] = resp.read(MENU_MAX).decode("utf-8-sig", "replace")
        except Exception:
            pass                           # 读不到只是删不掉商店记录，软件本身照样删
    return Menu(url, texts)


def _size(item: Item) -> int | None:
    try:
        return sum(net.probe(u, PROBE_TIMEOUT)["size"] or 0 for u in item.urls) or None
    except Exception:
        return None


def probe_sizes(items: list[Item]) -> None:
    """下载内容每项多大（第一段要下载的文件加起来），问不到就不写。"""
    todo = [i for i in items if i.kind == "action" and i.size is None and i.urls]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for item, size in zip(todo, pool.map(_size, todo)):
            item.size = size


# ---------- 卡上有没有装过某个下载内容 ----------

_NAMES: dict[str, list[str] | None] = {}


def zip_names(url: str) -> list[str] | None:
    """在线的 zip 里有哪些文件：只读文件末尾的目录（一般几十 KB），不用整个下载。读不了（不是 zip、服务器不让分段读）是 None。"""
    if url not in _NAMES:
        try:
            _NAMES[url] = _central_names(url)
        except Exception:
            _NAMES[url] = None
    return _NAMES[url]


def _central_names(url: str) -> list[str] | None:
    size = net.probe(url, PROBE_TIMEOUT)["size"]
    if not size or size < 22:
        return None
    start = max(0, size - 65558)
    tail = net.read_range(url, start, size - 1)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0:
        return None
    count, cd_size, cd_off = struct.unpack("<HII", tail[end + 10:end + 20])
    if cd_off == 0xFFFFFFFF or cd_off + cd_size > size:
        return None                       # ZIP64，用不着
    cd = tail[cd_off - start:cd_off - start + cd_size] if cd_off >= start else net.read_range(url, cd_off, cd_off + cd_size - 1)
    names, pos = [], 0
    while pos + 46 <= len(cd) and cd[pos:pos + 4] == b"PK\x01\x02":
        flags = struct.unpack("<H", cd[pos + 8:pos + 10])[0]
        n, extra, comment = struct.unpack("<HHH", cd[pos + 28:pos + 34])
        raw = cd[pos + 46:pos + 46 + n]
        names.append(raw.decode("utf-8" if flags & 0x800 else "cp437", errors="replace"))
        pos += 46 + n + extra + comment
    return names if len(names) == count or count == 0xFFFF else None


def installs_of(item: Item, texts: dict, env: dict, work: str) -> list[str] | None:
    """下载内容会往卡上写哪些文件：拿只有文件名的空 zip 代替真的下载，在一张空的虚拟卡上照做一遍。算不出来是 None。"""
    os.makedirs(work, exist_ok=True)

    def fetch(url: str) -> str:
        name = os.path.basename(url.split("?", 1)[0]) or "file"
        path = os.path.join(work, hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + "-" + name)
        if not name.lower().endswith(".zip"):
            open(path, "wb").close()
            return path
        names = zip_names(url)
        if names is None:
            raise Failure("")
        if not os.path.exists(path):
            temp = f"{path}.{os.getpid()}.{id(names)}.tmp"
            with zipfile.ZipFile(temp, "w") as z:
                for n in names:
                    z.writestr(n, b"")
            os.replace(temp, path)
        return path

    disk = Disk(ultra.Base(None), work, fetch)
    try:
        item.apply(Runner(disk, env, {**texts, _key(BUILTIN_INI): BUILTIN}), None)
    except (Failure, Unsupported, OSError):
        return None
    return [w.rel for w in disk.result().writes] or None


def installed(paths: list[str] | None, disk: Disk) -> bool:
    """卡上已经有这个下载内容了：它的文件一大半都在。"""
    return bool(paths) and sum(disk.exists(p) for p in paths) * 2 >= len(paths)


# ---------- 换包后、或者现在就写进卡 ----------

@dataclass
class Picks:
    """用户选的：要做的下载内容（id），和改过的设置（id → 值）。"""
    actions: list[str] = field(default_factory=list)
    tweaks: dict = field(default_factory=dict)
    keep: bool = False             # 换包：卡上现在的设置（在主机上设的也算）装好整合包后改回来
    paths: dict = field(default_factory=dict)    # 下载内容会写哪些文件（id → 路径）：卡上装过、换包会清掉的，也装回去
    restore: list = field(default_factory=list)  # 算计划时看出来要装回去的（真做时按装好整合包后的样子再算一遍）

    def __bool__(self) -> bool:
        return bool(self.actions or self.tweaks or self.keep or self.restore)


def lost_downloads(catalog: Catalog, paths: dict, card: Disk, disk: Disk, picked: list[str]) -> list[str]:
    """换包：卡上已经装了（不管是在哪装的）、没勾选，但清理会把它的文件清掉的下载内容，装回去。"""
    return [i.id for i in catalog.items
            if i.content and i.id not in picked and installed(paths.get(i.id), card)
            and any(card.exists(p) and not disk.exists(p) for p in paths[i.id])]


def store_versions(texts: dict[str, str]) -> dict[str, str]:
    """软件商店里每个软件现在的版本（商店里的名字 → 版本），在线菜单里带的 repo.json。"""
    try:
        data = json.loads(texts.get(_key(REPO_JSON)) or "")
        return {str(p["name"]): str(p.get("version") or "") for p in data.get("packages", []) if isinstance(p, dict) and p.get("name")}
    except (ValueError, AttributeError):
        return {}


def has_settings(sd_root: str) -> bool:
    return os.path.isfile(os.path.join(sd_root, *PACKAGES.split("/"), *SETTINGS_INI.split("/")))


def carried(before: Catalog, card: Disk, after: Catalog, disk: Disk, saved: dict) -> dict:
    """换包时要带过去的设置：卡上现在是什么（不管是在工具箱里还是在主机上设的），整合包装上以后变了的，改回卡上原来的。
    before/card 是换包前的卡，after/disk 是装好整合包以后的。用户在工具箱里改过的（saved）另外改回，这里不管。"""
    now = {i.id: i for i in after.items if i.kind != "action" and not i.remove}
    found = {}
    for item in before.items:
        target = now.get(item.id)
        if not target or item.kind == "action" or item.remove or item.id in saved:
            continue
        value = item.value(card)
        if value is None or value == CUSTOM or not target.accepts(value, disk):
            continue
        if target.value(disk) != value:
            found[item.id] = value
    # 风扇曲线：预设带过去了，自定义的滑块就不带（滑块会把预设记成「自定义」）
    chosen = [now[i] for i in found if now[i].kind == "choice"]
    return {i: v for i, v in found.items() if not any(now[i] is not c and now[i].conflicts(c) for c in chosen)}


def apply(catalog: Catalog, picks: Picks, disk: Disk, env: dict, texts: dict[str, str] | None = None,
          on_item=None) -> list[str]:
    """在 disk 上按顺序做：先下载内容，再改设置（和卡上现在一样的不改）。返回真的做了的项的名字。
    on_item(index, total, item)：开始做某一项时调用，给进度用。"""
    texts = {**(texts or {}), _key(BUILTIN_INI): BUILTIN}
    todo: list[tuple[Item, object]] = [(i, None) for i in catalog.items if i.kind == "action" and i.id in picks.actions]
    for item in catalog.items:
        if item.kind != "action" and item.id in picks.tweaks:
            todo.append((item, picks.tweaks[item.id]))
    done = []
    for index, (item, value) in enumerate(todo):
        if on_item:
            on_item(index, len(todo), item)
        if item.kind != "action":
            current = item.value(disk)
            if current is not None and current == value:
                continue
        runner = Runner(disk, env, texts)
        try:
            item.apply(runner, value)
        except Failure as exc:
            raise Failure(f"「{item.label}」没有做成" + (f"：{exc}" if str(exc) else "")) from None
        except Unsupported as exc:
            raise Failure(f"「{item.label}」在电脑上做不了（{exc}）") from None
        done.append(item.label)
    if done:
        order_entries(disk)
    return done


# 启动菜单的顺序（用户定的）：每个系统后面跟着它的中文路径入口、安全模式，最后正版系统；别的（自建入口、payload）照原样跟在后面
ENTRY_ORDER = ("虚拟系统", "虚拟系统-中文路径", "虚拟安全模式", "真实系统", "真实系统-中文路径", "真实安全模式", "正版系统")


def order_entries(disk: Disk, rel: str = "bootloader/hekate_ipl.ini") -> None:
    """菜单脚本加启动项都加在最后，开了安全模式什么的顺序就乱了：按 ENTRY_ORDER 排好。
    开机自动进入（config 的 autoboot）记的是第几项，跟着改成同一个启动项的新序号。"""
    text = disk.read_text(rel)
    if not text:
        return
    newline = "\r\n" if "\r\n" in text else "\n"
    head, blocks = [], []                  # blocks：(节名, 这一节的行)
    for line in text.replace("\r\n", "\n").split("\n"):
        found = re.fullmatch(r"\s*\[([^\]]*)\]\s*", line)
        if found:
            blocks.append((found[1], [line]))
        elif blocks:
            blocks[-1][1].append(line)
        else:
            head.append(line)
    config = [b for b in blocks if b[0] == "config"]
    entries = [b for b in blocks if b[0] != "config"]
    rank = {name: i for i, name in enumerate(ENTRY_ORDER)}
    ordered = sorted(entries, key=lambda b: (rank.get(b[0], len(ENTRY_ORDER)), entries.index(b)))
    if ordered == entries:
        return
    names, new_names = [b[0] for b in entries], [b[0] for b in ordered]
    if config and (ultra.ini_get(text, "config", "autoboot_list") or "0").strip() == "0":
        index = (ultra.ini_get(text, "config", "autoboot") or "0").strip()
        if index.isdigit() and 0 < int(index) <= len(names):
            moved = str(new_names.index(names[int(index) - 1]) + 1)
            config[0][1][:] = [re.sub(r"^(\s*autoboot\s*=\s*)\d+", lambda m: m[1] + moved, l) for l in config[0][1]]

    def body(block: tuple[str, list[str]]) -> list[str]:
        lines = list(block[1])
        while len(lines) > 1 and not lines[-1].strip():
            lines.pop()
        return lines + [""]

    out = list(head)
    for block in config + ordered:
        out += body(block)
    disk.write_bytes(rel, newline.join(out).encode("utf-8"))
