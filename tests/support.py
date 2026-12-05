"""测试共用：把程序目录加进导入路径，数据目录指到临时文件夹，按需加载某个工具。

每个测试文件开头 `import support`（tests/run.py 会把这个文件夹加进路径）。
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 设置、日志、快照都写到临时位置，不碰真实的 %LOCALAPPDATA%\NXToolbox
DATA = Path(tempfile.mkdtemp(prefix="nxtoolbox_test_"))
os.environ["LOCALAPPDATA"] = str(DATA)
atexit.register(shutil.rmtree, DATA, ignore_errors=True)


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


def write(root: Path, rel: str, data: bytes | str = b"x") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path
