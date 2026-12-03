"""图片的编码和解码，只用标准库。

像素统一用 RGBA 的 bytes：每个像素 4 个字节，从上到下、从左到右排。
页面上的裁剪、缩放都在 WebView 的 canvas 里做好，交到这里的已经是目标大小的像素；
这里只负责把它们写成 Switch 那边要的格式（BMP、大气层开机画面），以及把卡上现有的图读出来给页面看。
"""

from __future__ import annotations

import base64
import math
import struct
import zlib
from array import array


class ImageError(ValueError):
    """图片格式不对或者读不懂，内容是给用户看的话。"""


def _words(rgba: bytes) -> array:
    """把像素当成一串 32 位整数，按像素整块搬动（旋转、缩小）时用。"""
    words = array("I")
    words.frombytes(rgba)
    return words


def check_size(rgba: bytes, w: int, h: int) -> None:
    if w <= 0 or h <= 0 or len(rgba) != w * h * 4:
        raise ImageError("图片数据不完整")


def opaque(rgba: bytes) -> bytes:
    """全部改成不透明。开机画面和背景不该有透明的地方，hekate 的界面会真的把透明部分透出去。"""
    out = bytearray(rgba)
    out[3::4] = b"\xff" * (len(out) // 4)
    return bytes(out)


def swap_rb(pixels: bytes) -> bytes:
    """RGBA 和 BGRA 互换（红蓝两个通道对调）。"""
    out = bytearray(pixels)
    out[0::4], out[2::4] = pixels[2::4], pixels[0::4]
    return bytes(out)


def rotate_ccw(rgba: bytes, w: int, h: int) -> tuple[bytes, int, int]:
    """逆时针转 90 度：横屏 w×h 变成竖屏 h×w。

    Switch 的屏幕是竖着装的，hekate 开机图和大气层开机画面都要先做成横屏，再逆时针转 90 度存。
    转完后第 r 行就是原图从右往左数第 r 列（从上往下读）。"""
    check_size(rgba, w, h)
    words = _words(rgba)
    return b"".join(words[w - 1 - r::w].tobytes() for r in range(w)), h, w


def rotate_cw(rgba: bytes, w: int, h: int) -> tuple[bytes, int, int]:
    """顺时针转 90 度，是 rotate_ccw 的反向：把卡上竖着存的图转回横屏给人看。"""
    check_size(rgba, w, h)
    words = _words(rgba)
    return b"".join(words[c::w][::-1].tobytes() for c in range(w)), h, w


# ======== BMP ========

BMP_HEADER = 54                     # 14 字节文件头 + 40 字节信息头
_BI_RGB, _BI_BITFIELDS = 0, 3
_STANDARD_MASKS = (0x00FF0000, 0x0000FF00, 0x000000FF)


def encode_bmp(rgba: bytes, w: int, h: int) -> bytes:
    """32 位 BMP，行从下往上存（BMP 的默认方向）。

    hekate 只认 32 位 BMP，并且按文件头里写的文件大小读数据，所以文件大小一定要写对。"""
    check_size(rgba, w, h)
    bgra = swap_rb(rgba)
    row = w * 4
    pixels = b"".join(bgra[(h - 1 - y) * row:(h - y) * row] for y in range(h))
    header = struct.pack("<2sIHHI", b"BM", BMP_HEADER + len(pixels), 0, 0, BMP_HEADER)
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 32, _BI_RGB, len(pixels), 2835, 2835, 0, 0)
    return header + info + pixels


