"""主题布局：从 Themezer 的布局包（ThemezerNX/Layouts 仓库的 ZIP）里读出所有布局和可选项，按用户选的可选项合成 layout.json。

布局包的结构（仓库的 wiki「Submitting」一页）：
    targets/<界面>/<布局名>/details.json      说明、uuid
    targets/<界面>/<布局名>/layout.json       布局本身（作者、要求的系统版本、对各个 bflyt 的改动）
    targets/<界面>/<布局名>/common.json       可选，对 common.szs 的改动
    targets/<界面>/<布局名>/overlay-dark.png  预览：盖在背景上的透明图，深色和浅色系统主题各一张
    targets/<界面>/<布局名>/options/<优先级>_<类型>_<名字>/*.json   可选项
    targets/<界面>/_GLOBAL/options/...        这个界面所有布局都能用的可选项

可选项是一小段"布局补丁"，按优先级从小到大套在布局上（wiki「Submitting an Option」）：
    数组里的条目按 FileName、PaneName、PropName 等名字对上，对上的合并、对不上的追加，"__self": null 表示删掉这一条；
    整数、小数、文字、颜色类的可选项在 ??{integer}?? 这样的记号处填入用户输入的值。
合并的写法照 Themezer 自己用的 JSON-Merger（MIT）的 patch。
"""

from __future__ import annotations

import ast
import copy
import json
import math
import operator
import re
import zipfile
from dataclasses import dataclass, field

from core import nxtheme

# 数组里的条目靠这些字段认出是同一条（wiki 列的顺序）
MATCH_KEYS = ("FileName", "PaneName", "PropName", "GroupName", "MaterialName", "Name", "name", "unknown")
ANIM_KEYS = ("FileName",)
KINDS = ("TOGGLE", "SELECT", "INTEGER", "DECIMAL", "STRING", "COLOR")
GLOBAL = "_GLOBAL"
STOCK_FIRMWARE = 2000          # 没有 layout.json 的"布局"就是系统原样（overlays.ts 的写法）
_DROP = object()

# 可选项的名字和选项是英文，常见的翻成中文；没有收录的照原样显示
ZH = {
    "Disable HUD": "隐藏屏幕上的信息", "Hide News Panel": "隐藏新闻面板", "Hide Continue Prompt": "隐藏「继续」提示",
    "Hide Home Circle": "隐藏 HOME 圆圈", "Disable Button Background": "去掉按钮背景", "Cursor Roundedness": "光标圆角",
    "Cursor Border Size": "光标边框粗细", "Hide Header": "隐藏顶栏", "Hide Header Line": "隐藏顶栏分隔线",
    "Sort Controls": "排序按钮", "Hide Sort Button and Label": "隐藏排序按钮和文字", "Hide Sort Button": "隐藏排序按钮",
    "Hide Sort Label": "隐藏排序文字", "Hide Game Titles": "隐藏游戏名", "Hide Inner Cursor Ring": "隐藏光标内圈",
    "Game Icons Roundedness": "游戏图标圆角", "Hide List Dividers": "隐藏列表分隔线", "Hide Profile Dividers": "隐藏资料分隔线",
    "Rounded Avatar": "圆形头像", "Hide Select a User Heading": "隐藏「选择用户」标题", "Hide Lines": "隐藏线条",
    "Player Panel": "玩家面板", "Centred Row": "居中一排", "No Background": "无背景",
    "Hide Applet Button Backgrounds": "隐藏底部按钮的背景", "Hide User Icons": "隐藏用户头像",
    "Hide Parental Controls Indicator": "隐藏家长控制图标", "Hide Applet Labels": "隐藏底部按钮的文字",
    "Hide User Labels": "隐藏用户名", "Static Game Titles": "游戏名一直显示", "Hide Cursor Box": "隐藏光标框",
    "Rounded": "圆角", "Round Game Icons": "圆形游戏图标", "Rounded Game Icons": "圆角游戏图标",
    "Square Game Icons": "方形游戏图标", "Show User Icons": "显示用户头像", "Hide eShop button": "隐藏 eShop 按钮",
    "Enable eShop button": "显示 eShop 按钮", "Hide game row background": "隐藏游戏那一排的背景",
    "Hide menu row background": "隐藏菜单那一排的背景", "Arrow Instead of Plus": "用箭头代替加号",
    "Show all applets": "显示全部底部按钮", "Remove Backgrounds": "去掉背景", "Alternative Colours": "另一套配色",
    "Arrangement": "排列", "Original": "原版", "Position": "位置", "Centered": "居中", "Top": "顶部",
    "Element Color": "元素颜色", "Base": "底色", "No Base": "无底色", "Solid Black": "纯黑", "Transparent Black": "半透明黑",
    "Game Icons Size": "游戏图标大小", "Variant": "样式", "No Header": "无顶栏", "Thin Cursor": "细光标",
    "No Redownload Games": "不显示待下载的游戏", "Gray Album Button": "灰色相册按钮", "Hide the red sidebar": "隐藏红色侧栏",
    "Enable Parental Tab": "显示家长控制标签", "Large": "大", "Medium": "中", "Small": "小", "Light": "轻微",
    "Round": "圆", "Square": "方", "Subtle": "很小", "Blue": "蓝", "Green": "绿", "Pink": "粉", "Purple": "紫",
    "Red": "红", "White": "白", "Yellow": "黄",
}


