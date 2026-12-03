"""大气层开机画面：存在 atmosphere/package3 里的一段，用 fusee 引导时显示。

做法和大气层自带的 utilities/insert_splash_screen.py 一样，直接改编译好的 package3，不用重新编译：
1280×720 的横屏图逆时针转成 720×1280，每行补到 768 个像素宽，按 BGRA 存进 0x400000 开始的 0x3C0000 字节。

package3 的文件头里没有登记开机画面的位置，它固定在 kip 之后、fusee（0x7C0000）之前。
写之前先核对文件头：格式、大小、fusee 的位置，以及其他内容都在开机画面之前结束。对不上就不写。
"""

from __future__ import annotations

import hashlib
import os
import struct

from core import images

PATH = "atmosphere/package3"
FILE_SIZE = 0x800000
OFFSET = 0x400000
SIZE = 0x3C0000
FUSEE_OFFSET = OFFSET + SIZE
WIDTH, HEIGHT = 1280, 720           # 给人看的横屏尺寸
STRIDE = 768                        # 竖屏每行存 768 个像素，后面 48 个是空的
HEADER_SIZE = 0x800
CONTENT_TABLE = 0x40
CONTENT_ENTRY = 0x20
MAX_ENTRIES = (0x400 - CONTENT_TABLE) // CONTENT_ENTRY


def problem(header: bytes, file_size: int) -> str | None:
    """这个 package3 能不能写开机画面；不能的话返回原因。"""
    if header[:4] != b"PK31":
        return "atmosphere/package3 不是大气层的 package3，可能已损坏"
    if file_size != FILE_SIZE or struct.unpack_from("<I", header, 0x24)[0] != FILE_SIZE:
        return "atmosphere/package3 的大小不对，可能已损坏，或者是这个工具不认识的新版本"
    table, count = struct.unpack_from("<II", header, 0x2C)
    if table != CONTENT_TABLE or not 0 < count <= MAX_ENTRIES:
        return "atmosphere/package3 的结构和预期不同，为了安全没有写入"
    fusee = False
    for i in range(count):
        start, size, _, _, _, _, _, name = struct.unpack_from("<IIBBBBI16s", header, table + i * CONTENT_ENTRY)
        name = name.rstrip(b"\0")
        if name == b"fusee":
            fusee = start == FUSEE_OFFSET
        elif start < FUSEE_OFFSET and start + size > OFFSET:     # 和开机画面那一段有重叠
            return "atmosphere/package3 的内容已经占到开机画面的位置，为了安全没有写入"
    if not fusee:
        return "atmosphere/package3 的结构和预期不同，为了安全没有写入"
    return None


def check(path: str) -> str | None:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            header = f.read(HEADER_SIZE)
    except FileNotFoundError:
        return "卡上没有大气层（找不到 atmosphere/package3）"
    except OSError as exc:
        return f"读不了 atmosphere/package3（{exc.strerror or exc}）"
    return problem(header, size)


def read_region(path: str) -> bytes:
    with open(path, "rb") as f:
        f.seek(OFFSET)
        region = f.read(SIZE)
    if len(region) != SIZE:
        raise OSError("atmosphere/package3 不完整")
    return region


def write_region(path: str, region: bytes) -> None:
    if len(region) != SIZE:
        raise ValueError("开机画面的数据大小不对")
    with open(path, "r+b") as f:
        f.seek(OFFSET)
        f.write(region)
        f.flush()
        os.fsync(f.fileno())


def region_hash(region: bytes) -> str:
    return hashlib.sha256(region).hexdigest()


def encode(rgba: bytes) -> bytes:
    """1280×720 横屏 RGBA → package3 里那一段。"""
    images.check_size(rgba, WIDTH, HEIGHT)
    portrait, pw, ph = images.rotate_ccw(images.opaque(rgba), WIDTH, HEIGHT)
    bgra = images.swap_rb(portrait)
    pad = bytes((STRIDE - pw) * 4)
    row = pw * 4
    return b"".join(bgra[r * row:(r + 1) * row] + pad for r in range(ph))


def decode(region: bytes) -> bytes:
    """package3 里那一段 → 1280×720 横屏 RGBA。"""
    if len(region) != SIZE:
        raise ValueError("开机画面的数据大小不对")
    pw, ph = HEIGHT, WIDTH
    row, stride = pw * 4, STRIDE * 4
    portrait = b"".join(region[r * stride:r * stride + row] for r in range(ph))
    rgba, _, _ = images.rotate_cw(images.swap_rb(portrait), pw, ph)
    return images.opaque(rgba)