def decode_bmp(data: bytes) -> tuple[bytes, int, int]:
    """读 24 位和 32 位、不压缩的 BMP（hekate 用的就是这种），返回 RGBA。

    32 位 BMP 的透明通道照原样保留。很多软件存 32 位 BMP 时透明通道全是 0（意思是"没用到"），
    这种当成完全不透明，不然整张图都看不见。"""
    if len(data) < BMP_HEADER or data[:2] != b"BM":
        raise ImageError("不是 BMP 图片")
    offset = struct.unpack_from("<I", data, 10)[0]
    dib = struct.unpack_from("<I", data, 14)[0]
    if dib < 40:
        raise ImageError("这种 BMP 太老了，读不了")
    w, raw_h, planes, bpp, compression = struct.unpack_from("<iiHHI", data, 18)
    h = abs(raw_h)
    if w <= 0 or h == 0 or planes != 1:
        raise ImageError("BMP 的尺寸不对")
    if bpp not in (24, 32):
        raise ImageError(f"只能读 24 位和 32 位的 BMP，这张是 {bpp} 位")
    if compression == _BI_BITFIELDS and bpp == 32:
        # 颜色掩码紧跟在 40 字节的信息头后面；更新的信息头（V4、V5）里也正好在这个位置
        if struct.unpack_from("<III", data, BMP_HEADER) != _STANDARD_MASKS:
            raise ImageError("这张 BMP 的颜色排列方式读不了")
    elif compression != _BI_RGB:
        raise ImageError("这张 BMP 是压缩过的，读不了")
    stride = (w * bpp + 31) // 32 * 4
    if offset + stride * h > len(data):
        raise ImageError("BMP 文件不完整")
    rows = []
    for y in range(h):
        src_y = y if raw_h < 0 else h - 1 - y          # 正数高度表示从下往上存
        line = data[offset + src_y * stride: offset + src_y * stride + stride]
        if bpp == 32:
            rows.append(line[:w * 4])
        else:
            out = bytearray(w * 4)
            out[0::4], out[1::4], out[2::4] = line[0:w * 3:3], line[1:w * 3:3], line[2:w * 3:3]
            out[3::4] = b"\xff" * w
            rows.append(bytes(out))
    pixels = b"".join(rows)
    rgba = swap_rb(pixels)          # 24 位那几行已经是 BGRA，换完正好是 RGBA
    if bpp == 32 and not any(rgba[3::4]):
        rgba = opaque(rgba)
    return rgba, w, h


# ======== PNG：只用来给页面看缩略图 ========

def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def encode_png(rgba: bytes, w: int, h: int) -> bytes:
    check_size(rgba, w, h)
    row = w * 4
    raw = b"".join(b"\x00" + rgba[y * row:(y + 1) * row] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(raw, 6)) + _chunk(b"IEND", b""))


def shrink(rgba: bytes, w: int, h: int, max_w: int, max_h: int) -> tuple[bytes, int, int]:
    """缩小到不超过 max_w×max_h，隔几个像素取一个。只用来做缩略图，不讲究画质。"""
    check_size(rgba, w, h)
    step = max(1, math.ceil(w / max_w), math.ceil(h / max_h))
    if step == 1:
        return rgba, w, h
    words = _words(rgba)
    rows = [words[y * w:(y + 1) * w:step] for y in range(0, h, step)]
    return b"".join(r.tobytes() for r in rows), len(rows[0]), len(rows)


def data_uri(mime: str, data: bytes) -> str:
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def thumbnail(rgba: bytes, w: int, h: int, max_w: int = 480, max_h: int = 480) -> dict:
    small, sw, sh = shrink(rgba, w, h, max_w, max_h)
    return {"src": data_uri("image/png", encode_png(small, sw, sh)), "w": w, "h": h}


# ======== JPEG：主题背景直接用页面编好的 JPEG，这里只看它的尺寸 ========

_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def jpeg_size(data: bytes) -> tuple[int, int]:
    """JPEG 的宽和高。不是 JPEG 或者读不到尺寸就报错。"""
    if data[:3] != b"\xff\xd8\xff":
        raise ImageError("不是 JPEG 图片")
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ImageError("JPEG 文件已损坏")
        marker = data[i + 1]
        if marker == 0xFF:              # 填充字节
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack_from(">H", data, i + 2)[0]
        if marker in _SOF and i + 9 <= len(data):
            h, w = struct.unpack_from(">HH", data, i + 5)
            return w, h
        i += 2 + length
    raise ImageError("读不到 JPEG 的尺寸")


# ======== DDS：旧主题里的背景是 DXT1/DXT5 压缩的 DDS ========

_RGB565 = None


