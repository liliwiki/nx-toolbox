"""主题文件用到的几种打包格式：ZIP（新格式）、SARC 以及包在外面的 Yaz0 压缩（旧格式）。

NXThemes Installer 从 v17（2026 年 5 月）开始认 ZIP 格式的 .nxtheme，之前只认 SZS（Yaz0 压缩的 SARC）。
它读 SZS 时先看是不是 Yaz0，是就解压，不是就直接当 SARC 读。
"""

from __future__ import annotations

import io
import struct
import zipfile


class ArchiveError(ValueError):
    """文件读不懂，内容是给用户看的话。"""


Files = list[tuple[str, bytes]]


# ======== Yaz0 ========

def is_yaz0(data: bytes) -> bool:
    return len(data) >= 16 and data[:4] == b"Yaz0"


def yaz0_decode(data: bytes) -> bytes:
    if not is_yaz0(data):
        raise ArchiveError("不是 Yaz0 压缩的文件")
    size = struct.unpack_from(">I", data, 4)[0]
    out = bytearray(size)
    src, dst, end = 16, 0, len(data)
    try:
        while dst < size:
            flags = data[src]
            src += 1
            for bit in range(7, -1, -1):
                if dst >= size:
                    break
                if flags >> bit & 1:                        # 原样一个字节
                    out[dst] = data[src]
                    src += 1
                    dst += 1
                    continue
                b1, b2 = data[src], data[src + 1]           # 往回引用一段已经解出来的内容
                src += 2
                distance = ((b1 & 0x0F) << 8 | b2) + 1
                count = b1 >> 4
                if count == 0:
                    count = data[src] + 0x12
                    src += 1
                else:
                    count += 2
                start = dst - distance
                if start < 0:
                    raise ArchiveError("Yaz0 数据已损坏")
                count = min(count, size - dst)
                if distance >= count:
                    out[dst:dst + count] = out[start:start + count]
                else:                                       # 引用和正在写的部分重叠：就是把前面那几个字节一直重复
                    pattern = bytes(out[start:dst])
                    out[dst:dst + count] = (pattern * (count // distance + 1))[:count]
                dst += count
            if src > end:
                raise IndexError
    except IndexError:
        raise ArchiveError("Yaz0 数据不完整") from None
    return bytes(out)


def yaz0_encode(data: bytes) -> bytes:
    """不真的压缩，只按 Yaz0 的格式存：每 8 个字节前加一个全 1 的标记字节。

    安装器用的是标准的 Yaz0 解码，这样存它照样能读；主题文件本来就不大，不值得为了省空间写一个压缩器。"""
    header = b"Yaz0" + struct.pack(">I", len(data)) + bytes(8)
    out = bytearray(header)
    for i in range(0, len(data), 8):
        out.append(0xFF)
        out += data[i:i + 8]
    return bytes(out)


# ======== SARC ========

SARC_HASH_KEY = 0x65
SARC_ALIGN = 0x80


def sarc_hash(name: str) -> int:
    value = 0
    for byte in name.encode("utf-8"):
        value = (value * SARC_HASH_KEY + byte) & 0xFFFFFFFF
    return value


def sarc_read(data: bytes) -> Files:
    if len(data) < 0x14 or data[:4] != b"SARC":
        raise ArchiveError("不是 SARC 文件")
    order = ">" if data[6:8] == b"\xfe\xff" else "<"
    header_len, _, _, data_start = struct.unpack_from(order + "HHII", data, 4)
    sfat = header_len
    if data[sfat:sfat + 4] != b"SFAT":
        raise ArchiveError("SARC 文件已损坏")
    sfat_len, count = struct.unpack_from(order + "HH", data, sfat + 4)
    nodes = sfat + sfat_len
    sfnt = nodes + count * 16
    if data[sfnt:sfnt + 4] != b"SFNT":
        raise ArchiveError("SARC 文件已损坏")
    names_start = sfnt + struct.unpack_from(order + "H", data, sfnt + 4)[0]
    files = []
    for i in range(count):
        _, attr, begin, end = struct.unpack_from(order + "IIII", data, nodes + i * 16)
        if attr >> 24 != 1:
            name = f"{i:04d}.bin"                           # 没有名字的文件，主题里不会有
        else:
            at = names_start + (attr & 0xFFFF) * 4
            name = data[at:data.index(b"\0", at)].decode("utf-8", "replace")
        if data_start + end > len(data) or begin > end:
            raise ArchiveError("SARC 文件不完整")
        files.append((name, bytes(data[data_start + begin:data_start + end])))
    return files


def _align(value: int, to: int) -> int:
    return (value + to - 1) // to * to


def sarc_write(files: Files) -> bytes:
    """小端序的 SARC。文件按名字的哈希排好（读的一方用二分查找）。"""
    entries = sorted(files, key=lambda f: sarc_hash(f[0]))
    names = bytearray()
    name_offsets = []
    for name, _ in entries:
        name_offsets.append(len(names) // 4)
        names += name.encode("utf-8") + b"\0"
        names += bytes(_align(len(names), 4) - len(names))
    sfat = struct.pack("<4sHHI", b"SFAT", 0x0C, len(entries), SARC_HASH_KEY)
    blobs = bytearray()
    for (name, blob), name_offset in zip(entries, name_offsets):
        blobs += bytes(_align(len(blobs), SARC_ALIGN) - len(blobs))
        sfat += struct.pack("<IIII", sarc_hash(name), 0x01000000 | name_offset, len(blobs), len(blobs) + len(blob))
        blobs += blob
    sfnt = struct.pack("<4sHH", b"SFNT", 0x08, 0) + bytes(names)
    data_start = _align(0x14 + len(sfat) + len(sfnt), SARC_ALIGN)
    head = 0x14 + len(sfat) + len(sfnt)
    total = data_start + len(blobs)
    header = struct.pack("<4sHHIIHH", b"SARC", 0x14, 0xFEFF, total, data_start, 0x0100, 0)
    return header + sfat + sfnt + bytes(data_start - head) + bytes(blobs)


# ======== ZIP ========

def is_zip(data: bytes) -> bool:
    return len(data) >= 4 and data[:2] == b"PK"


def zip_read(data: bytes) -> Files:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as bundle:
            return [(info.filename, bundle.read(info)) for info in bundle.infolist() if not info.is_dir()]
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, EOFError) as exc:
        raise ArchiveError("主题文件已损坏（ZIP 读不了）") from exc


def zip_write(files: Files) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for name, blob in files:
            bundle.writestr(name, blob)
    return buffer.getvalue()
