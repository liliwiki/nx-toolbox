"""布局商店的数据：从下载站读 Themezer 的布局包，存在本地，之后没网也能用。

下载站的 toolbox/themezer-layouts.zip 由网站的更新表每天从 GitHub 的 ThemezerNX/Layouts 仓库同步（国内连不上 GitHub）。
本地存在 %LOCALAPPDATA%\\NXToolbox\\v2\\beautify\\layouts\\：
    themezer-layouts.zip   布局包
    source.json            它在下载站上的大小、修改时间、ETag，以及上次检查的时间
打开商店时先用本地的；隔一段时间问一下下载站（只要文件头），变了才重新下载。
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
import zipfile

from nxsdk import api
from core import layouts
from core.layouts import Catalog, LayoutError

URL = "https://download.liliwiki.com/toolbox/themezer-layouts.zip"
USER_AGENT = "NXToolbox/2.0"
DIR = api.DATA_DIR / "beautify" / "layouts"
ZIP = DIR / "themezer-layouts.zip"
META = DIR / "source.json"
CHECK_EVERY = 6 * 3600          # 6 小时内检查过就不再问下载站
HEAD_TIMEOUT = 8
BLOCK = 256 * 1024
MAX_SIZE = 200 * 1024 * 1024    # 布局包现在 20 MB 左右，太大的肯定不对

_cache: tuple | None = None     # (文件的修改时间和大小, Catalog)


def _meta() -> dict:
    try:
        data = json.loads(META.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_meta(data: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    META.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _identity(headers) -> dict:
    return {"size": int(headers.get("Content-Length") or 0), "modified": headers.get("Last-Modified") or "",
            "etag": headers.get("ETag") or ""}


def _same(a: dict, b: dict) -> bool:
    if a.get("etag") and b.get("etag"):
        return a["etag"] == b["etag"]
    return a.get("size") == b.get("size") and a.get("modified") == b.get("modified")


_NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ssl.SSLError, ConnectionError)


def _network_error(exc: BaseException) -> OSError:
    """连不上、超时、断线换成这个工具自己的说法：通用的说法会让人去设置里改下载地址，这里没有这个设置。"""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ssl.SSLError):
        return OSError("和下载站的安全连接没建立起来。请检查电脑的日期和时间是否正确，或者换个网络再试")
    if isinstance(reason, TimeoutError):
        return OSError("连接下载站超时，请检查网络后重试")
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError)):
        return OSError("和下载站的连接断开了，请检查网络后重试")
    if isinstance(reason, socket.gaierror):
        return OSError("找不到下载站，请检查网络后重试")
    return OSError("连不上下载站，请检查网络后重试")


def _open(req: urllib.request.Request, timeout: float):
    """连下载站。出错时换成这个工具自己的说法。"""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 404:
            raise OSError("下载站上暂时没有布局包，请过段时间再试") from None
        raise OSError(f"下载站出了问题（{exc.code}），请过一会儿再试") from None
    except _NETWORK_ERRORS as exc:
        raise _network_error(exc) from exc


def state() -> dict:
    """本地有没有布局包、是什么时候的。"""
    meta = _meta()
    have = ZIP.is_file()
    return {"have": have, "fetched": meta.get("fetched") if have else None,
            "due": not have or time.time() - float(meta.get("checked") or 0) > CHECK_EVERY}


def check() -> bool:
    """问一下下载站：布局包变了没有（本地没有也算变了）。联不上网抛 OSError。"""
    req = urllib.request.Request(URL, method="HEAD", headers={"User-Agent": USER_AGENT})
    with _open(req, HEAD_TIMEOUT) as resp:
        remote = _identity(resp.headers)
    meta = _meta()
    newer = not ZIP.is_file() or not _same(meta.get("remote") or {}, remote)
    if not newer:
        _save_meta({**meta, "checked": time.time()})
    return newer


def download(progress, check_cancel) -> None:
    """下载布局包：先存成临时文件，确认读得懂再换上去。progress(已下载, 总大小)。"""
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = ZIP.with_name(ZIP.name + ".part")
    req = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    try:
        with _open(req, 60) as resp, open(tmp, "wb") as out:
            remote = _identity(resp.headers)
            total, done = remote["size"], 0
            while True:
                check_cancel()
                try:
                    block = resp.read(BLOCK)
                except _NETWORK_ERRORS as exc:
                    raise _network_error(exc) from exc
                if not block:
                    break
                done += len(block)
                if done > MAX_SIZE:
                    raise OSError("布局包大得不正常，已停止下载")
                out.write(block)
                progress(done, total)
        if total and done != total:
            raise OSError(f"下载不完整（{done / 1048576:.1f} / {total / 1048576:.1f} MB），请检查网络后重试")
        layouts.read(str(tmp))                      # 读不懂就不换
        os.replace(tmp, ZIP)
    finally:
        if tmp.exists():
            tmp.unlink()
    _save_meta({"remote": remote, "fetched": time.strftime("%Y-%m-%d %H:%M"), "checked": time.time()})


def catalog() -> Catalog:
    """读本地的布局包，读过的记住，文件没变就不再读。"""
    global _cache
    try:
        st = ZIP.stat()
    except OSError:
        raise LayoutError("还没有下载布局") from None
    stamp = (st.st_mtime_ns, st.st_size)
    if _cache is None or _cache[0] != stamp:
        _cache = (stamp, layouts.read(str(ZIP)))
    return _cache[1]


def overlay(uuid: str, scheme: str) -> bytes | None:
    layout = catalog().layouts.get(uuid)
    if layout is None:
        return None
    try:
        return layouts.overlay(str(ZIP), layout, scheme)
    except (OSError, zipfile.BadZipFile):
        return None
