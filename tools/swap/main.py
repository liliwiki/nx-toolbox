"""换包工具：页面能调用的接口。

这里只做三件事：检查参数、调用 core 里的模块、把结果整理成页面要的样子。
判断和计算都在 core 里（见 core/__init__.py）。
"""

from __future__ import annotations

import os
import time

from core import card, firmware, patches, plan, rules, run, snapshots, source
from nxsdk import api
from nxsdk.api import BaseApi, Cancelled, Job

TOOL_ID = "swap"
TOOL_NAME = "换包"
DEFAULT_URL = "https://download.liliwiki.com/toolbox/atmosphere.zip"
# 以前的默认地址。保存设置时默认值也会写进文件，所以要认出来换成现在的，不能当成自定义地址
OLD_DEFAULT_URLS = {
    "https://download.liliwiki.com/backup/xlcj/atmosphere.zip",
    "https://download.nswiki.cn/hahappify/xlcj/atmosphere.zip",
}
# patch_ids：读过的整合包里 exefs_patches 补丁的 Build ID，用来认出卡上哪些是系统补丁（见 core/patches.py）
DEFAULTS = {"url": DEFAULT_URL, "snapshot": True, "read_sd": True, "groups": {}, "user": {}, "patch_ids": []}
OPTION_KEYS = ("url", "snapshot", "read_sd")
CLOSE_WAIT = 5                      # 关窗口时还有任务在跑：先让它停下，最多等这么久再删缓存
ARCHIVE_FILTER = ("压缩包 (*.zip;*.7z;*.rar)",)


