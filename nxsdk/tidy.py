"""关掉工具后的收尾：删掉它产生的、以后用不到的文件，不占用户的地方。

分工：
- 这里管什么时候收、能不能收（哪些窗口还开着、上次有没有正常关），以及用户设成要保留的有哪些；
- 每个工具自己知道该删什么，写在 Api._tidy() 里。能让用户设成保留的列在 tool.json 的 keep 里，
  工具箱的「设置」照着它一个工具一组列出来，开关存在这个工具自己那一节设置的 keep 里。

每个窗口在 run/ 里放一个占用文件（<工具>-<进程号>.lock），开着的时候一直锁住：
- 锁不住，就是那个窗口还开着，它可能正在用，先不收，等最后一个关的来收；
- 锁得住，就是上次没正常关（崩溃、断电、被结束），下次打开这个工具时补收。
收完才删占用文件，所以收到一半断了，下次也会接着收。
"""

from __future__ import annotations

import contextlib
import logging
import msvcrt
import os
import shutil
import stat
import time
from pathlib import Path

from nxsdk import api

RUN = api.DATA_DIR / "run"
WEB = api.DATA_DIR / "web"                       # 每个窗口的 WebView2 临时文件夹，名字和占用文件一样
KEEP = "keep"
GROUPS = {"flash": "firmware", "system": "firmware"}         # 会用到对方下载的固件，一个还开着就都不收
GUARD_WAIT = 10                                  # 别的窗口正在收，最多等它这么多秒
WEB_WAIT = 3                                     # 窗口关了以后，WebView2 还要一会儿才放开文件

_log = logging.getLogger("nxtoolbox")


# ======== 用户要保留的 ========

def kept(tool_id: str, key: str) -> bool:
    return key in api.tool_settings(tool_id, {}).get(KEEP, [])


def set_kept(tool_id: str, key: str, on: bool) -> None:
    current = set(api.tool_settings(tool_id, {}).get(KEEP, []))
    current.add(key) if on else current.discard(key)
    api.update_tool_settings(tool_id, {}, {KEEP: sorted(current)})


# ======== 删 ========

def remove(path: Path) -> bool:
    """删一个文件或整个文件夹，只读的也删。返回删干净了没有。"""
    def retry(func, target, _exc) -> None:
        with contextlib.suppress(OSError):
            os.chmod(target, stat.S_IWRITE)
            func(target)

    path = Path(path)
    if path.is_dir():
        shutil.rmtree(path, onerror=retry)
    elif path.exists():
        try:
            path.unlink()
        except OSError as exc:
            retry(os.unlink, path, exc)
    return not path.exists()


def remove_empty(path: Path) -> None:
    """空的才删。"""
    with contextlib.suppress(OSError):
        Path(path).rmdir()


# ======== 哪些窗口还开着 ========

class _Lock:
    """锁住一个文件的第一个字节。进程没了，锁自己就没了。"""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "a+b")

    def take(self) -> bool:
        try:
            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def close(self) -> None:
        self._file.close()


def _alive(path: Path) -> bool:
    try:
        lock = _Lock(path)
    except OSError:
        return True                              # 看不了就当它还开着，宁可不删
    try:
        return not lock.take()
    finally:
        lock.close()


def _group(tool_id: str) -> str:
    return GROUPS.get(tool_id, tool_id)


def _windows(group: str) -> list[Path]:
    """这一组工具的占用文件，不管那个窗口还在不在。"""
    return [path for path in RUN.glob("*.lock") if "-" in path.stem and _group(path.stem.rpartition("-")[0]) == group]


@contextlib.contextmanager
def _guard(group: str, wait: float):
    """同一组的窗口，开和收不能同时来。等不到时给 False。"""
    lock, got = None, False
    try:
        lock = _Lock(RUN / f"{group}.guard")
        until = time.monotonic() + wait
        while not (got := lock.take()) and time.monotonic() < until:
            time.sleep(0.1)
    except OSError:
        pass
    try:
        yield got
    finally:
        if lock:
            lock.close()


def cleaning(tool_id: str) -> bool:
    """刚关掉的窗口是不是还在收。"""
    with _guard(_group(tool_id), 0) as free:
        return not free


# ======== 开窗口、关窗口 ========

class Window:
    """一个开着的窗口。clean 是这个工具的 _tidy。"""

    def __init__(self, tool_id: str, clean) -> None:
        """打开窗口之前调：上次没正常关的，先补收。"""
        self._tool, self._clean, self._name = tool_id, clean, f"{tool_id}-{os.getpid()}"
        self._lock = None
        self.web = WEB / self._name
        with _guard(_group(tool_id), GUARD_WAIT) as free:
            if free and self._dead():
                self._tidy()
            try:
                self._lock = _Lock(RUN / f"{self._name}.lock")
                self._lock.take()
            except OSError as exc:
                _log.warning("占用文件建不了：%r", exc)
        self._sweep_web()

    def close(self, busy: bool = False) -> None:
        """窗口关掉、任务也停了之后调。busy：任务没停下来，这次不收，下次打开时再收。"""
        until = time.monotonic() + WEB_WAIT
        while not remove(self.web) and time.monotonic() < until:
            time.sleep(0.2)
        with _guard(_group(self._tool), GUARD_WAIT) as free:
            if self._lock:
                self._lock.close()
            if free and not busy:
                self._tidy()
        remove(RUN / f"{self._tool}.json")

    def _dead(self) -> list[Path]:
        """这个工具已经不在了、还没收的窗口。"""
        return [path for path in _windows(_group(self._tool)) if path.stem.rpartition("-")[0] == self._tool and not _alive(path)]

    def _tidy(self) -> None:
        if any(_alive(path) for path in _windows(_group(self._tool))):
            return                               # 还有别的窗口开着，占用文件留着，等它来收
        try:
            self._clean()
        except Exception as exc:                 # 收不了不能耽误打开和关闭
            _log.warning("%s 收尾没做完：%r", self._tool, exc, exc_info=exc)
            return
        for path in self._dead():
            remove(path)

    @staticmethod
    def _sweep_web() -> None:
        """以前的窗口没删掉的临时文件夹。"""
        for folder in WEB.iterdir() if WEB.is_dir() else ():
            lock = RUN / f"{folder.name}.lock"
            if not lock.exists() or not _alive(lock):
                remove(folder)
