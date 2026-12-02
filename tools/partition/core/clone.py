"""按扇区搬数据：卡到卡、卡到电脑上的文件、文件到卡，都是同一个过程。写完再读一遍核对。"""

from __future__ import annotations

import ctypes
import hashlib
import msvcrt
import os
from ctypes import wintypes

from nxsdk.api import Cancelled

CHUNK = 8 * 1024 * 1024           # 一次搬 8 MB，是扇区的整数倍
ALIGN = 4096                      # 不走缓存读的时候，位置和长度都要按扇区对齐；4 KB 对 512 字节和 4 KB 扇区的盘都行
FILE_FLAG_NO_BUFFERING = 0x20000000
FSCTL_SET_SPARSE = 0x900C4
_MEM_COMMIT_RESERVE, _MEM_RELEASE, _PAGE_READWRITE = 0x3000, 0x8000, 0x04

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
_k32.SetEndOfFile.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.VirtualAlloc.restype = wintypes.LPVOID
_k32.VirtualAlloc.argtypes = [wintypes.LPVOID, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
_k32.VirtualFree.argtypes = [wintypes.LPVOID, ctypes.c_size_t, wintypes.DWORD]
_k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_INVALID = wintypes.HANDLE(-1).value


class FileDevice:
    """把一个文件或者一块磁盘当成可以按位置读写的设备。"""

    def __init__(self, path: str, writable: bool = False, size: int | None = None) -> None:
        flags = (os.O_RDWR if writable else os.O_RDONLY) | getattr(os, "O_BINARY", 0)
        self._fd = os.open(path, flags)
        self.size = size if size is not None else os.fstat(self._fd).st_size

    def read_at(self, offset: int, length: int) -> bytes:
        os.lseek(self._fd, offset, os.SEEK_SET)
        parts, left = [], length
        while left:
            data = os.read(self._fd, left)
            if not data:
                break
            parts.append(data)
            left -= len(data)
        return b"".join(parts)

    def write_at(self, offset: int, data: bytes) -> None:
        os.lseek(self._fd, offset, os.SEEK_SET)
        view = memoryview(data)
        while view:
            view = view[os.write(self._fd, view):]

    def flush(self) -> None:
        os.fsync(self._fd)

    def close(self) -> None:
        os.close(self._fd)


class UncachedFile:
    """只读打开一个文件，读的时候绕过 Windows 的缓存，直接从磁盘或卡上读。

    核对用：刚写完的文件还在内存缓存里，普通方式读回来的是缓存里那份，卡真写坏了也看不出来。
    （缓存里还没写到盘上的部分，Windows 会先写下去再读，所以读到的一定是盘上的内容。）"""

    def __init__(self, path: str) -> None:
        self._handle = _k32.CreateFileW(str(path), 0x80000000, 0x1 | 0x2, None, 3, FILE_FLAG_NO_BUFFERING, None)
        if self._handle in (_INVALID, None):
            raise ctypes.WinError(ctypes.get_last_error(), str(path))
        self._size = CHUNK + 2 * ALIGN
        self._buffer = _k32.VirtualAlloc(None, self._size, _MEM_COMMIT_RESERVE, _PAGE_READWRITE)   # 按页对齐
        if not self._buffer:
            _k32.CloseHandle(self._handle)
            raise MemoryError

    def _read_aligned(self, offset: int, length: int) -> bytes:
        if not _k32.SetFilePointerEx(self._handle, offset, None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        got = wintypes.DWORD(0)
        if not _k32.ReadFile(self._handle, self._buffer, length, ctypes.byref(got), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(self._buffer, got.value)

    def read_at(self, offset: int, length: int) -> bytes:
        """位置和长度不用对齐。读到文件末尾就返回少一些。"""
        parts = []
        while length > 0:
            start = offset // ALIGN * ALIGN
            take = min(length, CHUNK)
            end = -(-(offset + take) // ALIGN) * ALIGN
            data = self._read_aligned(start, end - start)[offset - start:offset - start + take]
            parts.append(data)
            if len(data) < take:
                break
            offset += take
            length -= take
        return b"".join(parts)

    def close(self) -> None:
        if self._buffer:
            _k32.VirtualFree(self._buffer, 0, _MEM_RELEASE)
            self._buffer = None
        if self._handle:
            _k32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> "UncachedFile":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def make_sparse(device: FileDevice, size: int) -> bool:
    """把刚建的空文件设成稀疏文件，再定好大小：没写过的地方不占磁盘，读出来是零。
    文件系统不支持（比如 exFAT）时返回 False，文件照样能用，只是会占满整个大小。"""
    handle = msvcrt.get_osfhandle(device._fd)
    returned = wintypes.DWORD(0)
    sparse = bool(_k32.DeviceIoControl(handle, FSCTL_SET_SPARSE, None, 0, None, 0, ctypes.byref(returned), None))
    # 不能用 os.ftruncate：Windows 上它靠一路写零来把文件变长，稀疏就白设了
    if not _k32.SetFilePointerEx(handle, size, None, 0) or not _k32.SetEndOfFile(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    device.size = size
    return sparse


def copy(source, source_offset: int, target, target_offset: int, length: int, progress=lambda done: None,
         should_stop=lambda: False, start_at: int = 0, flush: bool = True) -> str:
    """搬 length 个字节，返回搬过去的内容的 SHA-256。start_at 用来接着上次停下的地方搬（这时不算校验值）。
    flush=False 时搬完不立刻写盘，连着搬很多段时由调用的地方最后统一写盘。"""
    digest = hashlib.sha256()
    done = start_at
    while done < length:
        if should_stop():
            raise Cancelled
        size = min(CHUNK, length - done)
        data = source.read_at(source_offset + done, size)
        if len(data) != size:
            raise OSError("读到一半读不出来了，卡可能松了或者有坏块")
        target.write_at(target_offset + done, data)
        digest.update(data)
        done += size
        progress(done)
    if flush:
        target.flush()
    return digest.hexdigest()


def checksum(device, offset: int, length: int, progress=lambda done: None, should_stop=lambda: False) -> str:
    digest = hashlib.sha256()
    done = 0
    while done < length:
        if should_stop():
            raise Cancelled
        size = min(CHUNK, length - done)
        data = device.read_at(offset + done, size)
        if len(data) != size:
            raise OSError("核对时读不出来，卡可能松了或者有坏块")
        digest.update(data)
        done += size
        progress(done)
    return digest.hexdigest()
