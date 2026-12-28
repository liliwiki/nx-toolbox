"""一次操作的计划：这次是安装、更新、重装还是只清理，卡上哪些清掉、整合包里哪些装进去，
要不要做快照，有哪几步。页面上看到的（plan）和真正执行的（start）都用 make() 算出来的同一份计划；
页面上的说法也只认这里的 mode，不自己再判断一遍。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from core import card, extras, patches, ports, rules, source, ultra

# 步骤名：页面的进度条按名字认步骤，名字改了页面也要跟着改
S_DOWNLOAD, S_EXTRACT, S_SNAPSHOT, S_CLEAN, S_INSTALL, S_VERIFY = (
    "下载整合包", "解压并检查", "创建快照", "清理旧文件", "安装新文件", "校验")
F_DOWNLOAD, F_EXTRACT, F_COPY = "下载固件", "解压", "复制到存储卡"
R_RESTORE = "恢复文件"
S_EXTRAS_DOWNLOAD, S_EXTRAS_INSTALL = "准备附加功能", "写入附加功能"
S_STORE_DOWNLOAD, S_STORE_DECRYPT, S_STORE_INSTALL = "下载软件", "解密", "装进存储卡"
S_STORE_REMOVE = "从存储卡删掉"

# install 卡上没有大气层，装进去；update 换成别的版本；reinstall 卡上已经是这个版本；clean 不装包只清理；
# extras 不装包、没有要清的，只装勾选的下载内容
TITLES = {"install": "安装整合包", "update": "更新整合包", "reinstall": "重装整合包", "clean": "清理存储卡",
          "extras": "安装下载内容"}

MAX_ITEMS = 300                     # 每个类别最多列出这么多项，再多页面就卡了
APP_GROUPS = ("emus", "ports", "unknown")     # 这几类里 switch 下的软件显示名字和图标
TITLE_INFO_FILE = "toolbox.json"    # 插件自带的说明文件，里面有给人看的名字


def ruleset(card_path: str, listing: source.Listing | None, settings: dict) -> rules.RuleSet:
    """这张卡、这个整合包、这些设置下的规则。"""
    white: list[tuple[str, str]] = []
    black: list[tuple[str, str]] = []
    if settings["read_sd"]:
        sd_white, sd_black = rules.sd_lists(card_path)
        white += [(p, "SD 卡") for p in sd_white]
        black += [(p, "SD 卡") for p in sd_black]
    if listing:
        white += [(p, "整合包") for p in listing.lists["white"]]
        black += [(p, "整合包") for p in listing.lists["black"]]
    files = listing.files if listing else None
    return rules.RuleSet(settings["groups"], settings["user"], white, black, files, card.is_card(card_path),
                         root=card_path, known_patch_ids=set(settings["patch_ids"]))


def mode_of(card_path: str, listing: source.Listing | None) -> str:
    if not listing:
        return "clean"
    ams = card.info(card_path)["ams"]
    if not ams:
        return "install"
    return "reinstall" if listing.ams and ams == listing.ams else "update"


def cached_package(listing: source.Listing | None) -> str | None:
    """在线整合包这个窗口里下载过，而且和现在读到的清单是同一个包，就直接用。"""
    if not listing or listing.kind != "online":
        return None
    return source.lookup(listing.location, listing.remote)


@dataclass
class Plan:
    card_path: str
    listing: source.Listing | None
    ruleset: rules.RuleSet
    nodes: list[rules.Node]
    mode: str
    installs: list[str]           # 整合包里要装进去的文件（相对整合包根目录）
    backup: bool                  # 有东西可以存进快照：要清掉的，或者会被覆盖的
    snapshot: bool                # 这次做快照：开了快照，而且有东西可存
    cached: str | None            # 已经下载好的在线整合包，有就不用再下
    picks: extras.Picks           # 附加功能（见 core/extras.py）：勾选的下载内容，装整合包时再加上改过的设置
    texts: dict                   # 在线菜单的文件（下载内容在里面）
    env: dict                     # 脚本里的 {ams_version} 这些
    extra_titles: list[str]       # 页面上显示的：要做哪些附加功能

    @property
    def deletes(self) -> list[rules.Node]:
        return [n for n in self.nodes if not n.verdict.keep]

    @property
    def delete_files(self) -> int:
        return sum(n.files for n in self.deletes)

    @property
    def steps(self) -> list[str]:
        listing, steps = self.listing, []
        if listing and listing.kind == "online" and not self.cached:
            steps.append(S_DOWNLOAD)
        if listing and listing.kind == "local" and not source.is_zip(listing.location):
            steps.append(S_EXTRACT)       # zip 直接从压缩包里读着写进卡；在线的都是 zip
        if self.picks:
            steps.append(S_EXTRAS_DOWNLOAD)   # 在快照前下好、演一遍，才知道会覆盖卡上哪些文件
        if self.snapshot:
            steps.append(S_SNAPSHOT)
        if self.deletes:
            steps.append(S_CLEAN)
        if listing:
            steps += [S_INSTALL, S_VERIFY]
        if self.picks:
            steps.append(S_EXTRAS_INSTALL)
        return steps

    @property
    def title(self) -> str:
        return TITLES[self.mode]

    @property
    def snapshot_title(self) -> str:
        return f"{self.title} {self.listing.ams or ''}".strip() if self.listing else self.title


def picks_of(settings: dict, with_tweaks: bool) -> extras.Picks:
    """勾选的下载内容；装整合包时还有用户改过的设置（整合包会把它们盖回默认，装好后要改回来）。"""
    return extras.Picks(list(settings.get("extras") or []), dict(settings.get("tweaks") or {}) if with_tweaks else {})


def env_of(card_path: str, listing: source.Listing | None) -> dict:
    """脚本里的主机变量：大气层版本用要装的整合包的，不装包用卡上的（见 core/ultra.py）。"""
    info = card.info(card_path)
    ams = (listing.ams if listing else None) or info["ams"]
    hos = (listing.hos if listing else None) or info["hos"]
    return {"ams_version": ams or "", "hos_version": hos or ""}


def make(card_path: str, listing: source.Listing | None, settings: dict, menu: extras.Menu | None = None,
         titles: dict | None = None, paths: dict | None = None) -> Plan:
    """titles：附加功能的 id → 名字（页面上读到的菜单），只是给页面显示用。paths：下载内容会写哪些文件（见 extras.installs_of）。"""
    rs = ruleset(card_path, listing, settings)
    rs.store_latest = extras.store_versions(menu.texts if menu else {})
    nodes = rules.scan(card_path, rs)
    installs = [f for f in listing.files if rs.will_install(f)] if listing else []
    picks = picks_of(settings, bool(listing))
    titles = titles or {}
    picks.actions = [i for i in picks.actions if i in titles]                # 勾过、但现在的包没列出来的不做
    shown = [title for i, title in titles.items() if i in picks.actions]     # 按菜单里的顺序
    if picks.tweaks:
        shown.append(f"改回你改过的 {len(picks.tweaks)} 项设置")
    if listing and extras.has_settings(card_path):
        if settings.get("defaults_next"):
            shown.append("其余设置恢复成整合包默认的")   # 用户点了「不再记住」：这次不保留卡上的
        else:
            picks.keep = True              # 卡上现在的设置（在主机上设的也算），整合包装好后改回来
            shown.append("保留卡上现在的设置")
    if listing:
        picks.paths = dict(paths or {})    # 卡上装过的下载内容，清理会清掉的装回去（和 extras.lost_downloads 一样算）
        disk, new = ultra.Disk(ultra.Base(card_path), ""), {rules.norm(f) for f in installs}
        lost = [i for i, p in picks.paths.items() if i not in picks.actions and extras.installed(p, disk)
                and any(disk.exists(f) and rules.norm(f) not in new and not rs.evaluate(rules.norm(f)).keep for f in p)]
        if lost:
            picks.restore = lost
            shown.append(f"装回卡上原有的 {'、'.join(titles.get(i, '') for i in lost)}")
    if not shown:
        picks = extras.Picks()             # 勾的东西菜单里都没有了
    # 附加功能会覆盖卡上哪些文件，要演一遍才知道，所以有就当有东西可存（没有的话快照那一步什么也不存）
    backup = _has_backup(card_path, nodes, installs) or bool(picks)
    mode = mode_of(card_path, listing)
    if mode == "clean" and picks and not any(not n.verdict.keep for n in nodes):
        mode = "extras"
    return Plan(card_path, listing, rs, nodes, mode, installs, backup, bool(settings["snapshot"]) and backup,
                cached_package(listing), picks, menu.texts if menu else {}, env_of(card_path, listing), shown)


def _has_backup(card_path: str, nodes: list[rules.Node], installs: list[str]) -> bool:
    """游戏、影音和虚拟系统动辄几十 GB，不进快照；空卡装包时没有可备份的东西。"""
    if any(not n.verdict.keep and n.verdict.group not in rules.NO_SNAPSHOT for n in nodes):
        return True
    return any(os.path.isfile(os.path.join(card_path, f)) for f in installs)


def extras_steps(snapshot: bool) -> list[str]:
    return [S_EXTRAS_DOWNLOAD] + ([S_SNAPSHOT] if snapshot else []) + [S_EXTRAS_INSTALL]


def store_steps(snapshot: bool) -> list[str]:
    return [S_STORE_DOWNLOAD, S_STORE_DECRYPT] + ([S_SNAPSHOT] if snapshot else []) + [S_STORE_INSTALL]


def store_remove_steps(snapshot: bool) -> list[str]:
    return ([S_SNAPSHOT] if snapshot else []) + [S_STORE_REMOVE]


def firmware_steps(item: dict, reuse: str | None) -> list[str]:
    name = item.get("file") or item.get("path") or ""
    return ([F_DOWNLOAD] if item.get("url") and not reuse else []) + ([] if source.is_zip(name) else [F_EXTRACT]) + [F_COPY]


# ---- 给页面看的样子 ----

def view(plan: Plan) -> dict:
    """页面上的分组、每一项的说明和总数。"""
    groups = []
    for meta in rules.GROUPS:
        mine = [n for n in plan.nodes if n.verdict.group == meta["id"]]
        if not mine:
            continue
        items = [describe(plan.card_path, n.path, n.is_dir, n.verdict, plan.ruleset) for n in mine[:MAX_ITEMS]]
        if meta["id"] in ("rest", "unknown") and not plan.ruleset.card:
            # 不是存储卡：白名单以外的也不动，这一组只是列出来，不能改
            meta = {**meta, "kind": "keep", "fixed": True, "desc": "不是存储卡，只更新整合包里的文件"}
        groups.append({**meta, **_outcome(mine), "count": len(mine), "items": items, "more": max(0, len(mine) - MAX_ITEMS)})
    size = sum(n.size for n in plan.nodes
               if n.verdict.group not in rules.NO_SNAPSHOT and (not n.verdict.keep or n.verdict.overwritten))
    return {"groups": groups, "card_mode": plan.ruleset.card, "mode": plan.mode,
            "extras": plan.extra_titles,
            "totals": {"delete": plan.delete_files, "install": len(plan.installs), "extras": len(plan.extra_titles),
                       "snapshot_mb": round(size / 1048576, 1), "backup": plan.backup}}


def describe(card_path: str, path: str, is_dir: bool, verdict: rules.Verdict, rs: rules.RuleSet) -> dict:
    """一项（文件或文件夹）在页面上的一行。"""
    why = rules.WHY[verdict.why]
    if verdict.keep:
        cls, text = "keep", f"{why} · 保留" + ("，同名文件会更新" if verdict.overwritten else "")
    else:
        cls, text = "del", f"{why} · 清除"
    program = app_file(card_path, path) if verdict.group in APP_GROUPS else None
    return {"path": path, "dir": is_dir, "keep": verdict.keep, "cls": cls, "text": text,
            "hint": _hint(card_path, path, rs, verdict.group, program), "fixed": verdict.why == "pc", "app": bool(program)}


def app_file(card_path: str, path: str) -> str | None:
    """switch 里的一项（文件夹或 .nro）的程序文件，用来读名字和图标。没有就是 None。"""
    parts = path.replace("\\", "/").split("/")
    if len(parts) < 2 or parts[-2].lower() != "switch":
        return None
    full = os.path.join(card_path, *parts)
    if os.path.isfile(full):
        return full if full.lower().endswith(".nro") else None
    name = ports.key(parts[-1])
    for folder, near in ((full, False), (os.path.dirname(full), True)):      # 先在文件夹里找，没有再看外面同名的
        try:
            found = sorted(n for n in os.listdir(folder) if n.lower().endswith(".nro") and not n.startswith("."))
        except OSError:
            continue
        best = next((n for n in found if ports.key(n) == name), None if near or not found else found[0])
        if best:
            return os.path.join(folder, best)
    return None


def _size(amount: int) -> str:
    return f"{amount / 1e9:.1f} GB" if amount >= 1e9 else f"{amount / 1e6:.0f} MB" if amount >= 1e6 else f"{max(1, round(amount / 1e3))} KB"


def _hint(card_path: str, path: str, rs: rules.RuleSet, group: str = "", program: str | None = None) -> str:
    """模拟器、移植游戏、认不出来的软件：程序里写的名字和版本；后两种再加上多大。
    atmosphere/contents 下的模块如果带了 toolbox.json，就用里面的名字；没有就不显示。
    exefs_patches 下的文件夹写上是哪个游戏的补丁、有几个。"""
    parts = path.replace("\\", "/").split("/")
    app = rs.store.get(rules.norm(path))
    if app:
        have, latest = rules.store_version(card_path, app), rs.store_latest.get(app)
        if have and latest and have != latest:
            return f"{app} · 商店里有新版本 {latest}（装的是 {have}）"
        return f"{app} {have}".strip()
    if group in APP_GROUPS and len(parts) > 1 and parts[-2].lower() == "switch":
        info = ports.read_app(program) if program else ports.App()
        if group == "emus":
            latest = rs.store_latest.get(next((n for n in rs.store_latest if ports.key(n) == ports.key(parts[-1])), ""), "")
            return f"{info.label} · 商店里有新版本 {latest}" if latest and ports.newer(info.version, latest) else info.label
        size = rs.folder(rules.norm(path)).size or (os.path.getsize(program) if program else 0)
        return " · ".join(t for t in (info.label, _size(size) if size else "") if t)
    if len(parts) == 3 and rules.norm("/".join(parts[:2])) in patches.PATCH_DIRS:
        info = rs.patch_folder(rules.norm(path))[0]
        return patches.describe(info) if info.files else ""
    if len(parts) != 3 or [p.lower() for p in parts[:2]] != ["atmosphere", "contents"]:
        return ""
    try:
        name = json.loads(Path(card_path, path, TITLE_INFO_FILE).read_text(encoding="utf-8-sig")).get("name")
    except (OSError, ValueError, AttributeError):
        return ""
    return name.strip() if isinstance(name, str) else ""


def _outcome(nodes: list[rules.Node]) -> dict:
    kept = sum(n.verdict.keep for n in nodes)
    gone = len(nodes) - kept
    if not gone:
        return {"cls": "keep", "text": "保留", "checked": "true"}
    if not kept:
        return {"cls": "del", "text": "清除", "checked": "false"}
    return {"cls": "mix", "text": f"保留 {kept} 项 · 清除 {gone} 项", "checked": "mixed"}
