"""商店插件解密。

加密细节（算法、格式常量、密钥）都在同目录的原生模块 _sphdec.dll 里，这里只负责调用它。
原生模块不在仓库里，由本地 native/sphdec/ 构建（见那边的说明），构建产物随安装包一起打包。
"""
from __future__ import annotations

import ctypes
import os

_DLL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sphdec.dll")
_lib = None


def available() -> bool:
    """原生模块在不在（没打包进来时解密不可用）。"""
    return os.path.isfile(_DLL_PATH)


def _load():
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(_DLL_PATH)
        fn = lib.nxq1
        fn.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        _lib = fn
    return _lib


def decrypt(src: str | os.PathLike, dst: str | os.PathLike) -> str:
    """把一个加密的商店插件解密成普通 zip，写到 dst，返回 dst。

    用哪个密钥由文件头自己决定（原生模块读文件头里的密钥编号）。
    解密或认证失败会抛 ValueError，并且不会留下不完整的 dst。
    """
    fn = _load()
    rc = fn(os.fspath(src), os.fspath(dst), 0)
    if rc != 0:
        raise ValueError(f"商店插件解密失败（{rc}）")
    return os.fspath(dst)
