"""压缩包从哪来：读整合包的文件清单、下载（带缓存）、解压。整合包和固件共用。

- 清单：在线的 zip 用 HTTP Range 只取末尾的目录区，几十 KB 就能知道包里有什么，
  这样点"更新"之前就能算出会改动哪些文件。
- 联网都经过 nxsdk.net：下载站自动选国内或海外线路，连不上换另一条，下载断了接着下。
- 下载缓存：下载好以后一直留着，关掉窗口前再装几次（装成功了想再装、失败了重试）都不用再下一遍。
  用之前会问一下服务器，文件换了就重新下载；包是坏的就删（drop）。
  关窗口时删掉这个窗口的整个缓存文件夹（close）；程序崩溃或被强制结束没来得及删的，下次打开时清掉（sweep）。
  每个窗口一个自己的文件夹，里面放一个一直开着的占用文件。别的窗口还开着时，
  它的占用文件删不掉，sweep 就跳过它，不会把正在用的缓存删了。解压用的临时文件夹也放在这里面，一起清。
"""

from __future__ import annotations

import http.client
import io
import locale
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from core import extras
from nxsdk import api, net

BIN_7Z = Path(__file__).resolve().parent.parent / "bin" / "7z" / "7z.exe"
RANGE_BLOCK = 256 * 1024
MENU_LIMIT = 256 * 1024          # 菜单文件只读这么多（正常的都只有几 KB）
ROOT_DIRS = ("atmosphere", "bootloader")
ROOT_FILE = "payload.bin"
FIRMWARE_MIN_NCA = 10
ARCHIVE_EXTS = (".zip", ".7z", ".rar")
CACHE_DIR = api.DATA_DIR / "swap-cache"
LOCK_NAME = "using.lock"
HEAD_TIMEOUT = 10


@dataclass
class Listing:
    kind: str                      # online / local
    location: str                  # 网址或本地路径
    files: list[str] = field(default_factory=list)   # 相对整合包根目录
    sizes: dict[str, int] = field(default_factory=dict)   # 每个文件解压后多大，估剩余时间用；7z、rar 的没有
    prefix: str = ""               # 压缩包里根目录前面多套的那层文件夹
    size: int = 0                  # 压缩包大小
    remote: dict | None = None     # 在线的：读清单时服务器上这个文件的样子（identity），用来认下载好的包
    ams: str | None = None
    hos: str | None = None
    lists: dict = field(default_factory=lambda: {"white": [], "black": []})
    firmware: list[str] = field(default_factory=list)   # 同一个压缩包里顺带的固件所在的文件夹（压缩包里的路径），不算整合包的文件
    menu_url: str | None = None    # 整合包「在线下载」菜单的地址（switch/.packages/More/package.ini 里写的），见 core/extras.py
    menu_texts: dict = field(default_factory=dict)   # 整合包里 switch/.packages 下的菜单（小写路径 → 内容）：没插卡时也能先看有哪些设置

    @property
    def name(self) -> str:
        return "在线最新" if self.kind == "online" else os.path.basename(self.location)


class HttpRangeFile(io.RawIOBase):
    """把一个支持 Range 的网址当成只读文件，zipfile 只会读它需要的那几段。"""

    def __init__(self, url: str, timeout: float = 20) -> None:
        self._url, self._timeout, self._pos, self._blocks = url, timeout, 0, {}
        info = net.probe(url, timeout)
        if not info.pop("ranges") or not info["size"]:
            raise OSError("服务器不支持分段读取")
        self.size, self.identity = info["size"], info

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
            self._blocks[index] = net.read_range(self._url, start, end, self._timeout)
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


def _nca_folder(name: str) -> str | None:
    """这个文件属于哪个文件夹里的固件：xx.nca 本身，或者 xx.nca/00 这种拆开存的 NCA。不是 NCA 返回 None。"""
    parts = name.split("/")
    for index in (len(parts) - 1, len(parts) - 2):
        if index >= 0 and parts[index].lower().endswith(".nca"):
            return "/".join(parts[:index])
    return None


