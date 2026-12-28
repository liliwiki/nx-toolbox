"""测试共用：把程序目录加进导入路径，数据目录指到临时文件夹，按需加载某个工具。

每个测试文件开头 `import support`（tests/run.py 会把这个文件夹加进路径）。
"""

from __future__ import annotations

import atexit
import os
import shutil
import struct
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 设置、日志、快照、激活信息都写到临时位置，不碰真实的 %LOCALAPPDATA%\NXToolbox 和 %ProgramData%\NXToolbox
# 测试建的临时文件也都放在这里面。程序退出时整个删掉；那时还有文件开着、删不掉的，tests/run.py 等进程结束了再删
DATA = Path(tempfile.mkdtemp(prefix="nxtoolbox_test_"))
os.environ["LOCALAPPDATA"] = str(DATA)
os.environ["ProgramData"] = str(DATA / "ProgramData")          # 激活信息
TEMP = DATA / "Temp"
TEMP.mkdir()
os.environ["TEMP"] = os.environ["TMP"] = tempfile.tempdir = str(TEMP)
atexit.register(shutil.rmtree, DATA, ignore_errors=True)

# 测试绝不连真的激活服务器：免费次数问的是下面这个假的，平时不限次数
from nxsdk import license as _license  # noqa: E402

real_post, real_ask = _license._post, _license._ask


def _offline(name, body=None):
    raise _license.Offline("测试不联网")


class FreeUses:
    """假的激活服务器，只管免费次数。limits 里写了的工具才有上限；online=False 就是没网。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self, online: bool = True, **limits) -> None:
        self.online, self.limits, self.open, self.finished = online, limits, {}, {}
        self.codes = []                                     # 按次买的和临时码：还剩的每一次是给哪个工具的
        self.flashed = set()                                # 30 天内刷成功过的主机，再刷不扣
        self.by_code = set()                               # 用临时码的那几次，不算免费次数

    def done(self, tool: str) -> int:
        return list(self.finished.values()).count(tool)

    def ask(self, tool=None, use_id=None, temp=False, consoles=()) -> dict:
        again = bool(self.flashed & set(consoles))
        if not self.online:
            raise _license.Offline("测试里没网")
        results = _license._results()
        for result in results:
            self.open.pop(result["id"], None)
            if not result["ok"] and result["id"] in self.by_code:
                self.by_code.discard(result["id"])
                self.codes.append(result["tool"])
            if result["ok"]:
                self.finished[result["id"]] = result["tool"]
        _license._reported(results)
        if use_id in self.finished:
            raise _license.LicenseError("用掉了", "spent")
        used = [tool for use, tool in {**self.open, **self.finished}.items() if use not in self.by_code]
        if use_id and use_id not in self.open:
            if again:
                self.by_code.add(use_id)
            elif temp or (tool in self.limits and used.count(tool) >= self.limits[tool]):
                if tool not in self.codes:
                    raise _license.LicenseError("不能用", "no_code" if temp else "used_up")
                self.codes.remove(tool)
                self.by_code.add(use_id)
            self.open[use_id] = tool
        return {"uses": {t: {"used": used.count(t), "limit": self.limits.get(t, 999), "temp": self.codes.count(t)} for t in {*_license.FREE, *_license.TEMP}}, "again": again}


uses = FreeUses()
_license._post, _license._ask, _license._report_later = _offline, uses.ask, _license.report_uses


def temp_dir(test, prefix: str) -> Path:
    """测试用的临时文件夹，测试结束自动删掉。"""
    folder = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(shutil.rmtree, folder, True)
    return folder


_loaded: dict = {}


def load_tool(tool_id: str):
    """像真实运行时一样加载一个工具的接口对象。一个进程里只加载一个工具；同一个工具的几个测试文件共用一个。"""
    if tool_id in _loaded:
        return _loaded[tool_id]
    import host
    from nxsdk.api import Context
    tool = next(t for t in host.read_tools() if t["id"] == tool_id)
    api = host.load_tool_api(tool, Context(base=host.BASE, frozen=False, process_t0=time.perf_counter(), tool=tool))
    # 像关窗口一样收尾（换包会在这时关掉并删除下载缓存里的 using.lock）。
    # atexit 后登记的先执行，所以它在删临时数据目录之前跑；不收尾的话这个文件还开着，目录删不掉。
    atexit.register(api._shutdown)
    _loaded[tool_id] = api
    return api


# ---- 照 hekate-pro 的样子造分区表（nyx/nyx_gui/frontend/gui_tools_partition_manager.c）----

HOS_PARTS = ("PRODINFO", "PRODINFOF", "BCPKG2-1-Normal-Main", "BCPKG2-2-Normal-Sub", "BCPKG2-3-SafeMode-Main",
             "BCPKG2-4-SafeMode-Sub", "BCPKG2-5-Repair-Main", "BCPKG2-6-Repair-Sub", "SAFE", "SYSTEM", "USER")
MB_SECTORS = 0x800


def gpt_tables(total: int, parts: list[tuple[int, int, str]], backup: bool = True) -> dict[int, bytes]:
    """parts 是 (起点, 大小, 名字)，单位扇区。返回 扇区 → 内容。"""
    entries = bytearray(32 * 512)
    for slot, (start, size, name) in enumerate(parts):
        entry = bytearray(128)
        entry[:32] = os.urandom(32)
        struct.pack_into("<QQ", entry, 32, start, start + size - 1)
        entry[56:56 + 2 * len(name)] = name.encode("utf-16-le")
        entries[slot * 128:(slot + 1) * 128] = entry

    def header(mine: int, other: int, table: int) -> bytes:
        data = bytearray(512)
        data[:8] = b"EFI PART"
        struct.pack_into("<IIIIQQQQ", data, 8, 0x10000, 92, 0, 0, mine, other, 34, total - 34)
        struct.pack_into("<QIII", data, 0x48, table, len(parts), 128, 0)
        return bytes(data)

    tables = {1: header(1, total - 1, 2), 2: bytes(entries)}
    if backup:
        tables.update({total - 33: bytes(entries), total - 1: header(total - 1, 1, total - 33)})
    return tables


def mbr(parts: list[tuple[int, int, int]]) -> bytes:
    """parts 是 (类型, 起点, 大小)。"""
    data = bytearray(512)
    for slot, (kind, start, size) in enumerate(parts):
        data[0x1BE + slot * 16 + 4] = kind
        struct.pack_into("<II", data, 0x1BE + slot * 16 + 8, start, size)
    data[0x1FE:] = b"\x55\xAA"
    return bytes(data)


def emmc_tables(total: int, extras: list[tuple[str, int]] = ()) -> dict[int, bytes]:
    """主机 eMMC：正版系统的 11 个分区，后面是 extras（名字, 大小）。FAT32 和 EMUSD 另外写进 Windows 看的那张表。"""
    cursor, parts, fat = MB_SECTORS, [], []
    for name in HOS_PARTS:
        parts.append((cursor, 4 * MB_SECTORS, name))
        cursor += 4 * MB_SECTORS
    for name, size in extras:
        parts.append((cursor, size, name))
        if name == "hos_data" or name.startswith("emusd") and not name.startswith("emusd_mbr"):
            fat.append((0x0C, cursor, size))
        cursor += size
    return {0: mbr([*fat, (0xEE, 1, 0xFFFFFFFF)]), **gpt_tables(total, parts)}


def write(root: Path, rel: str, data: bytes | str = b"x") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path
