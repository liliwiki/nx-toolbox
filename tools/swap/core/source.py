"""压缩包从哪来：读整合包的文件清单、下载（带缓存）、解压。整合包和固件共用。

- 清单：在线的 zip 用 HTTP Range 只取末尾的目录区，几十 KB 就能知道包里有什么，
  这样点"更新"之前就能算出会改动哪些文件。
- 下载缓存：下载好以后先留着，装失败了重试不用再下一遍。
  装成功了马上删（drop）；失败、停止都留着，同一个窗口里重试直接用。
  关窗口时删掉这个窗口的整个缓存文件夹（close）；程序崩溃或被强制结束没来得及删的，下次打开时清掉（sweep）。
  每个窗口一个自己的文件夹，里面放一个一直开着的占用文件。别的窗口还开着时，
  它的占用文件删不掉，sweep 就跳过它，不会把正在用的缓存删了。解压用的临时文件夹也放在这里面，一起清。
"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from nxhost import shared

BIN_7Z = Path(__file__).resolve().parent.parent / "bin" / "7z" / "7z.exe"
USER_AGENT = "NXToolbox/2.0"
RANGE_BLOCK = 256 * 1024
DOWNLOAD_BLOCK = 256 * 1024
ROOT_DIRS = ("atmosphere", "bootloader")
ROOT_FILE = "payload.bin"
FIRMWARE_MIN_NCA = 10
ARCHIVE_EXTS = (".zip", ".7z", ".rar")
CACHE_DIR = shared.DATA_DIR / "swap-cache"
LOCK_NAME = "using.lock"
HEAD_TIMEOUT = 10


@dataclass
class Listing:
    kind: str                      # online / local
    location: str                  # 网址或本地路径
    files: list[str] = field(default_factory=list)   # 相对整合包根目录
    prefix: str = ""               # 压缩包里根目录前面多套的那层文件夹
    size: int = 0                  # 压缩包大小
    remote: dict | None = None     # 在线的：读清单时服务器上这个文件的样子（identity），用来认下载好的包
    ams: str | None = None
    hos: str | None = None
    lists: dict = field(default_factory=lambda: {"white": [], "black": []})

    @property
    def name(self) -> str:
        return "在线最新" if self.kind == "online" else os.path.basename(self.location)


class HttpRangeFile(io.RawIOBase):
    """把一个支持 Range 的网址当成只读文件，zipfile 只会读它需要的那几段。"""

    def __init__(self, url: str, timeout: float = 20) -> None:
        self._url, self._timeout, self._pos, self._blocks = url, timeout, 0, {}
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            self.size = int(resp.headers.get("Content-Length") or 0)
            self.identity = identity(resp.headers)
            if resp.headers.get("Accept-Ranges", "").lower() != "bytes" or not self.size:
                raise OSError("服务器不支持分段读取")

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._pos = offset if whence == io.SEEK_SET else (self._pos + offset if whence == io.SEEK_CUR else self.size + offset)
        return self._pos

    def _block(self, index: int) -> bytes:
        if index not in self._blocks:
            start = index * RANGE_BLOCK
            end = min(start + RANGE_BLOCK, self.size) - 1
            req = urllib.request.Request(self._url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                self._blocks[index] = resp.read()
        return self._blocks[index]

    def read(self, n: int = -1) -> bytes:
        end = self.size if n is None or n < 0 else min(self._pos + n, self.size)
        chunks = []
        while self._pos < end:
            index, offset = divmod(self._pos, RANGE_BLOCK)
            piece = self._block(index)[offset:offset + end - self._pos]
            if not piece:
                break
            chunks.append(piece)
            self._pos += len(piece)
        return b"".join(chunks)


def _find_prefix(names: list[str]) -> str | None:
    """整合包根目录 = 最浅的那个直接包含 atmosphere / bootloader / payload.bin 的文件夹。"""
    best = None
    for name in names:
        parts = name.split("/")
        for index, part in enumerate(parts):
            is_file = index == len(parts) - 1
            if (part.lower() in ROOT_DIRS and not is_file) or (part.lower() == ROOT_FILE and is_file):
                prefix = "".join(p + "/" for p in parts[:index])
                if best is None or len(prefix) < len(best):
                    best = prefix
                break
    return best


def _version_from_package3(header: bytes) -> tuple[str | None, str | None]:
    if len(header) < 0x40 or header[:4] != b"PK31":
        return None, None
    _, hos_micro, hos_minor, hos_major = struct.unpack_from("<BBBB", header, 0x34)
    _, micro, minor, major = struct.unpack_from("<BBBB", header, 0x38)
    return f"{major}.{minor}.{micro}", f"{hos_major}.{hos_minor}.{hos_micro}"


def _listing_from_zip(archive: zipfile.ZipFile, listing: Listing) -> Listing:
    names = [i.filename for i in archive.infolist() if not i.is_dir()]
    prefix = _find_prefix(names)
    if prefix is None:
        raise ValueError("这不是整合包：里面没有 atmosphere、bootloader 或 payload.bin")
    listing.prefix = prefix
    listing.files = [n[len(prefix):] for n in names if n.startswith(prefix)]
    by_lower = {f.lower(): f for f in listing.files}

    def read(rel: str, limit: int = -1) -> bytes:
        actual = by_lower.get(rel)
        if actual is None:
            return b""
        with archive.open(prefix + actual) as member:
            return member.read(limit)

    listing.ams, listing.hos = _version_from_package3(read("atmosphere/package3", 0x40))
    for key in ("white", "black"):
        for rel in (f"atmosphere/{key}list.txt", f"{key}list.txt"):
            text = read(rel).decode("utf-8-sig", "replace")
            listing.lists[key] += [line.strip().strip("/\\") for line in text.splitlines() if line.strip()]
    return listing


def list_online(url: str) -> Listing:
    remote = HttpRangeFile(url)
    with zipfile.ZipFile(remote) as archive:
        return _listing_from_zip(archive, Listing("online", url, size=remote.size, remote=remote.identity))


def _list_7z(path: str) -> list[str]:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    result = subprocess.run([str(BIN_7Z), "l", "-slt", "-ba", path], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120, creationflags=flags)
    if result.returncode != 0:
        raise ValueError("读不了这个压缩包")
    names, current = [], None
    for line in result.stdout.splitlines():
        if line.startswith("Path = "):
            current = line[7:].replace("\\", "/")
        elif line.startswith("Folder = ") and current is not None:
            if line.endswith("-"):
                names.append(current)
            current = None
    return names


def classify(path: str) -> str:
    """本地压缩包是整合包还是固件。返回 package / firmware / unknown。"""
    try:
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                names = [i.filename for i in archive.infolist() if not i.is_dir()]
        else:
            names = _list_7z(path)
    except (OSError, ValueError, zipfile.BadZipFile):
        return "unknown"
    if sum(n.lower().endswith(".nca") for n in names) > FIRMWARE_MIN_NCA:
        return "firmware"
    return "package" if _find_prefix(names) is not None else "unknown"


def list_local(path: str) -> Listing:
    listing = Listing("local", path, size=os.path.getsize(path))
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            return _listing_from_zip(archive, listing)
    names = _list_7z(path)
    prefix = _find_prefix(names)
    if prefix is None:
        raise ValueError("这不是整合包：里面没有 atmosphere、bootloader 或 payload.bin")
    listing.prefix, listing.files = prefix, [n[len(prefix):] for n in names if n.startswith(prefix)]
    return listing


def download(url: str, dest: str, progress, check) -> dict:
    """progress(已下载字节, 总字节)；check() 在需要取消时抛 Cancelled。
    返回服务器上这个文件的样子（identity）。没下完整就抛 OSError。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
        info = identity(resp.headers)
        total = info["size"]
        done = 0
        while True:
            check()
            block = resp.read(DOWNLOAD_BLOCK)
            if not block:
                break
            out.write(block)
            done += len(block)
            progress(done, total)
    if total and done != total:
        raise OSError(f"下载不完整（{done / 1048576:.1f} / {total / 1048576:.1f} MB），请检查网络后重试")
    return info