def _firmware_folders(names: list[str]) -> list[str]:
    """直接装着一整套固件（超过 FIRMWARE_MIN_NCA 个 NCA）的文件夹。"" 表示压缩包根目录。"""
    ncas: dict[str, set[str]] = {}
    for name in names:
        folder = _nca_folder(name)
        if folder is not None:
            nca = name[len(folder) + 1 if folder else 0:].split("/", 1)[0].lower()
            ncas.setdefault(folder, set()).add(nca)
    return sorted(folder for folder, items in ncas.items() if len(items) > FIRMWARE_MIN_NCA)


def firmware_member(name: str, folder: str) -> str | None:
    """压缩包里的这个文件是不是 folder 这套固件的一部分，是的话返回它在固件里的路径。
    固件文件夹是平的：只算直接放在里面的文件和拆开存的 NCA，子文件夹里别的东西不算。"""
    if folder:
        if not name.startswith(folder + "/"):
            return None
        name = name[len(folder) + 1:]
    head = name.split("/", 1)[0]
    return name if "/" not in name or head.lower().endswith(".nca") else None


def _is_firmware(name: str, folders: list[str]) -> bool:
    return any(firmware_member(name, folder) is not None for folder in folders)


def _package_files(names: list[str], prefix: str, folders: list[str]) -> list[str]:
    """整合包的文件（相对整合包根目录）。同一个压缩包里顺带的固件不算，它走「固件」。"""
    return [n[len(prefix):] for n in names if n.startswith(prefix) and not _is_firmware(n, folders)]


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
    listing.prefix, listing.firmware = prefix, _firmware_folders(names)
    listing.files = _package_files(names, prefix, listing.firmware)
    listing.sizes = {f: archive.getinfo(prefix + f).file_size for f in listing.files}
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
    more = read(f"{extras.PACKAGES}/{extras.MORE_INI}".lower()).decode("utf-8-sig", "replace")
    listing.menu_url = extras.menu_url_from(more) if more else None
    menus = f"{extras.PACKAGES}/".lower()
    for rel in listing.files:
        low = rel.lower()
        if low.startswith(menus) and low.endswith(".ini"):
            listing.menu_texts[low] = read(low, MENU_LIMIT).decode("utf-8-sig", "replace")
    return listing


def list_online(url: str) -> Listing:
    remote = HttpRangeFile(url)
    with zipfile.ZipFile(remote) as archive:
        return _listing_from_zip(archive, Listing("online", url, size=remote.size, remote=remote.identity))


def _list_7z(path: str) -> list[str]:
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    result = subprocess.run([str(BIN_7Z), "l", "-slt", "-ba", "-sccUTF-8", path], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120, creationflags=flags)
    if result.returncode != 0:
        raise ValueError("读不了这个压缩包")
    # 每一项是一段 "键 = 值"。文件夹的标记：zip、rar 有 "Folder = +"；7z 没有这一行，看 Attributes 里的 D
    names, item = [], {}

    def flush() -> None:
        if "Path" in item and item.get("Folder") != "+" and "D" not in item.get("Attributes", "").split(" ", 1)[0]:
            names.append(item["Path"].replace("\\", "/"))
        item.clear()

    for line in result.stdout.splitlines():
        if line.startswith("Path = ") and "Path" in item:
            flush()
        key, sep, value = line.partition(" = ")
        if sep:
            item[key] = value
    flush()
    return names


@dataclass
class Contents:
    """本地压缩包里有什么。有的包把整合包和固件放在一起，两样都可能有。"""
    names: list[str]
    prefix: str | None             # 整合包根目录；None 表示没有整合包
    firmware: list[str]            # 固件所在的文件夹，见 _firmware_folders

    @property
    def package(self) -> bool:
        return self.prefix is not None


def _archive_names(path: str) -> list[str]:
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            return [i.filename for i in archive.infolist() if not i.is_dir()]
    return _list_7z(path)


def inspect(path: str) -> Contents | None:
    """看看本地压缩包里有整合包、固件，还是两样都有。读不了（坏的、不是压缩包）返回 None。"""
    try:
        names = _archive_names(path)
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError):
        return None
    return Contents(names, _find_prefix(names), _firmware_folders(names))