class LayoutError(ValueError):
    """布局用不了，内容是给用户看的话。"""


def zh(text: str) -> str:
    return ZH.get(text, text)


@dataclass
class Value:
    uuid: str
    label: str                  # 单选的选项名（文件名）；其他类型只有一个值，不显示
    data: str                   # 这一段布局补丁的 JSON 原文


@dataclass
class Option:
    key: str                    # "<布局 uuid 或 界面>/<文件夹名>"，页面用它说选了哪一项
    name: str
    kind: str
    priority: float
    values: list[Value]
    low: float | None = None    # 整数、小数的范围，文字的长度范围
    high: float | None = None

    def public(self) -> dict:
        out = {"key": self.key, "name": zh(self.name), "kind": self.kind, "low": self.low, "high": self.high}
        if self.kind == "SELECT":
            out["choices"] = [{"uuid": v.uuid, "label": zh(v.label)} for v in self.values]
        return out


@dataclass
class Layout:
    uuid: str
    target: str                 # 主题的界面短名：home、lock ...
    folder: str                 # 布局包里的界面文件夹名：ResidentMenu、Entrance ...（也是 szs 的名字）
    name: str
    author: str
    description: str
    firmware: int | None        # layout.json 的 TargetFirmware，2000 就是 20.0
    layout: str | None          # layout.json 原文；没有的就是系统原样，只改 common
    common: str | None
    overlays: dict[str, str]    # dark / light → 布局包里的路径
    options: list[Option] = field(default_factory=list)

    def public(self) -> dict:
        return {"uuid": self.uuid, "target": self.target, "name": self.name, "author": self.author,
                "desc": self.description, "firmware": firmware_label(self.firmware),
                "common": self.common is not None, "options": [o.public() for o in self.options]}


@dataclass
class Catalog:
    layouts: dict[str, Layout]
    shared: dict[str, list[Option]]      # 界面短名 → 这个界面所有布局都能用的可选项
    commit: str                          # 布局包是仓库哪次提交打的（GitHub 写在 ZIP 的注释里）

    def for_target(self, target: str) -> list[Layout]:
        return sorted((l for l in self.layouts.values() if l.target == target), key=lambda l: l.name.lower())

    def options(self, layout: Layout) -> list[Option]:
        return sorted(self.shared.get(layout.target, []) + layout.options, key=lambda o: o.priority)


def firmware_label(value: int | None) -> str:
    if not value:
        return ""
    major, minor = divmod(int(value), 100)
    return f"{major}.{minor}"


# ======== 读布局包 ========

def _json(zf: zipfile.ZipFile, name: str) -> dict:
    try:
        data = json.loads(zf.read(name).decode("utf-8-sig"))
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _text(zf: zipfile.ZipFile, name: str) -> str | None:
    try:
        return zf.read(name).decode("utf-8-sig")
    except (KeyError, UnicodeDecodeError):
        return None


