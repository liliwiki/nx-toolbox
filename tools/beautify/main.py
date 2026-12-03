"""美化工具：页面能调用的接口。

这里只做三件事：检查参数、调用 core 里的模块、把结果整理成页面要的样子。
图片的裁剪和缩放在页面的 canvas 里做，交到这里的已经是目标大小的像素（或 JPEG）。
"""

from __future__ import annotations

import threading

from core import card, history, screens
from core.screens import ScreenError
from nxsdk import api
from nxsdk.api import BaseApi

TOOL_ID = "beautify"
TOOL_NAME = "美化"
DEFAULTS = {"author": ""}


class Api(BaseApi):
    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self._lock = threading.Lock()           # 同一时间只写一样东西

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
