"""NS 工具箱宿主：同一个程序，按参数启动成启动器或某个工具。

    NXToolbox.exe                 启动器
    NXToolbox.exe run <工具id>    某个工具，独立进程、独立窗口
    python host.py dev <工具id>   开发用：在浏览器里跑这个工具的页面（launcher 表示启动器）
"""

from __future__ import annotations

import time

T0 = time.perf_counter()

import argparse
import ctypes
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)


class _NullStream(io.TextIOBase):
    """什么都不写的输出流。不用 os.devnull：有些电脑的 NUL 设备被禁用了，打开 'nul' 会直接报错。"""

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        return len(s)


# 打包成无控制台程序后 stdout/stderr 是 None，pywebview 会自己去打开 os.devnull 补上，
# NUL 坏掉的电脑上就会在 import webview 时崩。这里先补好，它就不会再去碰 'nul'
if sys.stdout is None:
    sys.stdout = _NullStream()
if sys.stderr is None:
    sys.stderr = _NullStream()
SOURCE_DIR = Path(__file__).resolve().parent
HOME = Path(sys.executable).parent if FROZEN else SOURCE_DIR      # 安装文件夹：NXToolbox.exe 所在的位置
BASE = Path(getattr(sys, "_MEIPASS", SOURCE_DIR))                 # 界面、工具、app.json 所在的位置（打包后是 _internal）
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from nxhost import install, update, window
from nxhost.detect import PROGRAMS, detect
from nxsdk import api as sdk
from nxsdk import license, net, tidy
from nxsdk.api import BaseApi, Context
from nxsdk.eta import Eta, Part

VERSION = install.read_version(BASE).get("version", "0.0.0")
TOOLS_DIR = BASE / "tools"
SW_SHOWNORMAL = 1
ERROR_ACCESS_DENIED = 5
DEV_PORT = 8770
LAUNCHER_SIZE, TOOL_SIZE = (800, 700), (1060, 780)
MIN_WIDTH, MIN_HEIGHT = 560, 420        # 页面在这么小的窗口里也能用（导航只留图标）


def host_cmd(*args: str) -> list[str]:
    if FROZEN:
        return [sys.executable, *args]
    return [sys.executable, str(BASE / "host.py"), *args]