def extract(archive_path: str, dest: str, progress, check) -> None:
    """progress(已解压个数, 总个数, 当前文件)。"""
    if archive_path.lower().endswith(".zip"):
        with zipfile.ZipFile(archive_path) as archive:
            members = [i for i in archive.infolist() if not i.is_dir()]
            for index, member in enumerate(members, 1):
                check()
                archive.extract(member, dest)
                progress(index, len(members), member.filename)
        return
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    progress(0, 1, os.path.basename(archive_path))
    result = subprocess.run([str(BIN_7Z), "x", archive_path, f"-o{dest}", "-y"], capture_output=True, text=True,
                            errors="replace", creationflags=flags)
    if result.returncode != 0:
        raise OSError(f"解压失败：{(result.stderr or result.stdout).strip()[:200]}")
    progress(1, 1, "")


# ---- 下载缓存 ----

_lock = threading.Lock()
_dir: Path | None = None
_handle = None
_entries: dict[str, dict] = {}       # 网址 → {"path", "size", "etag", "modified"}


def session_dir() -> Path:
    """这个窗口的缓存文件夹，第一次用时建好并占住。"""
    global _dir, _handle
    with _lock:
        if _dir is None:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix="w", dir=CACHE_DIR))
            _handle = open(folder / LOCK_NAME, "w")
            _dir = folder
        return _dir