_OPTION_DIR = re.compile(r"^(-?\d+(?:\.\d+)?)_([A-Z]+)(?:\(([^)]*)\))?_(.+)$")


def _option(zf: zipfile.ZipFile, owner: str, folder: str, files: list[str]) -> Option | None:
    m = _OPTION_DIR.match(folder)
    if not m or m.group(2) not in KINDS:
        return None
    priority, kind, args, name = float(m.group(1)), m.group(2), m.group(3), m.group(4)
    values = []
    for path in sorted(files, key=lambda p: p.rsplit("/", 1)[-1].lower()):
        text = _text(zf, path)
        if text is None:
            continue
        try:
            uuid = str(json.loads(text).get("uuid") or "")
        except (json.JSONDecodeError, AttributeError):
            continue
        label = path.rsplit("/", 1)[-1][:-len(".json")]
        values.append(Value(uuid or f"{owner}/{folder}/{label}", label, text))
    if not values or (kind == "SELECT" and len(values) < 2):
        return None
    option = Option(f"{owner}/{folder}", name.strip(), kind, priority, values if kind == "SELECT" else values[:1])
    if args and kind in ("INTEGER", "DECIMAL", "STRING"):
        try:
            low, high = (float(a.strip()) for a in args.split(","))
            option.low, option.high = low, high
        except ValueError:
            pass
    return option


def read(path: str) -> Catalog:
    """读整个布局包。文件夹名、说明有问题的布局跳过，不影响别的。"""
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise LayoutError(f"布局包已损坏，请重新下载（{exc}）") from None
    with zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        # GitHub 打包时外面套一层"仓库名-分支名/"，targets/ 在第一层或第二层
        prefix = next((p for n in names for p in ("", n.split("/", 1)[0] + "/") if n.startswith(p + "targets/")), None)
        if prefix is None:
            raise LayoutError("这不是布局包：里面没有 targets 文件夹")
        tree: dict[tuple[str, str], list[str]] = {}
        for n in names:
            if not n.startswith(prefix + "targets/"):
                continue
            parts = n[len(prefix + "targets/"):].split("/")
            if len(parts) >= 3:
                tree.setdefault((parts[0], parts[1]), []).append("/".join(parts[2:]))
        layouts, shared = {}, {}
        for (folder, name), files in sorted(tree.items()):
            target = nxtheme.target_key(folder)
            if target is None:
                continue
            base = f"{prefix}targets/{folder}/{name}/"
            option_dirs: dict[str, list[str]] = {}
            for f in files:
                bits = f.split("/")
                if len(bits) == 3 and bits[0] == "options" and bits[2].lower().endswith(".json"):
                    option_dirs.setdefault(bits[1], []).append(base + f)
            if name == GLOBAL:
                shared[target] = [o for d, fs in option_dirs.items() if (o := _option(zf, folder, d, fs))]
                continue
            details = _json(zf, base + "details.json")
            uuid = str(details.get("uuid") or "")
            if not uuid or uuid in layouts:
                continue
            layout_text = _text(zf, base + "layout.json") if "layout.json" in files else None
            info = {}
            if layout_text is not None:
                try:
                    info = json.loads(layout_text)
                except json.JSONDecodeError:
                    continue
            common_text = _text(zf, base + "common.json") if "common.json" in files else None
            firmware = info.get("TargetFirmware")
            overlays = {k: base + f"overlay-{k}.png" for k in ("dark", "light") if f"overlay-{k}.png" in files}
            author = str(info.get("AuthorName") or "")
            if not author and common_text:
                try:
                    author = str(json.loads(common_text).get("AuthorName") or "")
                except (json.JSONDecodeError, AttributeError):
                    author = ""
            layout = Layout(uuid, target, folder, name, author, str(details.get("description") or ""),
                            int(firmware) if isinstance(firmware, (int, float)) else None, layout_text, common_text, overlays)
            layout.options = [o for d, fs in sorted(option_dirs.items()) if (o := _option(zf, uuid, d, fs))]
            layouts[uuid] = layout
        commit = zf.comment.decode("ascii", "replace").strip() if zf.comment else ""
    return Catalog(layouts, shared, commit)