def read_tools() -> list[dict]:
    tools = []
    for manifest in sorted(TOOLS_DIR.glob("*/tool.json")):
        try:
            tool = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        tool["id"] = manifest.parent.name
        tool["dir"] = str((manifest.parent / tool.get("code", ".")).resolve())
        tool["ready"] = (Path(tool["dir"]) / "main.py").is_file()
        try:
            tool["icon"] = json.loads((manifest.parent / "icon.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            tool["icon"] = None
        tools.append(tool)
    # 做好的在前；还没做好的（首页显示成"敬请期待"）始终排在最后，不夹在做好的中间
    return sorted(tools, key=lambda t: (not t["ready"], t.get("order", 99)))


# 页面里引用的同一文件夹下的样式和脚本：<link rel="stylesheet" href="web/x.css">、<script src="web/x.js"></script>
_LOCAL_REF = re.compile(r'<link rel="stylesheet" href="([^":]+)">|<script src="([^":]+)"></script>')


def render_page(page: Path) -> str:
    """把共用的样式和脚本塞进页面，工具页面不用关心它们放在哪。
    页面是以字符串交给 WebView 的，没有所在的文件夹，所以页面自己拆出去的样式和脚本也要直接嵌进来。"""
    def inline(match: re.Match) -> str:
        css, js = match.groups()
        path = (page.parent / (css or js)).resolve()
        if page.parent.resolve() not in path.parents:
            return match.group(0)
        tag = "style" if css else "script"
        # 内容里出现结束标签会把这一段提前截断；JS 字符串里写成 <\/script> 意思不变
        text = re.sub(f"</({tag})", r"<\\/\1", path.read_text(encoding="utf-8"), flags=re.IGNORECASE)
        return f"<{tag}>{text}</{tag}>"

    html = _LOCAL_REF.sub(inline, page.read_text(encoding="utf-8"))
    for mark, name in (("/*BASE_CSS*/", "base.css"), ("/*BASE_JS*/", "base.js")):
        html = html.replace(mark, (BASE / "ui" / name).read_text(encoding="utf-8"))
    icon = page.parent / "icon.json"
    if icon.exists():                     # 页头右边的图标，和首页用的是同一份
        text = json.dumps(json.loads(icon.read_text(encoding="utf-8")), ensure_ascii=False)
        html = html.replace("null/*TOOL_ICON*/", text.replace("</", "<\\/"))
    return html


def _folder_mb(path: Path) -> float:
    total = 0
    for folder, _, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(folder, name))
            except OSError:
                pass
    return round(total / 1048576, 1)


def _entry_mb(tool_id: str, entry: dict) -> float:
    """tool.json 里声明的一处占了多少。setting：用户改过位置的话以这一项设置为准；没有 path 的默认在桌面；glob：只算这样命名的。"""
    moved = sdk.load_settings().get(tool_id, {}).get(entry.get("setting", ""))
    folder = Path(moved) if moved else sdk.LEGACY_DIR / entry["path"] if "path" in entry else Path(os.environ.get("USERPROFILE") or Path.home()) / "Desktop"
    try:
        return round(sum(_folder_mb(found) for found in folder.glob(entry["glob"])), 1) if "glob" in entry else _folder_mb(folder)
    except OSError:
        return 0.0


class LauncherApi(BaseApi):
    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        self._update_info: dict | None = None
        self._update = {"state": "idle", "frac": 0.0, "detail": "", "error": ""}
        self._installer: Path | None = None
        self._installing = False

    def _tidy(self) -> None:
        if not self._installing:                # 正在装的那份，装完打开时再删
            update.cleanup()

    # ---- 在线更新 ----

    def check_update(self) -> dict:
        try:
            self._update_info = update.check(VERSION)
        except Exception as exc:
            return {"error": f"检查不了更新：{sdk.report(exc, '检查更新')}"}
        return {k: self._update_info[k] for k in ("current", "latest", "newer", "notes", "date", "size",
                                                  "headline", "highlights", "footer", "link")}

    def open_update_notes(self) -> dict:
        """在浏览器里打开这次更新的完整说明（发布页）。只打开清单里给的 https 地址。"""
        link = (self._update_info or {}).get("link", "")
        if not link.startswith("https://"):
            return {"error": "没有完整说明的链接"}
        import webbrowser
        webbrowser.open(link)
        return {"ok": True}

    def start_update(self) -> dict:
        """后台下载新版，页面用 update_progress 跟进。"""
        if not FROZEN:
            return {"error": "源码方式运行时不能更新"}
        if self._update_info is None or not self._update_info["newer"]:
            return {"error": "没有可用的更新"}
        if self._update["state"] == "downloading":
            return {"ok": True}
        self._update = {"state": "downloading", "frac": 0.0, "detail": "", "error": ""}
        info, step = self._update_info, "下载新版"
        self._update_eta = Eta([step])
        self._update_eta.plan(step, [Part("download", info["size"] or 0)])

        def work() -> None:
            try:
                meter = net.Meter()

                def progress(done: int, total: int) -> None:
                    self._update.update(frac=done / total if total else 0.0, detail=meter.text(done, total, left=False))
                    self._update_eta.plan(step, [Part("download", total)] if total else None)
                self._installer = update.download(info, progress)
                self._update_eta.remember()
                self._update.update(state="ready", frac=1.0)
            except Exception as exc:
                self._update.update(state="error", error=sdk.report(exc, "下载新版"))

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def update_progress(self) -> dict:
        state = dict(self._update)
        return {**state, "eta": self._update_eta.look(0, state["frac"]) if state["state"] == "downloading" else None}

    def apply_update(self) -> dict:
        """关掉自己，让新版来替换文件。别的工具窗口还开着就先不动。"""
        if self._update["state"] != "ready" or self._installer is None:
            return {"error": "更新还没有准备好"}
        if install.running_from(HOME):
            return {"error": "还有工具窗口开着。请先把它们关掉，再点一次。"}
        update.launch_installer(self._installer, HOME)
        self._installing = True
        if self._window is not None:
            threading.Timer(0.2, self._window.destroy).start()
        return {"ok": True}

    # ---- 激活 ----

    @staticmethod
    def _licensed(work, *args) -> dict:
        """激活相关的操作：被拒绝时把原因和服务器给的补充（比如已经绑定的电脑）交给页面。"""
        try:
            return work(*args)
        except license.LicenseError as exc:
            return {**exc.data, "error": str(exc), "reason": exc.reason}
        except OSError as exc:
            return {"error": sdk.report(exc, "激活")}

    def license(self) -> dict:
        return self._licensed(license.state)

    def license_refresh(self) -> dict:
        return self._licensed(license.refresh)

    def activate(self, code: str, replace: str | None = None) -> dict:
        return self._licensed(license.activate, code, replace)

    def shop(self) -> dict:
        return self._licensed(license.shop)

    def order(self, item: str) -> dict:
        return self._licensed(license.order, item)

    def claim(self, no: str) -> dict:
        return self._licensed(license.claim, no)

    def order_state(self, no: str) -> dict:
        return self._licensed(license.order_state, no)

    # ---- 首页 ----

    def home(self) -> dict:
        hidden = set(sdk.load_settings().get("hidden_tools", []))
        return {"version": VERSION, "tools": [{**t, "hidden": t["id"] in hidden} for t in read_tools()],
                "logs": len(sdk.oplog_list())}

    def launch(self, tool_id: str) -> dict:
        tool = next((t for t in read_tools() if t["id"] == tool_id), None)
        if tool is None or not tool["ready"]:
            return {"ok": False, "error": "这个工具还没有做好"}
        cmd = host_cmd("run", tool_id, "--t0", repr(time.time()))
        if tool.get("admin") and not sdk.is_admin():
            # 只给这一个工具提权，启动器自己保持普通权限
            code = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", cmd[0], subprocess.list2cmdline(cmd[1:]), str(HOME), SW_SHOWNORMAL)
            if code <= 32:
                denied = code == ERROR_ACCESS_DENIED
                return {"ok": False, "error": "没有获得管理员权限" if denied else f"启动失败（{code}）"}
            return {"ok": True, "elevated": True}
        subprocess.Popen(cmd, cwd=HOME)
        return {"ok": True, "elevated": False}

    def is_ready(self, tool_id: str, since: float) -> bool:
        return sdk.ready_since(tool_id, since)

    def set_tool_hidden(self, tool_id: str, hidden: bool) -> dict:
        current = set(sdk.load_settings().get("hidden_tools", []))
        current.add(tool_id) if hidden else current.discard(tool_id)
        sdk.save_setting("hidden_tools", sorted(current))
        return self.home()

    def programs(self) -> list[dict]:
        tools = [t for t in read_tools() if t["ready"]]
        return [{"id": pid, "name": spec["name"],
                 "used_by": [t["name"] for t in tools if pid in t.get("programs", [])]}
                for pid, spec in PROGRAMS.items()
                if any(pid in t.get("programs", []) for t in tools)]

    def detect(self, program_id: str, deep: bool = False) -> dict:
        start = time.perf_counter()
        result = detect(program_id, deep=deep)
        result["ms"] = round((time.perf_counter() - start) * 1000)
        return result

    def storage(self) -> dict:
        """各个工具占了多少空间。占用的位置由工具在 tool.json 的 storage 里自己声明。"""
        items = [{"tool": tool["name"], "name": entry["name"], "where": entry.get("where", ""), "mb": _entry_mb(tool["id"], entry)}
                 for tool in read_tools() if tool["ready"] for entry in tool.get("storage", [])]
        return {"items": items, "data_dir": str(sdk.DATA_DIR)}

    # ---- 关掉工具后保留什么 ----

    def keeps(self) -> list[dict]:
        """每个工具一组：哪些可以设成保留、现在开着没有、占了多少。工具在 tool.json 的 keep 里自己声明。"""
        return [{"id": tool["id"], "name": tool["name"], "icon": tool["icon"],
                 "items": [{"key": entry["key"], "name": entry["name"], "note": entry.get("note", ""), "on": tidy.kept(tool["id"], entry["key"]),
                            "mb": _entry_mb(tool["id"], entry)} for entry in tool["keep"]]}
                for tool in read_tools() if tool["ready"] and tool.get("keep")]

    def set_keep(self, tool_id: str, key: str, on: bool) -> dict:
        tool = next((t for t in read_tools() if t["id"] == tool_id), None)
        if tool is None or key not in [entry["key"] for entry in tool.get("keep", [])]:
            return {"error": "没有这个设置"}
        tidy.set_kept(tool_id, key, bool(on))
        return {"ok": True}

    def logs(self) -> list[dict]:
        return sdk.oplog_list()

    def clear_logs(self) -> list[dict]:
        sdk.oplog_clear()
        return []


def load_tool_api(tool: dict, ctx: Context) -> BaseApi:
    """工具代码放在程序外面的 tools 文件夹里，运行时再加载。"""
    sys.path.insert(0, tool["dir"])
    spec = importlib.util.spec_from_file_location(f"nxtool_{tool['id']}", Path(tool["dir"]) / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Api(ctx)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cmd", nargs="?", default="launcher", choices=["launcher", "run", "dev"])
    parser.add_argument("tool", nargs="?")
    parser.add_argument("--t0", type=float, help="启动器点下按钮的时刻，用来量启动耗时")
    parser.add_argument("--selftest", help="窗口就绪后把耗时写进这个文件并退出")
    parser.add_argument("--port", type=int, default=DEV_PORT)
    args = parser.parse_args()
    sdk.setup_log()
    if FROZEN:
        install.mark_running()

    ctx = Context(base=BASE, frozen=FROZEN, process_t0=T0, click_t0=args.t0, selftest=args.selftest)
    if args.tool and args.tool != "launcher":
        tool = next((t for t in read_tools() if t["id"] == args.tool and t["ready"]), None)
        if tool is None:
            sys.exit(f"没有这个工具：{args.tool}")
        ctx.tool = tool
        api = load_tool_api(tool, ctx)
        title, page, size = tool["name"], Path(tool["dir"]) / "index.html", tuple(tool.get("window", TOOL_SIZE))
    else:
        if args.cmd == "launcher" and FROZEN:
            update.cleanup()
        api = LauncherApi(ctx)
        title, page, size = "NS 工具箱", BASE / "launcher" / "index.html", LAUNCHER_SIZE

    if args.cmd == "dev":
        if FROZEN:
            sys.exit("dev 只能在源码方式下用")
        from nxhost.devserver import serve
        serve(api, render_page(page), args.port)
        return

    if not window.ensure_webview2():                    # 没有它界面就是一片白，先引导装上
        sys.exit(1)
    ctx.webview2 = window.webview2_version()
    import webview

    dark = sdk.load_settings().get("theme") == "dark"
    # 屏幕小或缩放大时缩小窗口，放在鼠标所在的屏幕中间
    view = webview.create_window(
        title, html=render_page(page), js_api=api, **window.place(size, (min(MIN_WIDTH, size[0]), MIN_HEIGHT)),
        background_color="#000000" if dark else "#f5f5f7")
    api._window = view
    opened = tidy.Window(args.tool or "launcher", api._tidy)
    try:
        webview.start(gui="edgechromium", storage_path=str(opened.web))
    finally:
        api._shutdown()
        opened.close(api._busy())


if __name__ == "__main__":
    main()
