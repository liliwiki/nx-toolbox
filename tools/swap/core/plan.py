"""一次操作的计划：这次是安装、更新、重装还是只清理，卡上哪些清掉、整合包里哪些装进去，
要不要做快照，有哪几步。页面上看到的（plan）和真正执行的（start）都用 make() 算出来的同一份计划；
页面上的说法也只认这里的 mode，不自己再判断一遍。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from core import card, patches, rules, source

# 步骤名：页面的进度条按名字认步骤，名字改了页面也要跟着改
S_DOWNLOAD, S_EXTRACT, S_SNAPSHOT, S_CLEAN, S_INSTALL, S_VERIFY = (
    "下载整合包", "解压并检查", "创建快照", "清理旧文件", "安装新文件", "校验")
F_DOWNLOAD, F_EXTRACT, F_COPY = "下载固件", "解压", "复制到存储卡"
R_RESTORE = "恢复文件"

# install 卡上没有大气层，装进去；update 换成别的版本；reinstall 卡上已经是这个版本；clean 不装包只清理
TITLES = {"install": "安装整合包", "update": "更新整合包", "reinstall": "重装整合包", "clean": "清理存储卡"}

MAX_ITEMS = 300                     # 每个类别最多列出这么多项，再多页面就卡了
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
        if self.snapshot:
            steps.append(S_SNAPSHOT)
        if self.deletes:
            steps.append(S_CLEAN)
        if listing:
            steps += [S_INSTALL, S_VERIFY]
        return steps

    @property
    def title(self) -> str:
        return TITLES[self.mode]

    @property
    def snapshot_title(self) -> str:
        return f"{self.title} {self.listing.ams or ''}".strip() if self.listing else self.title


def make(card_path: str, listing: source.Listing | None, settings: dict) -> Plan:
    rs = ruleset(card_path, listing, settings)
    nodes = rules.scan(card_path, rs)
    installs = [f for f in listing.files if rs.will_install(f)] if listing else []
    backup = _has_backup(card_path, nodes, installs)
    return Plan(card_path, listing, rs, nodes, mode_of(card_path, listing), installs, backup,
                bool(settings["snapshot"]) and backup, cached_package(listing))


def _has_backup(card_path: str, nodes: list[rules.Node], installs: list[str]) -> bool:
    """游戏、影音和虚拟系统动辄几十 GB，不进快照；空卡装包时没有可备份的东西。"""
    if any(not n.verdict.keep and n.verdict.group not in rules.NO_SNAPSHOT for n in nodes):
        return True
    return any(os.path.isfile(os.path.join(card_path, f)) for f in installs)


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
        if meta["id"] == "rest" and not plan.ruleset.card:
            # 不是存储卡：白名单以外的也不动，这一组只是列出来，不能改
            meta = {**meta, "kind": "keep", "fixed": True, "desc": "不是存储卡，只更新整合包里的文件"}
        groups.append({**meta, **_outcome(mine), "count": len(mine), "items": items, "more": max(0, len(mine) - MAX_ITEMS)})
    size = sum(n.size for n in plan.nodes
               if n.verdict.group not in rules.NO_SNAPSHOT and (not n.verdict.keep or n.verdict.overwritten))
    return {"groups": groups, "card_mode": plan.ruleset.card, "mode": plan.mode,
            "totals": {"delete": plan.delete_files, "install": len(plan.installs),
                       "snapshot_mb": round(size / 1048576, 1), "backup": plan.backup}}


def describe(card_path: str, path: str, is_dir: bool, verdict: rules.Verdict, rs: rules.RuleSet) -> dict:
    """一项（文件或文件夹）在页面上的一行。"""
    why = rules.WHY[verdict.why]
    if verdict.keep:
        cls, text = "keep", f"{why} · 保留" + ("，同名文件会更新" if verdict.overwritten else "")
    else:
        cls, text = "del", f"{why} · 清除"
    return {"path": path, "dir": is_dir, "keep": verdict.keep, "cls": cls, "text": text,
            "hint": _hint(card_path, path, rs), "fixed": verdict.why == "pc"}


def _hint(card_path: str, path: str, rs: rules.RuleSet) -> str:
    """atmosphere/contents 下的模块如果带了 toolbox.json，就用里面的名字；没有就不显示。
    exefs_patches 下的文件夹写上是哪个游戏的补丁、有几个。"""
    parts = path.replace("\\", "/").split("/")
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
