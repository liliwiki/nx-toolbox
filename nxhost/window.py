"""窗口：打开前确认有 WebView2 运行库，再把窗口放进屏幕。

界面要靠 Microsoft Edge WebView2 运行库显示。Windows 10 LTSC 这类精简系统没有它，打开就是一片白。

所以在打开任何窗口之前先查：没有就用系统自带的提示框说明，问要不要装；要装就用浏览器打开微软官方的下载地址，
用户自己运行下载下来的安装引导程序，装好后再打开工具箱。

程序不再随带微软的安装引导程序：它是闭源组件，随包分发会挡住开源代码签名，自己下载再运行又像病毒的行为。

窗口放进屏幕：屏幕分辨率低或系统缩放大时，默认大小可能比屏幕还大。

pywebview 拿到的大小是逻辑像素（按 96 DPI），创建窗口时再乘上缩放。比如 1060×780 在 1080p、150% 缩放下
就是 1590×1170，比屏幕还高。这里先算出鼠标所在那块屏幕去掉任务栏后的区域，窗口放不下就缩小，并在这块屏幕上居中。
"""

from __future__ import annotations

import ctypes
import os
import webbrowser
import winreg
from ctypes import wintypes


# ======== WebView2 运行库 ========

# 微软官方的常青版安装引导程序直链（WebView2 分发文档里给的地址），浏览器打开就开始下载
BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
TITLE = "NS 工具箱"
MB_YESNO, MB_OK, MB_ICONINFO, MB_TOPMOST = 0x4, 0x0, 0x40, 0x40000
IDYES = 6
TEST_MISSING = "NXTOOLBOX_ASSUME_NO_WEBVIEW2"        # 测试用：假装没装


_WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_version() -> str | None:
    """没装 WebView2 时返回 None。"""
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + _WEBVIEW2_CLIENT),
                      (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + _WEBVIEW2_CLIENT),
                      (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + _WEBVIEW2_CLIENT)):
        try:
            with winreg.OpenKey(root, sub) as key:
                version = winreg.QueryValueEx(key, "pv")[0]
                if version and version != "0.0.0.0":
                    return version
        except OSError:
            continue
    return None


def webview2_installed() -> bool:
    if os.environ.get(TEST_MISSING) == "1":
        return False
    return webview2_version() is not None


def _box(text: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | MB_TOPMOST)


def ensure_webview2() -> bool:
    """有 WebView2 返回 True；没有就引导去微软官网下载，返回 False（已经告诉用户怎么办了）。"""
    if webview2_installed():
        return True
    answer = _box("这台电脑缺少「Microsoft Edge WebView2 运行库」，NS 工具箱的界面要靠它才能显示。\n\n"
                  "点「是」会用浏览器从微软官网下载安装程序（MicrosoftEdgeWebview2Setup.exe），"
                  "下载好后运行它，装完再打开 NS 工具箱。", MB_YESNO | MB_ICONINFO)
    if answer == IDYES:
        webbrowser.open(BOOTSTRAPPER_URL)
    else:
        _box("没有安装 WebView2 运行库，NS 工具箱打不开。\n\n以后想用时再打开 NS 工具箱，会再问一次。", MB_OK | MB_ICONINFO)
    return False


# ======== 窗口放进屏幕 ========

MONITOR_DEFAULTTONEAREST = 2


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


def fit(size: tuple[int, int], min_size: tuple[int, int],
        area: tuple[int, int, int, int]) -> tuple[int, int, int, int, tuple[int, int]]:
    """窗口放进工作区 area（左, 上, 右, 下）后的 (x, y, 宽, 高, 最小大小)：放得下保持原大小，放不下缩到工作区大小；
    在工作区里居中。最小大小也不能超过工作区，不然窗口还是会被撑出去。"""
    area_w, area_h = area[2] - area[0], area[3] - area[1]
    w, h = min(size[0], area_w), min(size[1], area_h)
    min_w, min_h = min(min_size[0], w), min(min_size[1], h)
    return area[0] + (area_w - w) // 2, area[1] + (area_h - h) // 2, w, h, (min_w, min_h)


def work_area() -> tuple[int, int, int, int] | None:
    """鼠标所在那块屏幕去掉任务栏后的区域，逻辑像素。不是 Windows 或者取不到时返回 None。"""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        # pywebview 启动时也会这样设置；先设好，下面拿到的才是真实像素，和它之后的换算一致
        user32.SetProcessDPIAware()
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        monitor = user32.MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST)
        info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
        if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        scale = (user32.GetDpiForSystem() or 96) / 96
        r = info.rcWork
        return (round(r.left / scale), round(r.top / scale), round(r.right / scale), round(r.bottom / scale))
    except (AttributeError, OSError):
        return None


def place(size: tuple[int, int], min_size: tuple[int, int]) -> dict:
    """给 webview.create_window 的位置和大小参数。取不到屏幕信息时只给原来的大小，由系统居中。"""
    area = work_area()
    if area is None:
        return {"width": size[0], "height": size[1], "min_size": min_size}
    x, y, w, h, min_fit = fit(size, min_size, area)
    return {"x": x, "y": y, "width": w, "height": h, "min_size": min_fit}