def _rgb565_table() -> list[tuple[int, int, int]]:
    global _RGB565
    if _RGB565 is None:
        _RGB565 = [(((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31) for c in range(65536)]
    return _RGB565


def _color_block(block: bytes, offset: int, four_color: bool) -> list[bytes]:
    """一个 4×4 色块的颜色部分（8 字节），返回 16 个像素的 RGBA（从左到右、从上到下）。"""
    table = _rgb565_table()
    c0, c1, bits = struct.unpack_from("<HHI", block, offset)
    r0, g0, b0 = table[c0]
    r1, g1, b1 = table[c1]
    if four_color or c0 > c1:
        palette = [bytes((r0, g0, b0, 255)), bytes((r1, g1, b1, 255)),
                   bytes(((2 * r0 + r1) // 3, (2 * g0 + g1) // 3, (2 * b0 + b1) // 3, 255)),
                   bytes(((r0 + 2 * r1) // 3, (g0 + 2 * g1) // 3, (b0 + 2 * b1) // 3, 255))]
    else:
        palette = [bytes((r0, g0, b0, 255)), bytes((r1, g1, b1, 255)),
                   bytes(((r0 + r1) // 2, (g0 + g1) // 2, (b0 + b1) // 2, 255)), b"\x00\x00\x00\x00"]
    return [palette[(bits >> (2 * i)) & 3] for i in range(16)]


def _alpha_block(block: bytes, offset: int) -> list[int]:
    a0, a1 = block[offset], block[offset + 1]
    bits = int.from_bytes(block[offset + 2:offset + 8], "little")
    if a0 > a1:
        values = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
    else:
        values = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
    return [values[(bits >> (3 * i)) & 7] for i in range(16)]


def decode_dds(data: bytes) -> tuple[bytes, int, int]:
    """读 DXT1、DXT5 和 32 位不压缩的 DDS，返回 RGBA。"""
    if len(data) < 128 or data[:4] != b"DDS ":
        raise ImageError("不是 DDS 图片")
    h, w = struct.unpack_from("<II", data, 12)
    flags, fourcc, bits = struct.unpack_from("<I4sI", data, 80)
    start = 128
    if fourcc == b"DX10":
        dxgi = struct.unpack_from("<I", data, 128)[0]
        start = 148
        fourcc = {71: b"DXT1", 72: b"DXT1", 77: b"DXT5", 78: b"DXT5"}.get(dxgi, b"????")
    if w <= 0 or h <= 0 or w > 8192 or h > 8192:
        raise ImageError("DDS 的尺寸不对")
    if fourcc in (b"DXT1", b"DXT5"):
        block_size = 8 if fourcc == b"DXT1" else 16
        bw, bh = (w + 3) // 4, (h + 3) // 4
        if start + bw * bh * block_size > len(data):
            raise ImageError("DDS 文件不完整")
        out = bytearray(bw * 4 * bh * 4 * 4)
        row = bw * 4 * 4
        offset = start
        for by in range(bh):
            for bx in range(bw):
                if block_size == 8:
                    pixels = _color_block(data, offset, False)
                else:
                    alpha = _alpha_block(data, offset)
                    pixels = [p[:3] + bytes((a,)) for p, a in zip(_color_block(data, offset + 8, True), alpha)]
                offset += block_size
                base = by * 4 * row + bx * 16
                for y in range(4):
                    out[base + y * row: base + y * row + 16] = b"".join(pixels[y * 4:y * 4 + 4])
        full_w = bw * 4
        pixels = b"".join(bytes(out[y * full_w * 4:y * full_w * 4 + w * 4]) for y in range(h))
        return pixels, w, h
    if not (flags & 0x4) and bits == 32:            # 不压缩的 32 位
        masks = struct.unpack_from("<IIII", data, 92)
        size = w * h * 4
        if start + size > len(data):
            raise ImageError("DDS 文件不完整")
        raw = data[start:start + size]
        if masks[:3] == _STANDARD_MASKS:
            return swap_rb(raw), w, h
        if masks[:3] == (0x000000FF, 0x0000FF00, 0x00FF0000):
            return bytes(raw), w, h
    raise ImageError("这种 DDS 格式读不了")
