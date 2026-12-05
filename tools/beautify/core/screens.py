"""卡上有哪些界面可以换、现在是什么样，以及替换。

每个界面有一个 id：
    ams_splash               大气层开机画面（package3 里）
    hekate_bootlogo          hekate 开机图
    hekate_background        Nyx 背景
    icon:<ini>#<启动项名>     某个启动项的图标
    theme:<卡上的相对路径>     themes 文件夹里的一个主题
    theme:new                新建主题（一张图、一个布局，或两样都有）
    theme_default            恢复系统默认主题（删掉 NXThemes Installer 装到系统上的东西）

页面交来的图已经裁好：横屏的给 1280×720 的 RGBA，图标给 192×192 的 RGBA，主题给 1280×720 的 JPEG。
主题还可以带 layout：{"uuid", "choices"} 用布局商店里的，{"import": layout.json 的内容} 用自己的文件，
{"none": true} 去掉布局；不带就是布局不动。
"""

from __future__ import annotations

import base64
import hashlib
import os
import re

from nxsdk import api
from core import hekate, history, images, layouts, nxtheme, splash, store
from core.images import ImageError
from core.layouts import LayoutError
from core.nxtheme import ThemeError

SPLASH = "ams_splash"
BOOTLOGO = "hekate_bootlogo"
NYX_BG = "hekate_background"
ICON = "icon:"
THEME = "theme:"
NEW_THEME = "theme:new"
THEME_DEFAULT = "theme_default"
THEMES_DIR = "themes"
MAX_THEMES = 200
THEME_DEPTH = 2
SPLASH_STORE = api.DATA_DIR / "beautify" / "splash"     # 每张卡最后一次写进 package3 的开机画面，换包后用来重新写入
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

# NXThemes Installer 装主题时写到系统里的东西，它自己的"卸载主题"删的也是这些（atmosphere/contents/ 下面）
CONTENTS = "atmosphere/contents"
THEME_ROMFS = ("0100000000001000/romfs", "0100000000001013/romfs")     # 主菜单等 qlaunch 界面、用户页面
THEME_TITLES = ("0100000000001007", "0100000000000811", "0100000000000039")   # 玩家选择、字体、设置里的图标
QLAUNCH = "0100000000001000"
BAK_MARK = "old_version_hash.bin"           # 安装器在 qlaunch 的 bak_* 里放的标记，有它才是安装器的备份


class ScreenError(ValueError):
    """不能替换，内容是给用户看的话。"""


# ======== 每张卡记住写过的大气层开机画面 ========

def _store(card_key: str):
    name = hashlib.sha1(card_key.encode("utf-8")).hexdigest()[:16]
    return SPLASH_STORE / f"{name}.bin"


def remembered_splash(card_key: str) -> bytes | None:
    try:
        data = _store(card_key).read_bytes()
    except OSError:
        return None
    return data if len(data) == splash.SIZE else None


def remember_splash(card_key: str, region: bytes | None) -> None:
    path = _store(card_key)
    if region is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(region)


# ======== 读卡上现在的样子 ========

def _exists(sd: str, rel: str) -> bool:
    try:
        return os.path.isfile(history.inside(sd, rel))
    except ValueError:
        return False


def _item(id_: str, title: str, desc: str, shape: str, **extra) -> dict:
    return {"id": id_, "title": title, "desc": desc, "shape": shape, "ok": True, "reason": "", "tag": None,
            "notes": [], "last": None, **extra}


def _splash_item(sd: str, card_key: str) -> dict:
    item = _item(SPLASH, "大气层开机画面", "用 fusee 引导大气层时显示", "wide", size=[splash.WIDTH, splash.HEIGHT])
    reason = splash.check(history.inside(sd, splash.PATH))
    if reason:
        item.update(ok=False, reason=reason)
        return item
    saved = remembered_splash(card_key)
    if saved is not None:
        current = history.read_region(sd, splash.PATH, splash.OFFSET, splash.SIZE)
        if history.sha(current) == history.sha(saved):
            item["tag"] = {"text": "已替换", "kind": "ok"}
        else:
            item["tag"] = {"text": "已被还原", "kind": "warn"}
            item["reverted"] = True
            item["notes"].append("大气层开机画面和上次写入的不一样了，多半是换包时被新的 package3 覆盖了。")
    return item


