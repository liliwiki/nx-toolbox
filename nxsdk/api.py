"""工具用的公共接口：页面接口基类、后台任务、给用户看的报错和日志、设置和操作记录。

工具只能引用 nxsdk（这里和 cards.py），不能引用 nxhost（工具箱自己的启动、安装、更新），也不能引用别的工具。
工具箱也用这里的东西，但这里不引用工具箱。
"""

from __future__ import annotations

import ctypes
import errno
import http.client
import json
import logging
import os
import platform
import socket
import ssl
import threading
import time
import urllib.error
import zipfile
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

from nxsdk.eta import Eta, Part


# ======== 设置、操作记录、权限（跨进程共用的文件） ========

LEGACY_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "NXToolbox"
DATA_DIR = LEGACY_DIR / "v2"
SETTINGS_FILE = DATA_DIR / "settings.json"
OPLOG_FILE = DATA_DIR / "oplog.json"
OPLOG_LIMIT = 200


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data) -> None:
    """启动器和提权后的工具都会写这些文件，先写临时文件再替换。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_settings() -> dict:
    return _read_json(SETTINGS_FILE, {})


def save_setting(key: str, value) -> dict:
    settings = load_settings()
    settings[key] = value
    _write_json(SETTINGS_FILE, settings)
    return settings


def tool_settings(tool_id: str, defaults: dict) -> dict:
    """每个工具自己的设置放在以工具 id 命名的那一节里。"""
    return {**defaults, **load_settings().get(tool_id, {})}


def update_tool_settings(tool_id: str, defaults: dict, patch: dict) -> dict:
    merged = {**tool_settings(tool_id, defaults), **patch}
    save_setting(tool_id, merged)
    return merged


def oplog_add(tool: str, title: str, detail: str = "", ok: bool = True) -> None:
    records = _read_json(OPLOG_FILE, [])
    records.append({"time": time.strftime("%Y-%m-%d %H:%M"), "tool": tool, "title": title, "detail": detail, "ok": ok})
    _write_json(OPLOG_FILE, records[-OPLOG_LIMIT:])


def oplog_list(limit: int = 100) -> list[dict]:
    return list(reversed(_read_json(OPLOG_FILE, [])[-limit:]))


def oplog_clear() -> None:
    _write_json(OPLOG_FILE, [])


def mark_ready(tool_id: str) -> None:
    """工具窗口就绪时留个记号，启动器据此知道可以收起"正在打开"的动画。"""
    _write_json(DATA_DIR / "run" / f"{tool_id}.json", {"time": time.time()})


def ready_since(tool_id: str, since: float) -> bool:
    return _read_json(DATA_DIR / "run" / f"{tool_id}.json", {}).get("time", 0) >= since


# ======== 给用户看的报错，以及记录原始报错的日志 ========
#
# 系统和网络的报错（比如 `<urlopen error [WinError 10061] 由于目标计算机积极拒绝，无法连接。>`）
# 普通用户看不懂，explain() 把它们换成说得出原因、知道该怎么办的话；原始报错和调用栈写进日志文件，排查问题时看。
# 工具自己写的报错本来就是给用户看的，原样保留。

LOG_FILE = DATA_DIR / "logs" / "error.log"
LOG_MAX_BYTES, LOG_BACKUPS = 512 * 1024, 2

NETWORK = "请检查网络，或者到设置里看看下载地址对不对"
# Windows 的错误号：设备没准备好、设备已断开、网络名不可用……，换包时多半是卡被拔了或者读卡器松了
WIN_CARD_GONE = {21, 55, 433, 1167}
WIN_DISK_FULL = {39, 112}
WIN_IN_USE = {32, 33}

# 没调用 setup_log（比如跑测试）时不往控制台打调用栈；调用了就照常传到日志文件
logging.getLogger("nxtoolbox").addHandler(logging.NullHandler())


def setup_log() -> None:
    """把日志写进 %LOCALAPPDATA%\\NXToolbox\\v2\\logs\\error.log，只记警告和错误，文件大了自动换一个。"""
    root = logging.getLogger()
    if any(getattr(h, "_nxtoolbox", False) for h in root.handlers):
        return
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_FILE, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    except OSError:
        return
    handler._nxtoolbox = True
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(asctime)s %(process)d %(name)s %(levelname)s %(message)s"))
    root.addHandler(handler)
    if root.level > logging.WARNING or root.level == logging.NOTSET:
        root.setLevel(logging.WARNING)


def _network(reason) -> str:
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "连接服务器超时。" + NETWORK
    if isinstance(reason, socket.gaierror):
        return "找不到服务器。" + NETWORK
    if isinstance(reason, ssl.SSLError):
        return "和服务器的安全连接没建立起来。请检查电脑的日期和时间是否正确，或者换个网络再试"
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError)):
        return "网络连接断开了，请检查网络后重试"
    return "连不上服务器。" + NETWORK


def explain(exc: BaseException) -> str:
    """把一个报错换成给用户看的一句话。"""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 404:
            return "服务器上没有这个文件（404）。请到设置里看看下载地址对不对"
        if exc.code in (401, 403):
            return f"服务器不让下载这个文件（{exc.code}）。请到设置里看看下载地址对不对"
        if exc.code >= 500:
            return f"服务器出了问题（{exc.code}），请过一会儿再试"
        return f"服务器返回了错误（{exc.code}），请过一会儿再试"
    if isinstance(exc, urllib.error.URLError):
        return _network(exc.reason)
    if isinstance(exc, (TimeoutError, socket.timeout, socket.gaierror, ssl.SSLError, ConnectionError)):
        return _network(exc)
    if isinstance(exc, http.client.IncompleteRead):
        return "下载到一半网络断开了，请检查网络后重试"
    if isinstance(exc, ValueError) and "unknown url type" in str(exc).lower():
        return "下载地址不对，要以 http:// 或 https:// 开头。请到设置里改一下"
    if isinstance(exc, zipfile.BadZipFile):
        return "压缩包已损坏或者不完整，请重新下载或者换一个压缩包"
    if isinstance(exc, OSError):
        return _os(exc)
    return str(exc) or type(exc).__name__


def _os(exc: OSError) -> str:
    win = getattr(exc, "winerror", None)
    name = exc.filename or ""
    where = f"：{name}" if name else ""
    if exc.errno is None and win is None:
        return str(exc) or type(exc).__name__          # 工具自己写的报错
    if win in WIN_CARD_GONE or exc.errno in (errno.ENODEV, errno.ENXIO, errno.EIO):
        return "读写存储卡时出错，卡可能被拔出了或者读卡器没插好。请重新插好再试"
    if win in WIN_DISK_FULL or exc.errno == errno.ENOSPC:
        return f"空间不够了{where}。请清出一些空间再试"
    if win in WIN_IN_USE:
        return f"文件正被别的程序占用{where}。请关掉打开着它的程序再试"
    if isinstance(exc, PermissionError):
        return (f"没有权限写入{where}。文件可能正被别的程序占用，"
                "或者存储卡是只读的（看看读卡器或卡套侧面的写保护开关）")
    if isinstance(exc, FileNotFoundError):
        if not name:          # 没有文件名的多半是要启动的程序（比如自带的 7z.exe）不见了
            return ("找不到要运行的程序文件，多半是被杀毒软件删掉了。请把 NS 工具箱的文件夹加入杀毒软件的信任，"
                    "然后重新安装，或者改用免安装版")
        return f"找不到文件{where}"
    if isinstance(exc, IsADirectoryError):
        return f"这里有一个同名的文件夹，没法写成文件{where}"
    if isinstance(exc, NotADirectoryError):
        return f"这里有一个同名的文件，没法建成文件夹{where}"
    reason = exc.strerror or str(exc)
    return f"读写文件时出错{where}（{reason}）"


def report(exc: BaseException, what: str = "") -> str:
    """记下原始报错（带调用栈）并返回给用户看的话。在 except 里调用。"""
    logging.getLogger("nxtoolbox").error("%s%s", f"{what}：" if what else "", repr(exc), exc_info=exc)
    return explain(exc)


# ======== 后台任务：在线程里跑，页面定时来问进度 ========

class Cancelled(Exception):
    """用户停止了任务。任务代码在 Job.check() 里收到它，不用自己处理。"""


ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001


def keep_awake(on: bool) -> None:
    """不让电脑在这个线程干活的时候睡眠（屏幕照常可以关）。换卡、换包一跑就是很久，睡眠会让读卡器断电。
    只对调用它的线程有效，干完要再调一次 keep_awake(False)。"""
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except (AttributeError, OSError):
        pass


class Job:
    def __init__(self, title: str, steps: list[str]) -> None:
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._eta = Eta(steps)
        self._state = {"title": title, "steps": steps, "step": 0, "frac": 0.0, "detail": "", "path": "", "item": "", "notes": [""] * len(steps),
                       "running": True, "danger": False, "cancelled": False, "error": None, "result": None}

    def start(self, work) -> "Job":
        threading.Thread(target=self._run, args=(work,), daemon=True).start()
        return self

    def _run(self, work) -> None:
        keep_awake(True)                       # 任务进行时电脑不睡眠，结束后恢复
        try:
            result = work(self)
            self._close_step()
            self._update(result=result, frac=1.0)
        except Cancelled:
            self._update(cancelled=True)
        except Exception as exc:  # 任何失败都要让页面知道，不能让线程悄悄死掉
            # 原始报错写进日志，页面上显示看得懂的话
            self._update(error=report(exc, f"任务失败：{self._state['title']}"))
        finally:
            keep_awake(False)
            self._eta.remember()
            self._update(running=False)

    def _update(self, **changes) -> None:
        with self._lock:
            self._state.update(changes)

    def snapshot(self) -> dict:
        """现在的状态。进行中的带上 eta：还要多久，和页面上怎么说（见 nxsdk/eta.py）。"""
        with self._lock:
            state = dict(self._state)
            state["eta"] = self._eta.look(state["step"], state["frac"], not self._resume.is_set()) if state["running"] else None
            return state

    # ---- 任务代码调用 ----

    def plan(self, step: str, parts: list[Part] | None) -> None:
        """这一步要做多少事，用来估剩余时间（见 nxsdk/eta.py）。任务开始时把每一步都说一遍，知道得更准了再说一次。"""
        self._eta.plan(step, parts)

    def _close_step(self) -> None:
        """当前这一步做完了：没写过结果的话，把它最后的数量留下来，页面上显示在这一步旁边。"""
        with self._lock:
            state = self._state
            if state["step"] < len(state["notes"]) and not state["notes"][state["step"]]:
                state["notes"][state["step"]] = state["detail"]

    def note(self, text: str) -> None:
        """给当前这一步写一句做完之后的结果，比如"18,234 个文件，61.00 GB"。"""
        with self._lock:
            self._state["notes"][self._state["step"]] = text

    def step(self, name: str, danger: bool | None = None) -> None:
        self._close_step()
        changes = {"step": self._state["steps"].index(name), "frac": 0.0, "detail": "", "path": "", "item": ""}
        if danger is not None:
            changes["danger"] = danger
        self._update(**changes)

    def progress(self, frac: float, detail: str = "", path: str = "", item: str = "") -> None:
        """frac 是这一步的进度；detail 是数量（如 1.2 / 3.0 GB）；item 是正在做哪一项；path 是正在处理的东西。"""
        self._update(frac=max(0.0, min(1.0, frac)), detail=detail, path=path, item=item)

    def check(self) -> None:
        """可以安全中断的地方调一下：暂停时在这里等，取消时在这里抛出。"""
        self._resume.wait()
        if self._cancel.is_set():
            raise Cancelled

    # ---- 页面调用 ----

    def pause(self, paused: bool) -> None:
        self._resume.clear() if paused else self._resume.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._resume.set()


# ======== 页面能调用的接口的公共部分：工具的 Api 继承 BaseApi ========

@dataclass
class Context:
    base: Path
    frozen: bool
    process_t0: float
    click_t0: float | None = None
    selftest: str | None = None
    tool: dict | None = None
    webview2: str | None = None      # 宿主查到的 WebView2 版本，页面上显示用


class BaseApi:
    def __init__(self, ctx: Context) -> None:
        # 下划线开头的属性不会暴露给页面
        self._ctx = ctx
        self._window = None

    def ready(self) -> dict:
        """页面加载完第一件事就是调它，顺便量启动耗时。"""
        ctx = self._ctx
        if ctx.tool:
            mark_ready(ctx.tool["id"])
        info = {
            "pid": os.getpid(),
            "admin": is_admin(),
            "frozen": ctx.frozen,
            "python": platform.python_version(),
            "webview2": ctx.webview2,
            "base": str(ctx.base),
            "settings": load_settings(),
            "tool": ctx.tool,
            "since_process_ms": round((time.perf_counter() - ctx.process_t0) * 1000),
            "since_click_ms": round((time.time() - ctx.click_t0) * 1000) if ctx.click_t0 else None,
        }
        if ctx.selftest:
            probe = getattr(self, "probe_stdlib", None)
            if probe:
                info["stdlib"] = probe()
            Path(ctx.selftest).write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            threading.Timer(0.3, self._window.destroy).start()
        return info

    def _shutdown(self) -> None:
        """窗口关掉之后、程序退出之前调一次。任务还在跑的话，在这里让它停下来。"""

    def _busy(self) -> bool:
        return False

    def _tidy(self) -> None:
        """删掉这个工具产生的、以后用不到的文件，用户设成保留的（tidy.kept）除外。
        没做完的、还原要用的、用户自己要的东西不能删。同一个工具的最后一个窗口关掉后调；上次没正常关的话，这次打开前补调。见 nxsdk/tidy.py。"""

    def settings(self) -> dict:
        return load_settings()

    def set_setting(self, key: str, value) -> dict:
        return save_setting(key, value)