def sweep() -> None:
    """清掉已经关掉的窗口留下的缓存。打开窗口时调一次。"""
    if not CACHE_DIR.is_dir():
        return
    for folder in CACHE_DIR.iterdir():
        if folder == _dir:
            continue
        if folder.is_dir():
            try:
                (folder / LOCK_NAME).unlink(missing_ok=True)   # 删不掉说明那个窗口还开着
            except OSError:
                continue
            shutil.rmtree(folder, ignore_errors=True)
        else:
            try:
                folder.unlink()
            except OSError:
                pass


def close() -> None:
    """关窗口：删掉这个窗口的全部缓存。"""
    global _dir, _handle
    with _lock:
        _entries.clear()
        if _handle is not None:
            _handle.close()
            _handle = None
        if _dir is not None:
            shutil.rmtree(_dir, ignore_errors=True)
            _dir = None


def work_dir() -> str:
    """解压用的临时文件夹，在这个窗口的缓存文件夹里，关窗口时一起删。"""
    return tempfile.mkdtemp(prefix="x", dir=session_dir())


def identity(headers) -> dict:
    """用来判断服务器上的文件换没换：大小、ETag、最后修改时间。"""
    return {"size": int(headers.get("Content-Length") or 0), "etag": headers.get("ETag") or "",
            "modified": headers.get("Last-Modified") or ""}


def remote_identity(url: str) -> dict | None:
    """问一下服务器现在的文件是什么样的，问不到返回 None。"""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=HEAD_TIMEOUT) as resp:
            return identity(resp.headers)
    except OSError:
        return None


def _same(saved: dict, now: dict) -> bool:
    """大小必须一样；ETag、修改时间两边都有的才比。"""
    if now.get("size") and saved["size"] != now["size"]:
        return False
    return all(not (saved[k] and now.get(k)) or saved[k] == now[k] for k in ("etag", "modified"))


def lookup(url: str, now: dict | None = None) -> str | None:
    """下载好的文件还能不能直接用。now 是服务器现在的样子，给 None 表示不比（问不到服务器）。
    文件不完整或服务器上已经换了，就删掉，返回 None。"""
    with _lock:
        entry = _entries.get(url)
    if entry is None:
        return None
    path = entry["path"]
    try:
        complete = os.path.getsize(path) == entry["size"]
    except OSError:
        complete = False
    if complete and (now is None or _same(entry, now)):
        return path
    drop(url)
    return None


def fetch(url: str, name: str, progress, check) -> str:
    """下载到缓存里，返回本地路径。先写 .part，下完整了才算数；中途失败或停止就删掉。"""
    drop(url)
    folder = Path(tempfile.mkdtemp(prefix="d", dir=session_dir()))
    path = folder / name
    partial = folder / (name + ".part")
    try:
        info = download(url, str(partial), progress, check)
        os.replace(partial, path)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    with _lock:
        _entries[url] = {**info, "size": os.path.getsize(path), "path": str(path)}
    return str(path)


def drop(url: str) -> None:
    """不要这个下载了：装成功了，或者包是坏的。"""
    with _lock:
        entry = _entries.pop(url, None)
    if entry:
        shutil.rmtree(Path(entry["path"]).parent, ignore_errors=True)


def has(url: str) -> bool:
    with _lock:
        return url in _entries


def remove_work_dir(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