def _bootlogo_item(sd: str) -> dict:
    item = _item(BOOTLOGO, "Hekate 开机图", "用 hekate 引导时显示", "wide", size=[hekate.LOGO_W, hekate.LOGO_H])
    if not os.path.isdir(os.path.join(sd, "bootloader")):
        item.update(ok=False, reason="卡上没有 hekate（找不到 bootloader 文件夹）")
        return item
    custom = _exists(sd, hekate.BOOTLOGO)
    item["tag"] = {"text": "自定义", "kind": "ok"} if custom else {"text": "hekate 默认", "kind": ""}
    note = hekate.logo_note(sd)
    if note:
        item["notes"].append(note)
    own = [e.name for e in hekate.own_logos(sd)]
    if own:
        item["notes"].append(f"「{'」「'.join(own[:3])}」{'等' if len(own) > 3 else ''}用自己的开机图（logopath=），不受这里影响。")
    return item


def _background_item(sd: str) -> dict:
    item = _item(NYX_BG, "Hekate 背景", "hekate 图形界面的背景", "wide", size=[hekate.BG_W, hekate.BG_H])
    if not os.path.isdir(os.path.join(sd, "bootloader")):
        item.update(ok=False, reason="卡上没有 hekate（找不到 bootloader 文件夹）")
        return item
    custom = _exists(sd, hekate.BACKGROUND)
    item["tag"] = {"text": "自定义", "kind": "ok"} if custom else {"text": "默认", "kind": ""}
    return item


def _icon_items(sd: str) -> list[dict]:
    entries = hekate.entries(sd)
    items = []
    for entry in entries:
        path, default = hekate.current_icon(sd, entry)
        more = entry.ini != hekate.MAIN_INI
        item = _item(ICON + entry.id, entry.name, "更多配置里的启动项" if more else "启动项图标", "square",
                     size=[hekate.ICON_SIZE, hekate.ICON_SIZE])
        item["tag"] = {"text": "默认图标", "kind": ""} if default else {"text": "自定义", "kind": "ok"}
        plan = hekate.icon_plan(sd, entry, entries)
        if plan["why"]:
            item["notes"].append(plan["why"] + "。")
        items.append(item)
    return items


_theme_cache: dict[tuple, dict] = {}


def _theme_summary(full: str) -> dict:
    """主题的名字、界面、格式、背景缩略图。按文件的修改时间和大小缓存，旧格式要解压，比较慢。"""
    st = os.stat(full)
    key = (os.path.normcase(full), st.st_mtime_ns, st.st_size)
    if key not in _theme_cache:
        with open(full, "rb") as f:
            data = f.read()
        try:
            theme = nxtheme.load(data)
            summary = {"name": theme.name, "target": theme.target, "container": theme.container,
                       "layout": theme.layout_name, "preview": nxtheme.background_preview(theme), "error": ""}
        except ThemeError as exc:
            summary = {"name": "", "target": "", "container": "", "layout": "", "preview": None, "error": str(exc)}
        _theme_cache[key] = summary
    return _theme_cache[key]


def theme_files(sd: str) -> list[str]:
    """themes 文件夹里的 .nxtheme（卡上的相对路径）。安装器也会看子文件夹，这里往下看两层。"""
    root = next((os.path.join(sd, n) for n in _listdir(sd) if n.lower() == THEMES_DIR and os.path.isdir(os.path.join(sd, n))), None)
    if root is None:
        return []
    found = []
    for folder, dirs, names in os.walk(root):
        depth = 0 if folder == root else os.path.relpath(folder, root).count(os.sep) + 1
        if depth >= THEME_DEPTH:
            dirs[:] = []
        dirs.sort(key=str.lower)
        for name in sorted(names, key=str.lower):
            if name.lower().endswith(".nxtheme"):
                found.append(os.path.relpath(os.path.join(folder, name), sd).replace(os.sep, "/"))
                if len(found) >= MAX_THEMES:
                    return found
    return found