def list_local(path: str, contents: Contents | None = None) -> Listing:
    listing = Listing("local", path, size=os.path.getsize(path))
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            return _listing_from_zip(archive, listing)
    contents = contents or Contents(_list_7z(path), None, [])
    names = contents.names
    prefix = _find_prefix(names)
    if prefix is None:
        raise ValueError("这不是整合包：里面没有 atmosphere、bootloader 或 payload.bin")
    listing.prefix, listing.firmware = prefix, _firmware_folders(names)
    listing.files = _package_files(names, prefix, listing.firmware)
    return listing


def download(url: str, dest: str, progress, check) -> dict:
    """progress(已下载字节, 总字节)；check() 在需要取消时抛 Cancelled。
    返回服务器上这个文件的样子（identity）。断了会自己接着下，实在下不完整才抛 OSError。"""
    return net.download_file(url, dest, progress, check)


def is_zip(path: str) -> bool:
    """zip 可以直接从压缩包里读着写进卡，不用先解压。"""
    return path.lower().endswith(".zip")


def extract(archive_path: str, dest: str, progress, check) -> None:
    """progress(这一步的进度 0~1, 数量, 当前文件)；check() 在需要停止时抛 Cancelled，7-Zip 会被马上结束。"""
    if archive_path.lower().endswith(".zip"):
        with zipfile.ZipFile(archive_path) as archive:
            members = [i for i in archive.infolist() if not i.is_dir()]
            for index, member in enumerate(members, 1):
                check()
                archive.extract(member, dest)
                progress(index / len(members), f"{index} / {len(members)}", member.filename)
        return
    _extract_7z(archive_path, dest, progress, check)


def _extract_7z(archive_path: str, dest: str, progress, check) -> None:
    """7-Zip 在另一个进程里解压。-bsp1 让它把百分比写到输出里，这边读出来显示；停止时结束它。"""
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    name = os.path.basename(archive_path)
    progress(0.0, "", name)
    proc = subprocess.Popen([str(BIN_7Z), "x", archive_path, f"-o{dest}", "-y", "-bso0", "-bsp1"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    state = {"pct": 0, "err": b""}

    def read_progress() -> None:
        while chunk := proc.stdout.read1(4096):
            found = re.findall(rb"(\d+)%", chunk)
            if found:
                state["pct"] = int(found[-1])

    def read_errors() -> None:
        state["err"] = proc.stderr.read()

    readers = [threading.Thread(target=read_progress, daemon=True), threading.Thread(target=read_errors, daemon=True)]
    for reader in readers:
        reader.start()
    try:
        while proc.poll() is None:
            check()
            progress(state["pct"] / 100, f"{state['pct']}%", name)
            time.sleep(0.2)
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    finally:
        for reader in readers:
            reader.join(5)
        proc.stdout.close()
        proc.stderr.close()
    if proc.returncode != 0:
        message = state["err"].decode(locale.getpreferredencoding(False), "replace").strip()
        raise OSError(f"解压失败：{message[:200] or f'7-Zip 返回 {proc.returncode}'}")
    progress(1.0, "100%", "")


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


def remote_identity(url: str) -> dict | None:
    """问一下服务器现在的文件是什么样的，问不到返回 None。"""
    try:
        info = net.probe(url, HEAD_TIMEOUT)
    except (OSError, http.client.HTTPException):
        return None
    info.pop("ranges")
    return info


def _same(saved: dict, now: dict) -> bool:
    """大小必须一样；ETag、修改时间两边都有的才比。"""
    if now.get("size") and saved["size"] != now["size"]:
        return False
    return all(not (saved[k] and now.get(k)) or saved[k] == now[k] for k in ("etag", "modified"))


def same_file(saved: dict, now: dict) -> bool:
    """服务器上的文件还是不是那一个（大小、ETag、修改时间，见 _same）。"""
    return _same({"size": saved.get("size"), "etag": saved.get("etag"), "modified": saved.get("modified")}, now)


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
    """不要这个下载了：包是坏的，或者服务器上换了。"""
    with _lock:
        entry = _entries.pop(url, None)
    if entry:
        shutil.rmtree(Path(entry["path"]).parent, ignore_errors=True)


def has(url: str) -> bool:
    with _lock:
        return url in _entries


def remove_work_dir(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
