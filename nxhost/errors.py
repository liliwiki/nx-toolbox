"""出错时给用户看的话，以及记录原始报错的日志文件。所有工具共用。

系统和网络的报错（比如 `<urlopen error [WinError 10061] 由于目标计算机积极拒绝，无法连接。>`）
普通用户看不懂，explain() 把它们换成说得出原因、知道该怎么办的话；原始报错和调用栈写进日志文件，排查问题时看。
工具自己写的报错本来就是给用户看的，原样保留。
"""

from __future__ import annotations

import errno
import http.client
import logging
import socket
import ssl
import urllib.error
import zipfile
from logging.handlers import RotatingFileHandler

from nxhost import shared

LOG_FILE = shared.DATA_DIR / "logs" / "error.log"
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

