"""版本号、正在运行的工具箱进程、装在哪里。

安装和卸载本身由 Inno Setup 做的安装程序负责（installer/nxtoolbox.iss），这里只放工具箱自己要知道的：
在线更新时比较版本号、判断旧程序关掉了没有、自己是不是装好的那一份。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
from ctypes import wintypes
from pathlib import Path


# ======== 版本号：读取、比较（在线更新用） ========

APP_FILE = "app.json"
INTERNAL = "_internal"      # 打包后除了 exe 以外的东西都在这个文件夹里
_RELEASE = 1      # 正式版排在同号的预览版后面：2.0.0-preview.9 < 2.0.0


def parse_version(version: str) -> tuple:
    """"2.0.0-preview.1" → ((2, 0, 0), 0, 1)；"2.0.0" → ((2, 0, 0), 1, 0)。"""
    core, _, pre = version.strip().partition("-")
    numbers = tuple(int(x) for x in core.split("."))
    if not pre:
        return numbers, _RELEASE, 0
    serial = re.search(r"(\d+)$", pre)
    return numbers, 0, int(serial.group(1)) if serial else 0


def newer(candidate: str, current: str) -> bool:
    try:
        return parse_version(candidate) > parse_version(current)
    except ValueError:
        return False


def read_version(folder: Path) -> dict:
    """读程序文件夹里的 app.json；没有或读不了就当作没安装。

    安装好的程序放在 _internal 里；源码目录和早期的预览版直接放在文件夹里。
    """
    for path in (Path(folder, INTERNAL, APP_FILE), Path(folder, APP_FILE)):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
    return {}


# ======== 正在运行的工具箱进程：更新和安装时判断旧程序关掉了没有 ========

EXE_NAME = "NXToolbox.exe"
TH32CS_SNAPPROCESS = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


def running_from(folder: Path) -> list[int]:
    """正在从这个文件夹运行的工具箱进程（启动器和各个工具窗口），不含自己。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0))
    entry = _Entry()
    entry.dwSize = ctypes.sizeof(_Entry)
    wanted = os.path.normcase(str(Path(folder, EXE_NAME)))
    found = []
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        pid = entry.th32ProcessID
        if entry.szExeFile.lower() == EXE_NAME.lower() and pid != os.getpid():
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                buffer = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buffer, ctypes.byref(size)):
                    if os.path.normcase(buffer.value) == wanted:
                        found.append(pid)
                kernel32.CloseHandle(wintypes.HANDLE(handle))
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return found


# ======== 安装程序：名字和 installer/nxtoolbox.iss 里的一致 ========

APP_NAME = "NS 工具箱"
INNO_ID = "NXToolbox"                      # 安装程序的 AppId，登记在 Uninstall\NXToolbox_is1
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{INNO_ID}_is1"
RUNNING_MUTEX = "NXToolboxRunning"         # 每个工具箱进程都持有它，安装程序和卸载程序看它判断工具箱关了没有

SECURITY_DESCRIPTOR_REVISION = 1

_mutex = None


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


def mark_running() -> None:
    """告诉安装程序工具箱开着。进程退出时系统自动释放，不用管。

    用管理员权限运行的工具窗口建的互斥量，普通权限的安装程序默认打不开，就以为工具箱关了。
    所以给它一个空的访问控制列表，谁都能打开来看一眼。
    """
    global _mutex
    if _mutex is not None:
        return
    advapi32, kernel32 = ctypes.windll.advapi32, ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    descriptor = ctypes.create_string_buffer(64)          # SECURITY_DESCRIPTOR 在 64 位上是 40 字节
    attributes = None
    if advapi32.InitializeSecurityDescriptor(descriptor, SECURITY_DESCRIPTOR_REVISION) and \
            advapi32.SetSecurityDescriptorDacl(descriptor, True, None, False):
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), ctypes.cast(descriptor, ctypes.c_void_p), False)
    _mutex = (kernel32.CreateMutexW(ctypes.byref(attributes) if attributes else None, False, RUNNING_MUTEX), descriptor)


def installed_dir() -> Path | None:
    """安装程序登记的安装位置；没装过（比如免安装版）返回 None。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            folder = winreg.QueryValueEx(key, "InstallLocation")[0]
    except OSError:
        return None
    return Path(folder) if folder else None


def is_installed_copy(folder: Path) -> bool:
    """这个文件夹是不是安装程序装的那一份（不是免安装版解压出来的）。"""
    target = installed_dir()
    return target is not None and os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(folder))