def overlay(path: str, layout: Layout, scheme: str) -> bytes | None:
    name = layout.overlays.get(scheme) or layout.overlays.get("dark")
    if not name:
        return None
    with zipfile.ZipFile(path) as zf:
        try:
            return zf.read(name)
        except KeyError:
            return None


# ======== 合并（照 JSON-Merger 的 patch） ========

def _is_drop(value) -> bool:
    return isinstance(value, dict) and "__self" in value and value["__self"] is None


def _match_key(obj, keys) -> str | None:
    if isinstance(obj, dict):
        return next((k for k in keys if k in obj), None)
    return None


def patch(base: list, patches: list, keys=MATCH_KEYS) -> list:
    """把 patches 里的条目合进 base：名字对上的合并，对不上的追加，"__self": null 的删掉。"""
    if not isinstance(patches, list):
        return base
    if not any(isinstance(v, dict) for v in base):
        return copy.deepcopy(patches)                    # 一串值（或者原来是空的）：整个换掉
    # 名字 → 这个名字的条目。有的布局同一个名字写了两条，两条都留着，排到第一条的位置（和 Themezer 一样）
    items: dict = {}
    for i, v in enumerate(base):
        k = _match_key(v, keys)
        items.setdefault(("k", json.dumps(v[k])) if k else ("i", i), []).append(v)
    for i, p in enumerate(patches):
        k = _match_key(p, keys)
        uid = ("k", json.dumps(p[k])) if k else ("new", i)
        if _is_drop(p):
            items.pop(uid, None)
            continue
        group = items.get(uid)
        if not group or not isinstance(group[PATCH_INTO], dict) or not isinstance(p, dict):
            items[uid] = [copy.deepcopy(p)]
            continue
        _merge_item(group[PATCH_INTO], p, keys)
    return [v for group in items.values() for v in group]


PATCH_INTO = -1         # 同名的有好几条时，补丁合进最后一条（和 Themezer 一样）


def _merge_item(obj: dict, p: dict, keys) -> None:
    for name, edits in p.items():
        merged = _merge(obj.get(name), edits, keys)
        if _is_drop(merged):
            obj.pop(name, None)
        else:
            obj[name] = merged


def _merge(base, edits, keys):
    if not isinstance(base, (dict, list)) or not isinstance(edits, (dict, list)):
        return copy.deepcopy(edits)
    if isinstance(base, list) or isinstance(edits, list):
        if not (isinstance(base, list) and isinstance(edits, list)):
            return copy.deepcopy(edits)
        return patch(base, edits, keys)
    for name, value in edits.items():
        if _is_drop(value):
            base.pop(name, None)
        else:
            base[name] = _merge(base.get(name), value, keys)
    return base


# ======== 填入用户输入的值 ========

_TOKEN = re.compile(r"\?\?(.+?)\?\?", re.S)
_FUNCS = {"min": min, "max": max, "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil,
          "sqrt": math.sqrt, "trunc": math.trunc}


def _pow(a, b):
    if abs(b) > 64:                 # 布局里只会用到平方之类，太大的乘方会把程序卡住
        raise OverflowError
    result = float(a) ** b
    if isinstance(result, complex):             # 负数开方
        raise ValueError
    return result


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod, ast.Pow: _pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _calc(expr: str) -> float:
    """算 ??{integer} * 2?? 这样的式子：只认数字、四则运算、乘方和几个函数。"""
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return _FUNCS[node.func.id](*(ev(a) for a in node.args))
        raise LayoutError("布局里的算式看不懂")
    try:
        return ev(ast.parse(expr.replace("^", "**"), mode="eval"))
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError, OverflowError, RecursionError):
        raise LayoutError("布局里的算式看不懂") from None


def _number(value: float):
    return int(value) if float(value).is_integer() else float(value)


def _num_text(value) -> str:
    value = _number(value)
    return str(value) if isinstance(value, int) else repr(value)


