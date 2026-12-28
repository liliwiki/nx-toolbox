"""跑全部测试：.venv\\Scripts\\python tests\\run.py

每个文件夹单独起一个进程跑。各工具都有自己的 core 包，放在同一个进程里会互相顶掉。
测试只碰临时文件夹，设置和数据目录也指到临时位置，不会改动真实的存储卡和设置。
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GROUPS = ("host", "sdk", "swap")


def _remove(folder: str) -> None:
    def retry(func, path, _exc) -> None:            # 只读的也删
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onerror=retry)
    if os.path.exists(folder):
        print(f"没删干净：{folder}")


def main() -> int:
    failed = []
    for group in GROUPS:
        print(f"\n===== {group} =====", flush=True)
        temp = tempfile.mkdtemp(prefix="nxtoolbox_test_")           # 测试的临时文件都在这里面，进程结束、文件都关上了再删
        try:
            code = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(HERE / group), "-t", str(HERE / group),
                                   *sys.argv[1:]], env={**os.environ, "TEMP": temp, "TMP": temp}).returncode
        finally:
            _remove(temp)
        if code:
            failed.append(group)
    print("\n全部通过" if not failed else f"\n没通过：{'、'.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
