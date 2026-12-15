"""固件列表：本地的和在线的。放进存储卡在 core/run.py。

本地固件（FIRMWARE_DIR）是用户自己添加的和旧版下载的，一直留着，用户自己管理。
在线固件下载到缓存（core/source.py）：关窗口前再装都不用重新下，关窗口删。"""

from __future__ import annotations

import os
import re
import shutil
import urllib.parse
import zipfile
from pathlib import Path

from core import source
from nxsdk import api, net

FIRMWARE_DIR = api.LEGACY_DIR / "固件"      # 沿用旧版的位置，之前下载的固件还能用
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
    with net.open_url(ONLINE_URL, {"User-Agent": "Mozilla/5.0 NXToolbox/2.0"}, timeout=10) as resp:
        html = resp.read().decode("utf-8", "replace")
    items = []
    for href in dict.fromkeys(re.findall(r'href="([^"]+\.(?:zip|7z|rar))"', html, re.IGNORECASE)):
        if href.startswith(".."):
            continue
        url = urllib.parse.urljoin(ONLINE_URL, href)
        name = urllib.parse.unquote(href.rsplit("/", 1)[-1])
        items.append({"name": os.path.splitext(name)[0], "url": url, "file": name, "version": version_of(name)})
    return sorted(items, key=_sort_key, reverse=True)


def _name_for(archive: str, folder: str, count: int, index: int) -> str:
    """从整合包里拿出来的固件叫什么：文件夹名带版本号就用它（比如 19.0.1），不然用压缩包的名字。"""
    base = folder.rsplit("/", 1)[-1]
    if version_of(base):
        return base
    name = f"{os.path.splitext(os.path.basename(archive))[0]} 固件"
    return f"{name} {index}" if count > 1 else name


def _pack(archive: str, contents: source.Contents, folder: str, dest: Path) -> None:
    """把压缩包里 folder 这套固件单独存成一个 zip。NCA 本来就是加密的，压不小，直接存。"""
    partial = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as out:
            if archive.lower().endswith(".zip"):
                with zipfile.ZipFile(archive) as zin:
                    for name in contents.names:
                        rel = source.firmware_member(name, folder)
                        if rel is not None:
                            with zin.open(name) as src, out.open(rel, "w", force_zip64=True) as dst:
                                shutil.copyfileobj(src, dst, 1024 * 1024)
            else:
                work = source.work_dir()
                try:
                    source.extract(archive, work, lambda *_: None, lambda: None)
                    for name in contents.names:
                        rel = source.firmware_member(name, folder)
                        if rel is not None:
                            out.write(os.path.join(work, name), rel)
                finally:
                    source.remove_work_dir(work)
        os.replace(partial, dest)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def names_in(path: str, contents: source.Contents) -> list[str]:
    """加到本地固件以后会叫什么，和 add_local 一致。"""
    if not contents.package and len(contents.firmware) == 1:
        return [os.path.splitext(os.path.basename(path))[0]]
    return [_name_for(path, folder, len(contents.firmware), index) for index, folder in enumerate(contents.firmware, 1)]


def add_local(path: str, contents: source.Contents) -> list[str]:
    """加到本地固件，返回加进去的文件。整个压缩包就是固件的，原样复制；
    和整合包放在一起的，把固件那部分单独拿出来存成 zip，免得每次装固件都要解压整个包。"""
    FIRMWARE_DIR.mkdir(parents=True, exist_ok=True)
    if not contents.package and len(contents.firmware) == 1:
        dest = FIRMWARE_DIR / os.path.basename(path)
        shutil.copyfile(path, dest)
        return [str(dest)]
    added = []
    for folder, name in zip(contents.firmware, names_in(path, contents)):
        dest = FIRMWARE_DIR / (name + ".zip")
        _pack(path, contents, folder, dest)
        added.append(str(dest))
    return added


def delete_local(path: str) -> None:
    full = os.path.abspath(path)
    if os.path.commonpath([full, str(FIRMWARE_DIR)]) != str(FIRMWARE_DIR):
        raise OSError("只能删除固件文件夹里的文件")
    os.remove(full)


def cached(item: dict) -> str | None:
    """这个在线固件这个窗口里下载过，服务器上也没换，就直接用。问不到服务器也直接用。"""
    url = item.get("url")
    if not url or not source.has(url):
        return None
    return source.lookup(url, source.remote_identity(url))


def downloaded(item: dict) -> bool:
    """列表上标"已下载"用，不联网。"""
    return bool(item.get("url")) and source.lookup(item["url"]) is not None
