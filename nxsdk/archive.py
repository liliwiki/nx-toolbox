"""压缩包：zip、rar、7z 和它们的分卷，都交给自带的 7-Zip（nxsdk/bin/7z）。只读，不动原来的文件。"""

from __future__ import annotations

import locale
import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

BIN_7Z = Path(__file__).resolve().parent / "bin" / "7z" / "7z.exe"
_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


class ArchiveError(OSError):
    """文字直接给用户看。"""


class NeedPassword(ArchiveError):
    """要密码，或者密码不对。"""


@dataclass(frozen=True)
class Entry:
    name: str                                      # 压缩包里的路径，用 / 隔开
    size: int
    raw: str                                       # 7-Zip 自己的写法，解压时照着给它


def listing(path: str | Path, password: str = "") -> list[Entry]:
    """里面有哪些文件。文件夹不算。"""
    done = subprocess.run([str(BIN_7Z), "l", "-slt", "-sccUTF-8", f"-p{password}", str(path)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120, stdin=subprocess.DEVNULL, creationflags=_FLAGS)
    about, _, files = done.stdout.partition("\n----------\n")          # 前面说的是压缩包自己，有问题也写在那里
    if done.returncode != 0:
        raise _problem(about + done.stderr)
    # 每一项是一段 "键 = 值"。文件夹的标记：zip、rar 有 "Folder = +"；7z 没有这一行，看 Attributes 里的 D
    found, item = [], {}

    def flush() -> None:
        if "Path" in item and item.get("Folder") != "+" and "D" not in item.get("Attributes", "").split(" ", 1)[0]:
            found.append(Entry(item["Path"].replace("\\", "/"), int(item.get("Size") or 0), item["Path"]))
        item.clear()

    for line in files.splitlines():
        if line.startswith("Path = ") and "Path" in item:
            flush()
        key, sep, value = line.partition(" = ")
        if sep:
            item[key] = value
    flush()
    return found


def extract(path: str | Path, dest: str | Path, progress, check, entries: list[Entry] | None = None, password: str = "") -> None:
    """解到 dest。entries 是只解这几个。progress(0~1)；check() 在需要停止时抛异常，7-Zip 会被马上结束。"""
    names = None
    command = [str(BIN_7Z), "x", str(path), f"-o{dest}", "-y", "-bso0", "-bsp1", "-sccUTF-8", f"-p{password}"]
    if entries is not None:                        # 名字写在文件里给它：命令行有长度限制。-spd 是不把名字里的 * ? 当通配符
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as file:
            file.write("\n".join(entry.raw for entry in entries))
        names = Path(file.name)
        command += ["-spd", "-scsUTF-8", f"-i@{names}"]
    try:
        _run(command, progress, check)
    finally:
        if names:
            names.unlink(missing_ok=True)


def _run(command: list[str], progress, check) -> None:
    """-bsp1 让它把百分比写到输出里，这边读出来显示；停止时结束它。"""
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=_FLAGS)
    state = {"done": 0, "said": b""}

    def read_progress() -> None:
        while chunk := proc.stdout.read1(4096):
            found = re.findall(rb"(\d+)%", chunk)
            if found:
                state["done"] = int(found[-1])

    def read_errors() -> None:
        state["said"] = proc.stderr.read()

    readers = [threading.Thread(target=work, daemon=True) for work in (read_progress, read_errors)]
    for reader in readers:
        reader.start()
    try:
        while proc.poll() is None:
            check()
            progress(state["done"] / 100)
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
        said = state["said"]
        try:
            text = said.decode("utf-8")
        except UnicodeDecodeError:
            text = said.decode(locale.getpreferredencoding(False), "replace")
        raise _problem(text, proc.returncode)
    progress(1.0)


def _problem(said: str, code: int = 2) -> ArchiveError:
    low = said.lower()
    if "wrong password" in low or "encrypted archive" in low:
        return NeedPassword("压缩包有密码")
    missing = re.search(r"missing volume\s*:\s*(\S.*)", said, re.IGNORECASE)
    if missing:
        return ArchiveError(f"缺少分卷 {Path(missing[1].strip()).name}，请下载齐了再装")
    if "unexpected end" in low or "crc failed" in low or "data error" in low or "headers error" in low:
        return ArchiveError("压缩包坏了，或者没下载完，请重新下载")
    if "not enough space" in low or "no space" in low:
        return ArchiveError("电脑的硬盘空间不够")
    if "cannot open the file as" in low or "can not open the file as" in low or "is not archive" in low:
        return ArchiveError("读不了这个压缩包，可能坏了，或者没下载完")
    return ArchiveError(f"解压失败：{said.strip()[:200] or f'7-Zip 返回 {code}'}")