def _listdir(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _theme_items(sd: str) -> list[dict]:
    items = []
    for rel in theme_files(sd):
        info = _theme_summary(history.inside(sd, rel))
        title = info["name"] or os.path.splitext(os.path.basename(rel))[0]
        item = _item(THEME + rel, title, rel, "wide", size=[nxtheme.WIDTH, nxtheme.HEIGHT], file=rel,
                     target=nxtheme.target_key(info["target"]), layout=info["layout"], background=info["preview"] is not None)
        if info["error"]:
            item.update(ok=False, reason=info["error"])
        else:
            item["tag"] = {"text": nxtheme.target_label(info["target"]), "kind": "info"}
            if info["container"] != "zip":
                item["notes"].append("这是旧格式的主题，改完仍然存成旧格式。")
            if info["layout"]:
                item["notes"].append(f"布局：{info['layout']}。")
            if info["preview"] is None:
                item["notes"].append("这个主题没有背景图，只改布局时系统用原来的背景。")
        items.append(item)
    items.append(_item(NEW_THEME, "新建主题", "存到卡上的 themes 文件夹", "wide",
                       size=[nxtheme.WIDTH, nxtheme.HEIGHT], new=True, target="home", layout="", background=False,
                       targets=[{"key": k, "label": v} for k, v in nxtheme.TARGETS.items()]))
    items.append(_default_item(sd))
    return items


def installed_theme(sd: str) -> list[str]:
    """NXThemes Installer 装到系统上的文件（卡上的相对路径）。没装过主题就是空的。"""
    found = []
    root = os.path.join(sd, *CONTENTS.split("/"))

    def walk(rel: str) -> None:
        full = os.path.join(root, *rel.split("/"))
        for folder, dirs, names in os.walk(full):
            dirs.sort(key=str.lower)
            for name in sorted(names, key=str.lower):
                if not name.endswith(history.TMP_SUFFIX):
                    found.append(os.path.relpath(os.path.join(folder, name), sd).replace(os.sep, "/"))

    for rel in (*THEME_ROMFS, *THEME_TITLES):
        walk(rel)
    for name in sorted(_listdir(os.path.join(root, QLAUNCH)), key=str.lower):
        bak = os.path.join(root, QLAUNCH, name)
        if name.lower().startswith("bak_") and os.path.isfile(os.path.join(bak, BAK_MARK)):
            walk(f"{QLAUNCH}/{name}")
    return found


def _default_item(sd: str) -> dict:
    files = installed_theme(sd)
    item = _item(THEME_DEFAULT, "恢复系统默认主题", "删掉装到系统上的主题，主机重启后变回原样", "action",
                 files=len(files), ok=bool(files), reason="" if files else "系统现在就是默认主题")
    item["tag"] = {"text": "已装主题", "kind": "info"} if files else {"text": "默认", "kind": ""}
    if files:
        item["notes"].append("卡上 themes 文件夹里的主题文件不受影响，之后还能在主机上重新安装。")
    return item


def overview(sd: str, card_key: str) -> dict:
    sections = [
        {"id": "boot", "title": "开机", "desc": "主机开机时依次出现",
         "items": [_splash_item(sd, card_key), _bootlogo_item(sd),
                   _item("nintendo_logo", "任天堂开机 Logo", "以后支持", "wide", ok=False, soon=True, reason="以后支持")]},
        {"id": "hekate", "title": "Hekate 界面", "desc": "来自 bootloader 文件夹和 hekate_ipl.ini",
         "items": [_background_item(sd), *_icon_items(sd)]},
        {"id": "themes", "title": "主题", "desc": "卡上 themes 文件夹里的主题，在主机上用 NXThemes Installer 安装",
         "items": _theme_items(sd)},
    ]
    for section in sections:
        for item in section["items"]:
            record = history.latest(card_key, item["id"])
            item["last"] = record["id"] if record else None
    return {"sections": sections}


def _entry(sd: str, item_id: str) -> tuple[hekate.Entry, list[hekate.Entry]]:
    entries = hekate.entries(sd)
    entry = next((e for e in entries if ICON + e.id == item_id), None)
    if entry is None:
        raise ScreenError("找不到这个启动项了，可能 ini 被改过，请刷新")
    return entry, entries


def thumb(sd: str, item_id: str) -> dict:
    """卡上现在的样子。没有自定义的给 {"empty": 说明}。"""
    try:
        if item_id == SPLASH:
            region = history.read_region(sd, splash.PATH, splash.OFFSET, splash.SIZE)
            if region is None:
                return {"empty": "没有大气层"}
            return images.thumbnail(splash.decode(region), splash.WIDTH, splash.HEIGHT)
        if item_id == BOOTLOGO:
            data = history.read_file(sd, hekate.BOOTLOGO)
            if data is None:
                return {"empty": "使用 hekate 自带的开机图"}
            rgba, w, h = images.decode_bmp(data)
            landscape, lw, lh = images.rotate_cw(images.opaque(rgba), w, h)
            return images.thumbnail(landscape, lw, lh)
        if item_id == NYX_BG:
            data = history.read_file(sd, hekate.BACKGROUND)
            if data is None:
                return {"empty": "默认背景（纯色）"}
            return images.thumbnail(*images.decode_bmp(data))
        if item_id.startswith(ICON):
            entry, _ = _entry(sd, item_id)
            path, default = hekate.current_icon(sd, entry)
            if path is None:
                return {"empty": "默认图标"}
            result = images.thumbnail(*images.decode_bmp(history.read_file(sd, path) or b""))
            return {**result, "default": default}
        if item_id.startswith(THEME) and item_id != NEW_THEME:
            preview = _theme_summary(history.inside(sd, item_id[len(THEME):]))["preview"]
            return preview or {"empty": "没有背景图"}
    except (ImageError, ScreenError, ThemeError, ValueError, OSError) as exc:
        return {"empty": f"读不了：{api.explain(exc)}"}
    return {"empty": ""}


# ======== 替换 ========

def _pixels(payload: dict, w: int, h: int, keep_alpha: bool = False) -> bytes:
    try:
        rgba = base64.b64decode(payload.get("rgba") or "", validate=True)
    except ValueError:
        raise ScreenError("图片数据不完整，请重新选一次图片") from None
    if (int(payload.get("w", 0)), int(payload.get("h", 0))) != (w, h) or len(rgba) != w * h * 4:
        raise ScreenError(f"图片大小不对，要 {w}×{h}")
    return rgba if keep_alpha else images.opaque(rgba)


def _jpeg(payload: dict) -> bytes:
    try:
        return base64.b64decode(payload.get("jpeg") or "", validate=True)
    except ValueError:
        raise ScreenError("图片数据不完整，请重新选一次图片") from None


def _theme_name(sd: str, name: str) -> str:
    stem = (_BAD_NAME.sub("_", name).strip(" .") or "我的主题")[:60]
    rel = f"{THEMES_DIR}/{stem}.nxtheme"
    n = 2
    while _exists(sd, rel):
        rel = f"{THEMES_DIR}/{stem} ({n}).nxtheme"
        n += 1
    return rel


def apply(sd: str, card: dict, item_id: str, payload: dict) -> dict:
    """把页面交来的图写到卡上，返回这次的修改记录。写之前备份，中途出错把已经改的放回去。"""
    if item_id == SPLASH:
        reason = splash.check(history.inside(sd, splash.PATH))
        if reason:
            raise ScreenError(reason)
        region = splash.encode(_pixels(payload, splash.WIDTH, splash.HEIGHT))
        title, writes = "替换大气层开机画面", [("region", splash.PATH, region)]
    elif item_id == BOOTLOGO:
        if not os.path.isdir(os.path.join(sd, "bootloader")):
            raise ScreenError("卡上没有 hekate（找不到 bootloader 文件夹）")
        portrait, pw, ph = images.rotate_ccw(_pixels(payload, hekate.LOGO_W, hekate.LOGO_H), hekate.LOGO_W, hekate.LOGO_H)
        title, writes = "替换 hekate 开机图", [("file", hekate.BOOTLOGO, images.encode_bmp(portrait, pw, ph))]
    elif item_id == NYX_BG:
        if not os.path.isdir(os.path.join(sd, "bootloader")):
            raise ScreenError("卡上没有 hekate（找不到 bootloader 文件夹）")
        bmp = images.encode_bmp(_pixels(payload, hekate.BG_W, hekate.BG_H), hekate.BG_W, hekate.BG_H)
        title, writes = "替换 hekate 背景", [("file", hekate.BACKGROUND, bmp)]
    elif item_id.startswith(ICON):
        entry, entries = _entry(sd, item_id)
        plan = hekate.icon_plan(sd, entry, entries)
        size = hekate.ICON_SIZE
        bmp = images.encode_bmp(_pixels(payload, size, size, keep_alpha=True), size, size)
        title, writes = f"替换启动项「{entry.name}」的图标", [("file", plan["write"], bmp)]
        if plan["ini"]:
            text = (history.read_file(sd, plan["ini"]) or b"").decode("utf-8", "surrogateescape")
            edited = hekate.set_icon(text, entry.name, plan["value"]).encode("utf-8", "surrogateescape")
            writes.append(("file", plan["ini"], edited))
    elif item_id == NEW_THEME:
        target = nxtheme.target_key(str(payload.get("target") or "home")) or "home"
        layout = _layout(payload, target)
        try:
            data = nxtheme.build(str(payload.get("name") or ""), str(payload.get("author") or ""), target,
                                 _jpeg(payload) if payload.get("jpeg") else None,
                                 None if layout is nxtheme.KEEP else layout)
        except ThemeError as exc:
            raise ScreenError(str(exc)) from None
        rel = _theme_name(sd, str(payload.get("name") or ""))
        title, writes = f"新建主题「{os.path.basename(rel)}」", [("file", rel, data)]
    elif item_id == THEME_DEFAULT:
        files = installed_theme(sd)
        if not files:
            raise ScreenError("系统现在就是默认主题，没有要删的")
        title, writes = "恢复系统默认主题", [("remove", rel, None) for rel in files]
    elif item_id.startswith(THEME):
        rel = item_id[len(THEME):]
        original = history.read_file(sd, rel)
        if original is None:
            raise ScreenError("找不到这个主题了，请刷新")
        try:
            target = nxtheme.target_key(nxtheme.load(original).target)
            if target is None:
                raise ThemeError("这个主题没写用在哪个界面，不能改")
            layout = _layout(payload, target)
            jpeg = _jpeg(payload) if payload.get("jpeg") else None
            if jpeg is None and layout is nxtheme.KEEP:
                raise ScreenError("没有要改的")
            data = nxtheme.edit(original, jpeg, layout)
        except ThemeError as exc:
            raise ScreenError(str(exc)) from None
        what = "背景和布局" if jpeg is not None and layout is not nxtheme.KEEP else "背景" if jpeg is not None else "布局"
        title, writes = f"修改主题「{os.path.basename(rel)}」的{what}", [("file", rel, data)]
    else:
        raise ScreenError("这个界面现在还不能替换")
    return _write(sd, card, item_id, title, writes)


def _layout(payload: dict, target: str):
    """页面选的布局 → layouts.Built；None 是去掉布局；nxtheme.KEEP 是不动。"""
    choice = payload.get("layout")
    if not isinstance(choice, dict):
        return nxtheme.KEEP
    try:
        if choice.get("none"):
            return None
        if "import" in choice:
            return layouts.imported(str(choice.get("import") or ""), target)
        catalog = store.catalog()
        uuid = str(choice.get("uuid") or "")
        found = catalog.layouts.get(uuid)
        if found is not None and found.target != target:
            raise LayoutError(f"这个布局是给「{nxtheme.target_label(found.target)}」用的")
        choices = choice.get("choices") if isinstance(choice.get("choices"), dict) else {}
        return layouts.build(catalog, uuid, choices)
    except LayoutError as exc:
        raise ScreenError(str(exc)) from None


def _prune_dirs(sd: str, rels: list[str]) -> None:
    """删完文件后把空了的文件夹也删掉（到 atmosphere/contents 为止）。"""
    stop = os.path.normcase(os.path.abspath(os.path.join(sd, *CONTENTS.split("/"))))
    for folder in sorted({os.path.dirname(os.path.abspath(history.inside(sd, r))) for r in rels}, key=len, reverse=True):
        while os.path.normcase(folder).startswith(stop + os.sep):
            try:
                os.rmdir(folder)
            except OSError:
                break
            folder = os.path.dirname(folder)


def _write(sd: str, card: dict, item_id: str, title: str, writes: list[tuple[str, str, bytes | None]]) -> dict:
    recorder = history.Recorder(sd, {"key": card["key"], "label": card["label"]}, item_id, title)
    try:
        for kind, rel, data in writes:
            if kind == "region":
                recorder.keep_region(rel, splash.OFFSET, splash.SIZE)
                history.write_region(sd, rel, splash.OFFSET, data)
            elif kind == "remove":
                recorder.keep_file(rel)
                history.remove_file(sd, rel)
            else:
                recorder.keep_file(rel)
                history.write_file(sd, rel, data)
    except BaseException:
        recorder.rollback()
        raise
    removed = [rel for kind, rel, _ in writes if kind == "remove"]
    if removed:
        _prune_dirs(sd, removed)
        detail = f"删掉 {len(removed)} 个文件"
    else:
        detail = "、".join(rel for _, rel, _ in writes)
    record = recorder.commit(detail)
    if item_id == SPLASH:
        remember_splash(card["key"], writes[0][2])
    return record


def reapply_splash(sd: str, card: dict) -> dict:
    """换包后把上次的大气层开机画面重新写进新的 package3。"""
    region = remembered_splash(card["key"])
    if region is None:
        raise ScreenError("没有记住之前写过的开机画面")
    reason = splash.check(history.inside(sd, splash.PATH))
    if reason:
        raise ScreenError(reason)
    return _write(sd, card, SPLASH, "重新写入大气层开机画面", [("region", splash.PATH, region)])


def undo(sd: str, card: dict, record_id: str) -> dict:
    record = history.undo(sd, record_id)
    if record["item"] == SPLASH:
        remember_splash(card["key"], None)          # 用户自己撤销的，就不再提示"被还原了"
    return record
