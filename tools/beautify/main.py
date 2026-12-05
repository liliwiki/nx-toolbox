"""美化工具：页面能调用的接口。

这里只做三件事：检查参数、调用 core 里的模块、把结果整理成页面要的样子。
图片的裁剪和缩放在页面的 canvas 里做，交到这里的已经是目标大小的像素（或 JPEG）。
"""

from __future__ import annotations

import threading

from core import card, history, images, layouts, screens, store
from core.layouts import LayoutError
from core.screens import ScreenError
from nxsdk import api
from nxsdk.api import BaseApi, Job

TOOL_ID = "beautify"
TOOL_NAME = "美化"
DEFAULTS = {"author": ""}


class Api(BaseApi):
    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self._lock = threading.Lock()           # 同一时间只写一样东西
        self._store_job: Job | None = None      # 正在下载布局包

    # ---- 存储卡 ----

    def cards(self) -> list[dict]:
        return card.detect()

    def card(self, path: str) -> dict:
        reason = card.check_target(path)
        return {"error": reason} if reason else {"card": card.info(path)}

    def pick_card(self) -> dict:
        if self._window is None:
            return {"cancelled": True}
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return self.card(picked[0]) if picked else {"cancelled": True}

    def eject(self, path: str) -> dict:
        ok, message = card.eject(path)
        return {"ok": ok, "message": message}

    # ---- 界面 ----

    def overview(self, path: str) -> dict:
        reason = card.check_target(path)
        if reason:
            return {"error": reason}
        try:
            return screens.overview(path, card.key(path))
        except OSError as exc:
            return {"error": f"读不了这张卡：{api.report(exc, '读卡上的界面')}"}

    def thumb(self, path: str, item_id: str) -> dict:
        return screens.thumb(path, item_id)

    def options(self) -> dict:
        return api.tool_settings(TOOL_ID, DEFAULTS)

    def apply(self, path: str, item_id: str, payload: dict) -> dict:
        reason = card.check_target(path)
        if reason:
            return {"error": reason}
        if not self._lock.acquire(blocking=False):
            return {"error": "正在写入，请稍等"}
        info, payload = card.info(path), payload or {}
        try:
            record = screens.apply(path, info, item_id, payload)
            if item_id == screens.NEW_THEME and payload.get("author") is not None:
                api.update_tool_settings(TOOL_ID, DEFAULTS, {"author": str(payload["author"]).strip()})
        except ScreenError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            message = api.report(exc, "替换界面")
            api.oplog_add(TOOL_NAME, "替换失败", message, ok=False)
            return {"error": message}
        finally:
            self._lock.release()
        api.oplog_add(TOOL_NAME, record["title"], f"{info['letter']} · {record['detail']}")
        return {"ok": True, "record": record}

    def reapply_splash(self, path: str) -> dict:
        reason = card.check_target(path)
        if reason:
            return {"error": reason}
        if not self._lock.acquire(blocking=False):
            return {"error": "正在写入，请稍等"}
        info = card.info(path)
        try:
            record = screens.reapply_splash(path, info)
        except ScreenError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": api.report(exc, "重新写入开机画面")}
        finally:
            self._lock.release()
        api.oplog_add(TOOL_NAME, record["title"], info["letter"])
        return {"ok": True, "record": record}

    def forget_splash(self, path: str) -> dict:
        screens.remember_splash(card.key(path), None)
        return {"ok": True}

    # ---- 布局商店 ----

    def store_state(self) -> dict:
        """本地有没有布局包、要不要问一下下载站有没有新的，以及正在进行的下载。"""
        return {**store.state(), "job": self.store_job()}

    def store_check(self) -> dict:
        try:
            return {"newer": store.check()}
        except OSError as exc:
            return {"error": api.explain(exc)}

    def store_update(self) -> dict:
        if self._store_job is not None and self._store_job.snapshot()["running"]:
            return {"ok": True}

        def work(job: Job) -> dict:
            job.step("下载布局")

            def progress(done: int, total: int) -> None:
                detail = f"{done / 1048576:.1f} / {total / 1048576:.1f} MB" if total else f"{done / 1048576:.1f} MB"
                job.progress(done / total if total else 0.0, detail)

            store.download(progress, job.check)
            count = len(store.catalog().layouts)
            api.oplog_add(TOOL_NAME, "更新布局商店", f"{count} 个布局")
            return {"count": count}

        self._store_job = Job("下载布局", ["下载布局"]).start(work)
        return {"ok": True}

    def store_job(self) -> dict | None:
        return self._store_job.snapshot() if self._store_job is not None else None

    def store_cancel(self) -> dict:
        if self._store_job is not None:
            self._store_job.cancel()
        return {"ok": True}

    def store_layouts(self, target: str) -> dict:
        """一个界面的全部布局，每个带上它能用的可选项（这个界面共用的加上它自己的）。"""
        try:
            catalog = store.catalog()
        except LayoutError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": api.report(exc, "读布局包")}
        items = [{**l.public(), "options": [o.public() for o in catalog.options(l)]} for l in catalog.for_target(target)]
        return {"layouts": items, "commit": catalog.commit[:7], "fetched": store.state()["fetched"]}

    def check_layout_file(self, text: str, target: str) -> dict:
        """导入 layout.json 时先检查一遍（是不是布局、是不是给这个界面用的），不用等到写入才报错。"""
        try:
            layouts.imported(str(text or ""), str(target or ""))
        except LayoutError as exc:
            return {"error": str(exc)}
        return {"ok": True}

    def store_overlay(self, uuid: str, scheme: str = "dark") -> dict:
        """布局的预览图：一张盖在背景上的透明 PNG。"""
        try:
            data = store.overlay(uuid, "light" if scheme == "light" else "dark")
        except LayoutError:
            data = None
        return {"src": images.data_uri("image/png", data)} if data else {}

    # ---- 修改记录 ----

    def history(self, path: str | None = None) -> list[dict]:
        return history.records(card.key(path) if path else None)

    def undo(self, path: str, record_id: str, force: bool = False) -> dict:
        """撤销一次修改。卡上的文件在那之后又被改过时先返回 {"changed": [...]}，页面问过用户再带 force 调一次。"""
        reason = card.check_target(path)
        if reason:
            return {"error": reason}
        if not self._lock.acquire(blocking=False):
            return {"error": "正在写入，请稍等"}
        info = card.info(path)
        try:
            changed = history.changed_since(path, record_id)
            if changed and not force:
                return {"changed": changed}
            record = screens.undo(path, info, record_id)
        except KeyError:
            return {"error": "这条修改记录已经不在了"}
        except Exception as exc:
            return {"error": api.report(exc, "撤销修改")}
        finally:
            self._lock.release()
        api.oplog_add(TOOL_NAME, f"撤销：{record['title']}", info["letter"])
        return {"ok": True, "record": record}

    def forget(self, record_id: str) -> dict:
        history.forget(record_id)
        return {"ok": True}
