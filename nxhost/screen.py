"""窗口放进屏幕：屏幕分辨率低或系统缩放大时，默认大小可能比屏幕还大。

pywebview 拿到的大小是逻辑像素（按 96 DPI），创建窗口时再乘上缩放。比如 1060×780 在 1080p、150% 缩放下
就是 1590×1170，比屏幕还高。这里先算出鼠标所在那块屏幕去掉任务栏后的区域，窗口放不下就缩小，并在这块屏幕上居中。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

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
