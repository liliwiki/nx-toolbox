"""卡上的虚拟系统是哪一版，新整合包的大气层支不支持它。"""

from __future__ import annotations


def version(card_path: str) -> str:
    """认不出来是空的：没有虚拟系统、卡上没有密钥……，照样能换包。"""
    try:
        from nxsdk.horizon import glance          # 公开的源码里没有这一部分，那就不显示版本
    except ImportError:
        return ""
    return glance.version(card_path)


def too_new(system: str, supported: str | None) -> bool:
    """系统比大气层最高支持的还新。有一样不知道就当没有这回事。"""
    if not system or not supported:
        return False
    number = lambda text: tuple(int(part) for part in text.split("."))             # noqa: E731
    return number(system) > number(supported)