def _color(spec: str, rgba: tuple[int, int, int, int]):
    channels = dict(zip("RGBA", rgba))
    if spec in channels:
        return round(channels[spec] / 255, 4)
    pairs = [spec[i:i + 2] for i in range(0, len(spec), 2)]
    if not pairs or len(spec) % 2 or any(len(p) != 2 or p[0] != p[1] or p[0] not in channels for p in pairs):
        raise LayoutError("布局里的颜色格式看不懂")
    return "".join(f"{channels[p[0]]:02X}" for p in pairs)


def _token(inner: str, kind: str, value):
    """一个 ?? ?? 记号的值：数字、文字或颜色。"""
    inner = inner.strip()
    if kind in ("INTEGER", "DECIMAL"):
        word = "{integer}" if kind == "INTEGER" else "{decimal}"
        return _number(_calc(inner.replace(word, f"({value!r})")))
    if kind == "STRING":
        return inner.replace("{string}", value)
    if kind == "COLOR":
        m = re.fullmatch(r"\{color:([RGBA]+)\}", inner)
        if not m:
            raise LayoutError("布局里的颜色格式看不懂")
        return _color(m.group(1), value)
    return inner


def fill(node, kind: str, value, in_values: bool = False):
    """把记号换成用户输入的值。整个字符串就是一个记号时变成数字（PropValues 里的除外，安装器把那里当文字读）。"""
    if isinstance(node, dict):
        return {k: fill(v, kind, value, k == "PropValues") for k, v in node.items()}
    if isinstance(node, list):
        return [fill(v, kind, value, in_values) for v in node]
    if not isinstance(node, str) or "??" not in node:
        return node
    whole = _TOKEN.fullmatch(node)
    if whole:
        result = _token(whole.group(1), kind, value)
        if not in_values and isinstance(result, (int, float)):
            return result
        return _num_text(result) if isinstance(result, (int, float)) else str(result)
    return _TOKEN.sub(lambda m: (lambda r: _num_text(r) if isinstance(r, (int, float)) else str(r))(_token(m.group(1), kind, value)), node)


def _parse_input(option: Option, raw):
    """检查用户输入的值，返回能填进去的值。"""
    name = zh(option.name)
    if option.kind in ("INTEGER", "DECIMAL"):
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise LayoutError(f"「{name}」要填一个数字") from None
        if option.kind == "INTEGER":
            if not number.is_integer():
                raise LayoutError(f"「{name}」要填整数")
            number = int(number)
        if option.low is not None and not option.low <= number <= option.high:
            raise LayoutError(f"「{name}」要在 {_num_text(option.low)} 到 {_num_text(option.high)} 之间")
        return number
    if option.kind == "STRING":
        text = str(raw or "")
        if option.low is not None and not option.low <= len(text) <= option.high:
            raise LayoutError(f"「{name}」要 {_num_text(option.low)} 到 {_num_text(option.high)} 个字")
        return text
    if option.kind == "COLOR":
        m = re.fullmatch(r"#?([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?", str(raw or "").strip())
        if not m:
            raise LayoutError(f"「{name}」要选一个颜色")
        hexes = m.group(1) + (m.group(2) or "FF")
        return tuple(int(hexes[i:i + 2], 16) for i in range(0, 8, 2))
    return raw


# ======== 合成 ========

@dataclass
class Built:
    layout: bytes | None        # 放进主题的 layout.json
    common: bytes | None        # 放进主题的 common.json
    info: str                   # 主题 info.json 的 LayoutInfo：布局名和作者


def _pick(catalog: Catalog, layout: Layout, choices: dict) -> list[tuple[Option, Value, object]]:
    """页面交来的选择 {可选项 key: 值} → 按优先级排好的 (可选项, 用哪一段, 填入的值)。
    开关：true；单选：选项的 uuid；其余：用户输入的值。没选的不交或交 null/false。"""
    picked = []
    for option in catalog.options(layout):
        raw = (choices or {}).get(option.key)
        if raw is None or raw is False or raw == "":
            continue
        if option.kind == "TOGGLE":
            picked.append((option, option.values[0], None))
        elif option.kind == "SELECT":
            value = next((v for v in option.values if v.uuid == raw), None)
            if value is None:
                raise LayoutError(f"「{zh(option.name)}」没有这个选项了，请重新选")
            picked.append((option, value, None))
        else:
            picked.append((option, option.values[0], _parse_input(option, raw)))
    return picked


