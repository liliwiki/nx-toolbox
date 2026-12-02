"""固件列表：本地的和在线的。放进存储卡在 core/run.py。

本地固件（FIRMWARE_DIR）是用户自己添加的和旧版下载的，一直留着，用户自己管理。
在线固件下载到缓存（core/source.py）：装成功了删，没装好留着重试用，关窗口删。"""

from __future__ import annotations

import os
import re
import shutil
import urllib.parse
import urllib.request

from core import source
from nxhost import shared

FIRMWARE_DIR = shared.LEGACY_DIR / "固件"      # 沿用旧版的位置，之前下载的固件还能用
ONLINE_URL = "https://download.liliwiki.com/firmware/ns/"


def version_of(name: str) -> str | None:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", name)
    return match.group(0) if match else None


def _sort_key(item: dict):
    return tuple(int(x) for x in (item["version"] or "0.0.0").split("."))


def local() -> list[dict]:
    FIRMWARE_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for path in FIRMWARE_DIR.rglob("*"):
        if path.is_file() and path.suffix.lower() in source.ARCHIVE_EXTS:
            items.append({"name": path.stem, "path": str(path), "mb": round(path.stat().st_size / 1048576),
                          "version": version_of(path.name)})
    return sorted(items, key=_sort_key, reverse=True)


def total_mb() -> int:
    return sum(i["mb"] for i in local())


def online() -> list[dict]:
    req = urllib.request.Request(ONLINE_URL, headers={"User-Agent": "Mozilla/5.0 NXToolbox/2.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read().decode("utf-8", "replace")
    items = []
    for href in dict.fromkeys(re.findall(r'href="([^"]+\.(?:zip|7z|rar))"', html, re.IGNORECASE)):
        if href.startswith(".."):
            continue
        url = urllib.parse.urljoin(ONLINE_URL, href)
        name = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        items.append({"name": os.path.splitext(name)[0], "url": url, "file": name, "version": version_of(name)})
    return sorted(items, key=_sort_key, reverse=True)


def add_local(path: str) -> str:
    FIRMWARE_DIR.mkdir(parents=True, exist_ok=True)
    dest = FIRMWARE_DIR / os.path.basename(path)
    shutil.copyfile(path, dest)
    return str(dest)


def delete_local(path: str) -> None:
    full = os.path.abspath(path)
    if os.path.commonpath([full, str(FIRMWARE_DIR)]) != str(FIRMWARE_DIR):
        raise OSError("只能删除固件文件夹里的文件")
    os.remove(full)


def cached(item: dict) -> str | None:
    """这个在线固件之前下载过（上次没装好），服务器上也没换，就直接用。问不到服务器也直接用。"""
    url = item.get("url")
    if not url or not source.has(url):
        return None
    return source.lookup(url, source.remote_identity(url))


def downloaded(item: dict) -> bool:
    """列表上标"已下载"用，不联网。"""
    return bool(item.get("url")) and source.lookup(item["url"]) is not None