class Api(BaseApi):
    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self._listing: source.Listing | None = None
        self._source_error = ""
        self._job: Job | None = None
        source.sweep()                 # 上次没正常关窗口（崩溃、被结束）留下的下载

    def _shutdown(self) -> None:
        """关窗口：还在跑的任务先停下，再删掉这个窗口下载的整合包和固件。"""
        if self._busy():
            self._job.cancel()
            deadline = time.time() + CLOSE_WAIT
            while self._busy() and time.time() < deadline:
                time.sleep(0.1)
        source.close()

    # ---- 设置 ----

    def _settings(self) -> dict:
        settings = api.tool_settings(TOOL_ID, DEFAULTS)
        if settings["url"] in OLD_DEFAULT_URLS:
            settings["url"] = DEFAULT_URL
        return settings

    def _save(self, **patch) -> dict:
        return api.update_tool_settings(TOOL_ID, DEFAULTS, patch)

    @staticmethod
    def _public(settings: dict) -> dict:
        """给页面看的设置。默认下载地址不外露，用空字符串表示"用默认的"。"""
        public = {k: v for k, v in settings.items() if k != "patch_ids"}
        return {**public, "url": "" if settings["url"] == DEFAULT_URL else settings["url"]}

    def options(self) -> dict:
        return self._public(self._settings())

    def set_option(self, key: str, value) -> dict:
        if key not in OPTION_KEYS:
            return {"error": f"没有这个设置：{key}"}
        if key == "url":
            value = str(value).strip() or DEFAULT_URL
        return self._public(self._save(**{key: value}))

    # ---- 存储卡 ----

    def cards(self) -> list[dict]:
        return card.detect()

    def _dialog(self, kind: str, file_types: tuple = ()) -> str | None:
        if self._window is None:
            return None
        import webview
        mode = getattr(webview.FileDialog, kind)
        picked = self._window.create_file_dialog(mode, file_types=file_types) if file_types else self._window.create_file_dialog(mode)
        return picked[0] if picked else None

    def pick_card(self, path: str | None = None) -> dict:
        path = path or self._dialog("FOLDER")
        return self.card(path) if path else {"cancelled": True}

    def card(self, path: str) -> dict:
        reason = card.check_target(path)
        return {"error": reason} if reason else {"card": card.info(path)}

    def card_stamp(self, path: str) -> dict:
        """卡上内容的指纹。界面隔一会儿取一次，变了就重新计算要清哪些；有任务在跑时不取，免得和任务抢卡。"""
        if self._busy():
            return {"busy": True}
        try:
            return {"stamp": card.stamp(path)} if os.path.isdir(path) else {"error": "这个位置不存在"}
        except OSError as exc:
            return {"error": api.explain(exc)}

    def eject(self, path: str, force: bool = False) -> dict:
        """弹出存储卡。被别的程序占着时返回 {"busy": True}，页面问过用户再带 force 强制弹出。"""
        return card.eject(path, bool(force))

    # ---- 整合包来源 ----

    def _learn_patches(self) -> None:
        """记下这个整合包带的系统补丁的 Build ID。以后只清理、或者换成别家的包时，也认得出卡上旧的系统补丁。"""
        ids = patches.package_ids(self._listing.files) if self._listing else set()
        known = self._settings()["patch_ids"]
        new = sorted(ids - set(known))
        if new:
            self._save(patch_ids=(known + new)[-patches.MAX_LEARNED:])

    def source(self) -> dict:
        listing = self._listing
        if listing is None:
            return {"kind": "none", "error": self._source_error}
        return {"kind": listing.kind, "name": listing.name, "ams": listing.ams, "hos": listing.hos,
                "files": len(listing.files), "mb": round(listing.size / 1048576, 1), "error": "",
                "downloaded": bool(plan.cached_package(listing))}

    def use_source(self, kind: str, path: str | None = None) -> dict:
        """kind: online / local / none。

        本地压缩包里只有固件，返回 {"firmware": 路径}，页面问用户要不要加到「固件」；
        整合包和固件放在一起的，用里面的整合包，再带上 also_firmware（里面固件的名字）和 archive，页面问要不要把固件也加进去。"""
        self._source_error = ""
        extra = {}
        try:
            if kind == "online":
                self._listing = None
                self._listing = source.list_online(self._settings()["url"])
            elif kind == "local":
                path = path or self._dialog("OPEN", ARCHIVE_FILTER)
                if not path:
                    return {**self.source(), "cancelled": True}
                contents = source.inspect(path)
                if contents is None:
                    return {**self.source(), "error": "读不了这个压缩包，可能已经损坏，或者不是 zip、7z、rar"}
                if not contents.package:
                    if contents.firmware:
                        return {**self.source(), "firmware": path}
                    return {**self.source(), "error": "这不是整合包：里面没有 atmosphere、bootloader 或 payload.bin"}
                self._listing = source.list_local(path, contents)
                if contents.firmware:
                    extra = {"also_firmware": firmware.names_in(path, contents), "archive": path}
            else:
                self._listing = None
            self._learn_patches()
        except Exception as exc:
            self._source_error = f"读不到整合包的内容。{api.report(exc, '读整合包清单')}"
        return {**self.source(), **extra}

    # ---- 计划与规则 ----

    def _rules(self, card_path: str) -> rules.RuleSet:
        return plan.ruleset(card_path, self._listing, self._settings())

    def plan(self, card_path: str) -> dict:
        reason = card.check_target(card_path)
        if reason:
            return {"error": reason}
        return {**plan.view(plan.make(card_path, self._listing, self._settings())), "source": self.source()}

    def set_group(self, group_id: str, on: bool) -> dict:
        if group_id not in rules.GROUP_DEFAULTS:
            return {"error": f"这个类别不能开关：{group_id}"}
        settings = self._settings()
        probe = rules.RuleSet(settings["groups"], {}, [], [], self._listing.files if self._listing else None)
        # 整组重新勾选时，把组里单独设过的项一起还原
        user = {p: v for p, v in settings["user"].items() if probe.group_of(rules.norm(p)) != group_id}
        self._save(groups={**settings["groups"], group_id: bool(on)}, user=user)
        return {"ok": True}

    def set_rule(self, card_path: str, path: str, keep: bool) -> dict:
        return self.set_rules(card_path, [path], keep)

    def set_rules(self, card_path: str, paths: list[str], keep: bool) -> dict:
        """把这些路径设成保留或清除。结果和不设规则时一样的，就不留规则。"""
        targets = {rules.norm(p): p for p in paths}
        user = {p: v for p, v in self._settings()["user"].items() if rules.norm(p) not in targets}
        self._save(user=user)
        ruleset = self._rules(card_path)
        for key, path in targets.items():
            if ruleset.evaluate(key).keep != bool(keep):
                user[path] = "keep" if keep else "del"
        self._save(user=user)
        return {"ok": True}

    def children(self, card_path: str, path: str) -> list[dict]:
        """列出一个文件夹里面的东西，给页面一层层点进去用。path 为空表示卡的根目录。"""
        path = path.strip("/\\")
        folder = run._inside(card_path, path) if path else card_path
        ruleset = self._rules(card_path)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
        except OSError:
            return []
        if not path:
            entries = [e for e in entries if e.name.lower() not in rules.IGNORED_ROOTS]
        rows = []
        for entry in entries[:plan.MAX_ITEMS]:
            rel = f"{path}/{entry.name}" if path else entry.name
            rows.append(plan.describe(card_path, rel, entry.is_dir(follow_symlinks=False), ruleset.evaluate(rules.norm(rel)), ruleset))
        return rows

    def clear_rule(self, path: str) -> dict:
        settings = self._settings()
        self._save(user={p: v for p, v in settings["user"].items() if rules.norm(p) != rules.norm(path)})
        return {"ok": True}

    def rule_list(self, card_path: str) -> list[dict]:
        rows = self._rules(card_path).listing()
        for row in rows:
            row["hit"] = os.path.exists(os.path.join(card_path, row["path"]))
        return rows

    # ---- 执行 ----

    def _busy(self) -> bool:
        return self._job is not None and self._job.snapshot()["running"]

    def _run(self, title: str, steps: list[str], work, card_path: str, hurt: str = "可从快照恢复") -> dict:
        """hurt：停止时卡上已经改动了，日志里补一句怎么回事。"""
        def logged(job: Job):
            try:
                result = work(job)
            except Cancelled:
                api.oplog_add(TOOL_NAME, title, "已停止" + (f"，{hurt}" if job.snapshot()["danger"] else ""), ok=False)
                raise
            except Exception as exc:
                api.oplog_add(TOOL_NAME, title, f"失败：{api.explain(exc)}", ok=False)
                raise
            api.oplog_add(TOOL_NAME, title, result.pop("log", card_path))
            return result

        self._job = Job(title, steps).start(logged)
        return {"ok": True, "steps": steps}

    def _stale_online(self) -> bool:
        """要用这个窗口里下载好的在线整合包时，先问一下服务器：换了新包就重新读清单（旧的下载随之作废）。
        问不到服务器就照常用下载好的。"""
        listing = self._listing
        now = source.remote_identity(listing.location)
        if not now or source.same_file(listing.remote or {}, now):
            return False
        self.use_source("online")
        return True

    def _check_start(self, card_path: str) -> str | None:
        return card.check_target(card_path) or ("已经有任务在进行" if self._busy() else None)

    def start(self, card_path: str, expect_delete: int | None = None) -> dict:
        """expect_delete 是用户在确认框里看到的删除数量；和现在算出来的对不上就不开始。"""
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        todo = plan.make(card_path, self._listing, self._settings())
        if todo.cached and self._stale_online():
            return {"error": "在线整合包刚刚更新了，已经重新读取，请再确认一次", "replan": True}
        if expect_delete is not None and todo.delete_files != expect_delete:
            return {"error": f"卡上的内容变了（现在要清掉 {todo.delete_files} 个文件，确认时是 {expect_delete} 个），请重新确认",
                    "replan": True}
        if not todo.listing and not todo.deletes:
            return {"error": "没有需要清理的东西"}

        def work(job: Job) -> dict:
            result = run.update(job, todo)
            listing = todo.listing
            parts = [card_path, ("仅清理" if not listing else "在线" if listing.kind == "online" else "本地")
                     + ("（用已下载的包）" if todo.cached else "")]
            if result["deleted"]:
                parts.append(f"清掉 {result['deleted']}")
            if listing:
                parts.append(f"装入 {result['installed']}")
            result["log"] = " · ".join(parts)
            result["card"] = card.info(card_path)
            return result

        return self._run(todo.title, todo.steps, work, card_path)

    def progress(self) -> dict:
        return self._job.snapshot() if self._job else {"running": False, "idle": True}

    def pause(self, paused: bool) -> dict:
        if self._job:
            self._job.pause(bool(paused))
        return {"ok": True}

    def stop(self) -> dict:
        if self._job:
            self._job.cancel()
        return {"ok": True}

    # ---- 固件 ----

    def firmware_list(self, card_path: str | None = None) -> dict:
        hos = card.info(card_path)["hos"] if card_path and os.path.isdir(card_path) else None

        def mark(items: list[dict]) -> list[dict]:
            for item in items:
                item["compatible"] = None if not (hos and item["version"]) else (
                    tuple(map(int, item["version"].split("."))) <= tuple(map(int, hos.split("."))))
            return items

        result = {"local": mark(firmware.local()), "online": [], "online_error": "", "hos": hos}
        try:
            result["online"] = mark(firmware.online())
            for item in result["online"]:
                item["downloaded"] = firmware.downloaded(item)
        except Exception as exc:
            result["online_error"] = f"拿不到在线固件列表。{api.report(exc, '读在线固件列表')}"
        return result

    def firmware_add(self, path: str | None = None) -> dict:
        """加到本地固件。压缩包里还有整合包的话带上 package: True，页面问要不要用它更新。"""
        path = path or self._dialog("OPEN", ARCHIVE_FILTER)
        if not path:
            return {"cancelled": True}
        contents = source.inspect(path)
        if contents is None:
            return {"error": "读不了这个压缩包，可能已经损坏，或者不是 zip、7z、rar"}
        if not contents.firmware:
            return {"error": "这个压缩包里没有固件文件（.nca）"}
        try:
            added = firmware.add_local(path, contents)
        except Exception as exc:
            return {"error": api.report(exc, "添加本地固件")}
        return {"path": added[0], "names": [os.path.splitext(os.path.basename(p))[0] for p in added],
                "package": contents.package, "source": path}

    def firmware_delete(self, path: str) -> dict:
        try:
            firmware.delete_local(path)
        except OSError as exc:
            return {"error": api.explain(exc)}
        return {"ok": True}

    def firmware_install(self, card_path: str, item: dict) -> dict:
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}
        reuse = firmware.cached(item)

        def work(job: Job) -> dict:
            result = run.firmware(job, card_path, item, reuse)
            result["log"] = f"{item['name']} → {card_path}" + ("（用已下载的固件）" if reuse else "")
            return result

        return self._run("安装固件", plan.firmware_steps(item, reuse), work, card_path,
                         f"卡上的 {item['name']} 文件夹里固件不完整")

    # ---- 快照 ----

    def snapshots(self) -> dict:
        return {"items": snapshots.list_all(), "mb": snapshots.total_mb(), "max": snapshots.MAX_SNAPSHOTS}

    def snapshot_restore(self, snapshot_id: str, card_path: str) -> dict:
        reason = self._check_start(card_path)
        if reason:
            return {"error": reason}

        def work(job: Job) -> dict:
            result = run.restore(job, snapshot_id, card_path)
            result["log"] = f"{result['files']} 个文件 → {card_path}"
            return result

        return self._run("恢复快照", [plan.R_RESTORE], work, card_path)

    def snapshot_delete(self, snapshot_id: str) -> dict:
        snapshots.delete(snapshot_id)
        return self.snapshots()

    def snapshot_delete_all(self) -> dict:
        snapshots.delete_all()
        return self.snapshots()