def _id(layout: Layout, picked) -> str:
    parts = []
    for option, value, entered in picked:
        if entered is None:
            parts.append(value.uuid)
        else:
            shown = "#" + "".join(f"{c:02X}" for c in entered) if option.kind == "COLOR" else entered
            parts.append(f"{value.uuid}({shown})")
    return f"NXToolbox:{layout.uuid}" + ("|" + ",".join(parts) if parts else "")


def _dump(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def build(catalog: Catalog, uuid: str, choices: dict | None = None) -> Built:
    layout = catalog.layouts.get(uuid)
    if layout is None:
        raise LayoutError("布局包里没有这个布局了，可能已经下架，请重新选")
    picked = _pick(catalog, layout, choices or {})
    out = None
    if layout.layout is not None or picked:
        # 没有 layout.json 的（Themezer 的 Default）按系统原样起步，Themezer 这时会写上 HideOnlineBtn: false
        base = json.loads(layout.layout) if layout.layout is not None else {"HideOnlineBtn": False,
                                                                             "TargetFirmware": STOCK_FIRMWARE}
        base.setdefault("Files", [])
        for option, value, entered in picked:
            try:
                piece = json.loads(value.data)
            except json.JSONDecodeError:
                raise LayoutError(f"可选项「{zh(option.name)}」已损坏") from None
            if entered is not None:
                piece = fill(piece, option.kind, entered)
            for key in ("HideOnlineBtn", "TargetFirmware"):
                if key in piece:
                    base[key] = piece[key]
            if isinstance(piece.get("Files"), list):
                base["Files"] = patch(base["Files"], piece["Files"], MATCH_KEYS)
            if isinstance(piece.get("Anims"), list):
                base["Anims"] = patch(base.get("Anims") or [], piece["Anims"], ANIM_KEYS)
        # 和 Themezer 一样：布局本来没写的 HideOnlineBtn、Anims 就不写，安装器自己按默认处理
        head = {"PatchName": layout.name, "AuthorName": layout.author, "TargetName": f"{layout.folder}.szs",
                "ID": _id(layout, picked)}
        for key in ("HideOnlineBtn", "TargetFirmware"):
            if key in base:
                head[key] = base.pop(key)
        for key in ("PatchName", "AuthorName", "TargetName", "ID", "Ready8X"):
            base.pop(key, None)
        out = _dump({**head, **base})
    common = None
    if layout.common is not None:
        data = json.loads(layout.common)
        data.update({"PatchName": layout.name, "AuthorName": layout.author, "TargetName": "common.szs",
                     "ID": f"NXToolbox:{layout.uuid}-common"})
        common = _dump(data)
    info = f"{layout.name} by {layout.author}" if layout.author else layout.name
    return Built(out, common, info)


def imported(text: str, target: str) -> Built:
    """用户自己导入的 layout.json（比如从 Themezer 网站下载的）。检查一下是不是给这个界面用的。"""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        raise LayoutError("这个文件不是布局（读不出 JSON）") from None
    if not isinstance(data, dict) or not isinstance(data.get("Files"), list):
        raise LayoutError("这个文件不是布局（没有 Files）")
    for_target = nxtheme.target_key(str(data.get("TargetName") or ""))
    if str(data.get("TargetName") or "").lower() == "common.szs":
        raise LayoutError("这是 common.json，要导入的是 layout.json")
    if for_target and for_target != target:
        raise LayoutError(f"这个布局是给「{nxtheme.target_label(for_target)}」用的，不能用在「{nxtheme.target_label(target)}」")
    name, author = str(data.get("PatchName") or "导入的布局"), str(data.get("AuthorName") or "")
    return Built(_dump(data), None, f"{name} by {author}" if author else name)
