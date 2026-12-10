"""换卡的整个过程：看旧卡、把旧卡存到电脑、写新卡。

旧卡全程只读。两个读卡器时旧卡直接当来源；只有一个读卡器时先把旧卡存到电脑上的一个文件夹，
换上新卡后再拿这个文件夹当来源。两种来源对"写新卡"来说是一样的。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from core import clone, disk, emucfg, emufile, fat32, layout, userfs
from core.layout import ALIGN_SECTORS, BOOT_SECTORS, MB_SECTORS, SECTOR, Card, Partition, RawEmummc
from core.xts import Xts
from nxsdk import api

SKIP_NAMES = {"system volume information", "$recycle.bin"}     # Windows 自己放在卡上的，不搬
CLUSTER = fat32.CLUSTER_BYTES
FAT_SLACK = 64 * 1024 * 1024          # 给 FAT 表和对齐留的余量
FAT_OVERHEAD = 1.002
COPY_CHUNK = 4 * 1024 * 1024
RANGE_MERGE = 1024 * 1024             # 只复制有内容的部分时，两段之间空得不到 1 MB 就连着复制，少来回跳
MANIFEST = "manifest.json"
FILES_DIR = "files"
_KEEP_ATTRS = 0x1 | 0x2 | 0x4 | 0x20  # 只读、隐藏、系统、存档
_INVALID_ATTRS = 0xFFFFFFFF
STEP_SAVE_PARTS, STEP_SAVE_FILES, STEP_SAVE_VERIFY = "保存分区", "保存文件", "核对存到电脑的内容"
STEP_FORMAT, STEP_PARTS, STEP_FILES, STEP_VERIFY, STEP_FINISH = "给新卡分区", "写入分区", "复制文件", "核对文件", "收尾"

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
_k32.GetFileAttributesW.restype = ctypes.c_uint32
_k32.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]


class MigrateError(Exception):
    """文字直接给用户看。"""


# ---- 文件 ----

def _copy_attrs(source: str, target: str) -> None:
    """存档、隐藏这些属性要带过去：系统靠文件夹上的"存档"属性认拆分的大文件。"""
    attrs = _k32.GetFileAttributesW(source)
    if attrs != _INVALID_ATTRS:
        _k32.SetFileAttributesW(target, (attrs & _KEEP_ATTRS) or 0x80)


def walk(root: Path):
    """卡上的每个文件夹和文件：(相对路径, 是不是文件夹, 大小)。文件夹排在它里面的东西前面。"""
    stack = [""]
    while stack:
        rel = stack.pop()
        try:
            entries = sorted(os.scandir(root / rel), key=lambda e: e.name.lower())
        except OSError as exc:
            raise MigrateError(f"读不了卡上的文件夹 {rel or '/'}：{api.explain(exc)}") from exc
        for entry in entries:
            if not rel and entry.name.lower() in SKIP_NAMES:
                continue
            path = f"{rel}/{entry.name}" if rel else entry.name
            if entry.is_dir(follow_symlinks=False):
                yield path, True, 0
                stack.append(path)
            else:
                yield path, False, entry.stat(follow_symlinks=False).st_size


def measure(root: Path) -> dict:
    files = folders = size = need = 0
    for _, is_dir, length in walk(root):
        if is_dir:
            folders += 1
            need += CLUSTER
        else:
            files += 1
            size += length
            need += -(-length // CLUSTER) * CLUSTER          # 新卡用 64 KB 簇，小文件占得比原来多
    return {"files": files, "folders": folders, "bytes": size, "need": int(need * FAT_OVERHEAD) + FAT_SLACK}


def copy_tree(job, source: Path, target: Path, total: int, digests: dict | None, files: int = 0, skip: set[str] = frozenset()) -> int:
    """把 source 下的东西搬到 target 下。digests 不是 None 时记下每个文件的校验值，留着核对。files 是文件总数，显示用。
    skip 里的文件（相对路径，小写）不搬。"""
    done = count = 0
    folders = []
    for rel, is_dir, _ in walk(source):
        src, dst = source / rel, target / rel
        if rel.lower() in skip:
            continue
        if is_dir:
            dst.mkdir(parents=True, exist_ok=True)
            folders.append(rel)
            continue
        digest = hashlib.blake2b(digest_size=16) if digests is not None else None
        with open(src, "rb") as reader, open(dst, "wb") as writer:
            while True:
                job.check()
                data = reader.read(COPY_CHUNK)
                if not data:
                    break
                writer.write(data)
                if digest:
                    digest.update(data)
                done += len(data)
                job.progress(done / total if total else 1.0, _amount(done, total), rel, _nth(count, files, "个文件"))
        if not total:
            job.progress(1.0, "", rel, _nth(count, files, "个文件"))
        shutil.copystat(src, dst)
        _copy_attrs(str(src), str(dst))
        if digests is not None:
            digests[rel] = digest.hexdigest()
        count += 1
    for rel in reversed(folders):                               # 文件夹的属性最后设，里面的东西都放好了
        _copy_attrs(str(source / rel), str(target / rel))
    job.note(f"{count:,} 个文件，{_gb(total)}")
    return count


def verify_tree(job, root: Path, digests: dict, total: int, start: float = 0.0, share: float = 1.0, where: str = "新卡") -> None:
    """不走 Windows 的缓存把每个文件再读一遍，和复制时记下的校验值比。
    start、share：这一步的进度从哪里开始、占多少，前面还有别的要核对时用。"""
    done = 0
    for index, (rel, expected) in enumerate(digests.items()):
        digest = hashlib.blake2b(digest_size=16)
        try:
            with clone.UncachedFile(str(root / rel)) as reader:
                position = 0
                while True:
                    job.check()
                    data = reader.read_at(position, COPY_CHUNK)
                    if not data:
                        break
                    position += len(data)
                    digest.update(data)
                    done += len(data)
                    job.progress(start + share * (done / total if total else 1.0), _amount(done, total), rel,
                                 _nth(index, len(digests), "个文件"))
        except OSError as exc:
            raise MigrateError(f"核对时读不出 {rel}，{where}可能有问题") from exc
        if digest.hexdigest() != expected:
            raise MigrateError(f"{rel} 写到{where}之后内容对不上，{where}或读卡器可能有问题")
    job.note(f"{len(digests):,} 个文件都一致")


def _gb(n: int) -> str:
    return f"{n / 1073741824:.2f} GB"


def _nth(index: int, total: int, unit: str) -> str:
    return f"第 {index + 1:,} / {total:,} {unit}" if total else ""


def _part_label(kinds: list[str], index: int) -> str:
    """"虚拟系统"、"Linux" 这样的名字。同一种有好几个时带上序号。"""
    name = layout.KIND_NAMES[kinds[index]]
    same = [i for i, k in enumerate(kinds) if k == kinds[index]]
    return f"{name} {same.index(index) + 1}" if len(same) > 1 else name


def _amount(done: int, total: int) -> str:
    return f"{done / 1073741824:.2f} / {total / 1073741824:.2f} GB"


# ---- 卡的信息 ----

def _card_to_json(card: Card) -> dict:
    return {"total": card.total, "fat": asdict(card.fat), "extras": [asdict(p) for p in card.extras],
            "emummcs": [{"index": card.extras.index(e.partition), "sector": e.sector, "used": e.used} for e in card.emummcs],
            "mbr": card.mbr.hex(), "gpt_header": card.gpt_header.hex() if card.gpt_header else None,
            "gpt_entries": card.gpt_entries.hex() if card.gpt_entries else None}


def _card_from_json(data: dict) -> Card:
    extras = [Partition(**p) for p in data["extras"]]
    return Card(data["total"], Partition(**data["fat"]), extras,
                [RawEmummc(extras[e["index"]], e["sector"], e["used"]) for e in data["emummcs"]], bytes.fromhex(data["mbr"]),
                bytes.fromhex(data["gpt_header"]) if data["gpt_header"] else None,
                bytes.fromhex(data["gpt_entries"]) if data["gpt_entries"] else None)


def _copy_lengths(card: Card) -> list[int]:
    used = {e.partition: e.used for e in card.emummcs}
    return [used.get(p, p.size) for p in card.extras]


def _summary(card: Card, files: dict, root: Path | None, stored: list[int] | None = None) -> dict:
    """stored：每个分区存到电脑时真正要存的字节数（虚拟系统只存有内容的部分），不给就是整个分区。
    copy_bytes 是存到电脑最少要占的空间（能放稀疏文件时），full_bytes 是不能放稀疏文件时要占的。"""
    lengths = _copy_lengths(card)
    extras = [{"kind": card.kind(p), "name": p.name, "bytes": p.size * SECTOR, "used": n * SECTOR}
              for p, n in zip(card.extras, lengths)]
    kinds = emucfg.kinds(root) if root else {"raw": [], "file": []}
    full = files["bytes"] + sum(lengths) * SECTOR
    return {"files": files, "extras": extras, "emu_file": kinds["file"], "emu_raw": len(card.emummcs),
            "fat_bytes": card.fat.size * SECTOR,
            "copy_bytes": (files["bytes"] + sum(stored)) if stored is not None else full, "full_bytes": full,
            "min_bytes": (ALIGN_SECTORS + layout.span_sectors(card) + MB_SECTORS) * SECTOR + files["need"]}


def _open_user(source, index: int):
    """打开第 index 个分区里的 USER：(设备, 分区在设备上的起点, 虚拟系统在分区里的偏移扇区, 镜像, 加解密, 明文读写, 文件系统)。"""
    emu = next(e for e in source.card.emummcs if e.partition == source.card.extras[index])
    keys = userfs.read_keys(source.root)
    if not keys:
        raise userfs.UserError("卡上没有 switch/prod.keys")
    device, offset = source.open_part(index)
    inner = emu.sector - emu.partition.start
    base = offset + (inner + BOOT_SECTORS) * SECTOR
    nand = userfs.read_nand(device, base)
    xts = Xts(*keys)
    plain = userfs.Plain(device, base + nand.user_start * SECTOR, xts)
    return device, offset, inner, nand, xts, plain, userfs.read_fat(plain)


def _round_mb(sectors: int) -> int:
    return -(-sectors // MB_SECTORS) * MB_SECTORS


def file_emu_details(root: Path) -> list[dict]:
    """每个文件形式的虚拟系统。bytes 是镜像文件（00、01……）加起来的大小，BOOT0、BOOT1 不算。"""
    return [{"name": name, "bytes": sum(path.stat().st_size for path in emufile.gpp_paths(emufile.emmc_dir(root, name)))}
            for name in emucfg.kinds(root)["file"]]


def groups(card: Card, files: list[dict]) -> list[dict]:
    """页面上一行一个：分区式虚拟系统各一行、Linux 一行、Android 的那些分区合成一行、文件式虚拟系统各一行。都原样搬。"""
    kinds = [card.kind(p) for p in card.extras]
    android = [i for i, kind in enumerate(kinds) if kind == "android"]
    many_emu = kinds.count("emummc") > 1
    out = []
    for index, part in enumerate(card.extras):
        kind = kinds[index]
        if kind == "android":
            if index != android[0]:
                continue
            out.append({"id": "android", "kind": "android", "indices": android,
                        "label": "Android" + (f"（{len(android)} 个分区）" if len(android) > 1 else ""),
                        "bytes": sum(card.extras[i].size for i in android) * SECTOR})
        elif kind == "linux":
            out.append({"id": f"p{index}", "kind": "linux", "indices": [index], "label": _part_label(kinds, index),
                        "bytes": part.size * SECTOR})
        else:
            number = f" {[i for i, k in enumerate(kinds) if k == 'emummc'].index(index) + 1}" if many_emu else ""
            out.append({"id": f"p{index}", "kind": "emummc", "indices": [index], "label": f"虚拟系统{number}（分区式）",
                        "bytes": part.size * SECTOR})
    for detail in files:
        out.append({"id": "f:" + detail["name"], "kind": "emufile", "indices": [], "name": detail["name"],
                    "label": f"虚拟系统（文件式 · {detail['name']}）", "bytes": detail["bytes"]})
    return out


def _find_disk(number: int) -> dict:
    info = next((d for d in disk.list_disks() if d["number"] == number), None)
    if info is None:
        raise MigrateError("找不到这张卡了，可能被拔掉了")
    return info


def _fat_root(number: int, card: Card) -> Path:
    letter = next((v["letter"] for v in disk.volumes()
                   if v["disk"] == number and v["offset"] == card.fat.start * SECTOR and v["letter"]), None)
    if not letter:
        raise MigrateError("Windows 没有给这张卡的 FAT32 分区分配盘符，拔下来重新插一次试试")
    return Path(letter)


def inspect(number: int) -> dict:
    """看一张旧卡：有哪些分区、文件有多少、新卡至少要多大。"""
    info = _find_disk(number)
    source = DiskSource(number)
    try:
        stored = [sum(size for _, size in r) for r in _save_ranges(source, source.card)]
        return {"number": number, "name": info["name"], "size": info["size"], "letter": str(source.root),
                **_summary(source.card, measure(source.root), source.root, stored),
                "parts": groups(source.card, file_emu_details(source.root))}
    finally:
        source.close()


# ---- 来源 ----

class DiskSource:
    def __init__(self, number: int) -> None:
        info = _find_disk(number)
        self.number, self.name = number, info["name"]
        self._device = disk.open_disk(number, info["size"])
        self.card = layout.scan(self._device)
        self.root = _fat_root(number, self.card)

    def open_part(self, index: int):
        return self._device, self.card.extras[index].start * SECTOR

    def close(self) -> None:
        self._device.close()


class StagedSource:
    """存在电脑上的旧卡：manifest.json + 每个分区一个文件 + files 文件夹。"""
    number = None

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.manifest = read_stage(self.folder)
        if not self.manifest or not self.manifest.get("complete"):
            raise MigrateError("电脑上没有存好的旧卡内容")
        self.name = self.manifest["name"]
        self.card = _card_from_json(self.manifest["card"])
        self.root = self.folder / FILES_DIR
        self._open = []

    def open_part(self, index: int):
        device = clone.FileDevice(str(self.folder / f"part_{index}.bin"))
        self._open.append(device)
        return device, 0

    def close(self) -> None:
        for device in self._open:
            device.close()


def read_stage(folder: Path) -> dict | None:
    try:
        return json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def stage_summary(folder: Path) -> dict | None:
    manifest = read_stage(folder)
    if not manifest or not manifest.get("complete"):
        return None
    card = _card_from_json(manifest["card"])
    summary = _summary(card, manifest["files"], Path(folder) / FILES_DIR,
                       [sum(size for _, size in stored_ranges(card, i, manifest)) for i in range(len(card.extras))])
    if not disk.folder_volume(folder)["sparse"]:
        summary["copy_bytes"] = summary["full_bytes"]          # 存在不能放稀疏文件的盘上，占满了整个分区的大小
    return {"name": manifest["name"], "size": manifest["size"], "saved_at": manifest["saved_at"], **summary,
            "parts": groups(card, manifest.get("file_details", []))}


def discard_stage(folder: Path) -> None:
    folder = Path(folder)
    if (folder / MANIFEST).is_file() or not folder.exists() or not any(folder.iterdir()):
        shutil.rmtree(folder, ignore_errors=True)


# ---- 存到电脑 ----

def save_steps(summary: dict, verify: bool = False) -> list[str]:
    return ([STEP_SAVE_PARTS] if summary["extras"] else []) + [STEP_SAVE_FILES] + ([STEP_SAVE_VERIFY] if verify else [])


def stage_problem(folder: Path) -> str | None:
    """这个位置能不能用来存旧卡。FAT32 放不下 4 GB 以上的文件，分区文件一般都比这大。"""
    fs = disk.folder_volume(folder)["fs"].upper()
    if fs in ("FAT32", "FAT"):
        return "这个位置所在的盘是 FAT32 格式，放不下超过 4 GB 的文件。请换到电脑硬盘上，或者 NTFS、exFAT 格式的盘上"
    return None


def stage_need(summary: dict, folder: Path) -> int:
    """存这张卡要占电脑多少空间。能放稀疏文件的盘（NTFS）只占有内容的部分，不能的要占满整个分区。"""
    sparse = disk.folder_volume(folder)["sparse"]
    return summary["copy_bytes"] if sparse else summary["full_bytes"]


def _save_ranges(source, card: Card) -> list[list[tuple[int, int]]]:
    """每个分区要存的几段：分区式虚拟系统读得了 USER 就只存有内容的部分，其他的整个存。"""
    out = []
    for index, length in enumerate(_copy_lengths(card)):
        ranges = [(0, length * SECTOR)]
        if card.kind(card.extras[index]) == "emummc":
            try:
                ranges = used_ranges(source, index, length)
            except userfs.UserError:
                pass
        out.append(ranges)
    return out


def save(job, number: int, folder: Path, verify: bool = False) -> dict:
    """把旧卡存到电脑。verify 时存完把电脑上的每个分区和文件不走缓存再读一遍，和卡上读到的比对。
    分区存成和分区一样大的文件，分区式虚拟系统只写有内容的部分，空的地方在 NTFS 上不占空间（稀疏文件）。"""
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()) and not (folder / MANIFEST).is_file():
        raise MigrateError("存放的文件夹里已经有别的东西了，请换一个空文件夹")
    problem = stage_problem(folder)
    if problem:
        raise MigrateError(problem)
    shutil.rmtree(folder, ignore_errors=True)
    source = DiskSource(number)
    try:
        files = measure(source.root)
        lengths = _copy_lengths(source.card)
        ranges = _save_ranges(source, source.card)
        stored = [sum(size for _, size in r) for r in ranges]
        sparse = disk.folder_volume(folder)["sparse"]
        need = files["bytes"] + (sum(stored) if sparse else sum(lengths) * SECTOR)
        folder.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(folder).free
        if free < need + FAT_SLACK:
            raise MigrateError(f"电脑上这个位置只剩 {free / 1073741824:.1f} GB，存旧卡需要 {need / 1073741824:.1f} GB")
        manifest = {"version": 2, "complete": False, "name": source.name, "size": _find_disk(number)["size"],
                    "saved_at": time.time(), "card": _card_to_json(source.card), "files": files,
                    "file_details": file_emu_details(source.root),
                    "ranges": [[list(r) for r in part] for part in ranges], "digests": []}
        (folder / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        total = max(1, sum(stored))
        done = 0
        kinds = [source.card.kind(p) for p in source.card.extras]
        if lengths:
            job.step(STEP_SAVE_PARTS)
        for index, length in enumerate(lengths):
            path = folder / f"part_{index}.bin"
            path.write_bytes(b"")
            target = clone.FileDevice(str(path), writable=True, size=0)
            device, offset = source.open_part(index)
            partial = stored[index] < length * SECTOR

            def tick(part, count, size, base=done, label=f"{_part_label(kinds, index)} · {_gb(length * SECTOR)}", index=index,
                     how="只存有内容的部分" if partial else "复制到电脑"):
                job.check()
                job.progress((base + part * stored[index]) / total, _amount(count, size), label,
                             f"第 {index + 1} / {len(lengths)} 个分区 · {how}")

            try:
                clone.make_sparse(target, length * SECTOR)
                digests = copy_ranges(device, offset, target, 0, ranges[index], tick)
            finally:
                target.close()
            manifest["digests"].append(digests)
            done += stored[index]
        if lengths:
            skipped = sum(lengths) * SECTOR - sum(stored)
            job.note(f"{len(lengths)} 个分区，{_gb(sum(stored))}" + (f"（空着的 {_gb(skipped)} 没有存）" if skipped >= MB_SECTORS * SECTOR else ""))
        job.step(STEP_SAVE_FILES)
        digests = {} if verify else None
        copy_tree(job, source.root, folder / FILES_DIR, files["bytes"], digests, files["files"])
        if verify:
            job.step(STEP_SAVE_VERIFY)
            check_total = sum(stored) + files["bytes"]
            checked = 0
            for index in range(len(lengths)):
                def tick(part, count, size, base=checked, index=index):
                    job.check()
                    job.progress((base + part * stored[index]) / max(1, check_total), _amount(count, size), f"part_{index}.bin",
                                 f"第 {index + 1} / {len(lengths)} 个分区")

                with clone.UncachedFile(str(folder / f"part_{index}.bin")) as device:
                    same = check_ranges(device, 0, ranges[index], manifest["digests"][index], tick)
                if not same:
                    raise MigrateError("存到电脑上的分区和卡上的对不上，电脑的硬盘或读卡器可能有问题")
                checked += stored[index]
            verify_tree(job, folder / FILES_DIR, digests, files["bytes"], checked / check_total if check_total else 0,
                        files["bytes"] / check_total if check_total else 1, where="电脑")
            job.note("存到电脑的内容都一致")
        manifest["complete"] = True
        (folder / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        return {"saved": True, "files": files["files"], "bytes": need}
    finally:
        source.close()


# ---- 写新卡 ----

def _is_same_card(card: Card, target: dict) -> bool:
    """经电脑中转时旧卡可能还插着：分区表和存下来的一模一样，就是旧卡本身。"""
    if target["size"] // SECTOR != card.total:
        return False
    try:
        device = disk.open_disk(target["number"], target["size"])
    except OSError:
        return False
    try:
        return device.read_at(0, SECTOR) == card.mbr
    finally:
        device.close()


def _cluster_bytes(n: int) -> int:
    return -(-n // CLUSTER) * CLUSTER


def check_target(summary: dict, card: Card, target: dict, source_number: int | None) -> dict:
    """新卡行不行。行的话返回新卡会变成什么样，不行抛出原因。FAT32 后面的分区都原样搬，差的空间算在 FAT32 上。"""
    if target["number"] == source_number or _is_same_card(card, target):
        raise MigrateError("新卡和旧卡不能是同一张")
    if len(summary["extras"]) != len(card.extras) or summary["fat_bytes"] != card.fat.size * SECTOR:
        raise MigrateError("卡上的分区和刚才读到的不一样了，请重新选一次这张卡")
    need = summary["files"]["need"]
    required = (ALIGN_SECTORS + layout.span_sectors(card) + 2 * MB_SECTORS) * SECTOR + need
    if target["size"] < required:
        raise MigrateError(f"这张卡放不下，还差 {_gb(required - target['size'])}")
    try:
        plan = layout.plan(target["size"] // SECTOR, card)
    except layout.LayoutError as exc:
        raise MigrateError(str(exc)) from exc
    spare = plan.fat.size * SECTOR - need
    if spare < 0:
        raise MigrateError(f"这张卡放不下旧卡的文件，还差 {_gb(-spare)}")
    return {"fat_bytes": plan.fat.size * SECTOR, "old_fat_bytes": card.fat.size * SECTOR, "files_bytes": summary["files"]["bytes"],
            "parts": summary["parts"], "extras": [{"kind": m.kind, "bytes": m.new_size * SECTOR} for m in plan.moves]}


def write_steps(summary: dict, verify: bool) -> list[str]:
    return ([STEP_FORMAT] + ([STEP_PARTS] if summary["extras"] else []) + [STEP_FILES]
            + ([STEP_VERIFY] if verify else []) + [STEP_FINISH])


def used_ranges(source, index: int, length: int) -> list[tuple[int, int]]:
    """分区式虚拟系统里真正有内容的几段：(从分区开头算的字节位置, 长度)，按位置排好、相近的合并。

    USER 之前的全部（保护区、BOOT0/1、分区表、PRODINFO 到 SYSTEM）、USER 的保留区和 FAT 表、用着的簇、
    镜像末尾的备份分区表。USER 里的空簇不复制：文件系统不会去读空簇，新卡上那里原来是什么都没关系。
    读不了 USER（没有 prod.keys、密钥不对、格式不认识）时抛 UserError，这时只能整个复制。"""
    _, _, inner, nand, _, _, fat = _open_user(source, index)
    image = (inner + BOOT_SECTORS) * SECTOR
    user = image + nand.user_start * SECTOR
    ranges = [(0, user + fat.data_start * SECTOR)]
    first = last = None
    for cluster in fat.used():
        if last is not None and cluster == last + 1:
            last = cluster
            continue
        if first is not None:
            ranges.append((user + fat.offset(first), (last - first + 1) * fat.cluster_bytes))
        first = last = cluster
    if first is not None:
        ranges.append((user + fat.offset(first), (last - first + 1) * fat.cluster_bytes))
    ranges.append((image + (nand.sectors - userfs.GPT_SECTORS) * SECTOR, userfs.GPT_SECTORS * SECTOR))
    limit = length * SECTOR
    merged: list[list[int]] = []
    for start, size in sorted(ranges):
        end = min(start + size, limit)
        if end <= start:
            continue
        if merged and start - merged[-1][1] <= RANGE_MERGE:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end - start) for start, end in merged]


def copy_ranges(reader, offset: int, target, target_offset: int, ranges: list[tuple[int, int]], tick) -> list[str]:
    """把几段从来源复制到目标上同样的相对位置，返回每段的校验值。tick(0~1, 已完成字节, 总字节)。"""
    total = max(1, sum(size for _, size in ranges))
    digests, done = [], 0
    for start, size in ranges:
        digests.append(clone.copy(reader, offset + start, target, target_offset + start, size,
                                  lambda count, base=done: tick((base + count) / total, base + count, total), flush=False))
        done += size
    target.flush()
    return digests


def check_ranges(device, offset: int, ranges: list[tuple[int, int]], digests: list[str], tick) -> bool:
    """把这几段再读一遍，和复制时记下的校验值比。device 要能读到盘上真正的内容（磁盘本身，或者不走缓存的文件）。"""
    total = max(1, sum(size for _, size in ranges))
    done = 0
    for (start, size), digest in zip(ranges, digests):
        if clone.checksum(device, offset + start, size, lambda count, base=done: tick((base + count) / total, base + count, total)) != digest:
            return False
        done += size
    return True


def stored_ranges(card: Card, index: int, saved: dict | None = None) -> list[tuple[int, int]]:
    """存在电脑上的第 index 个分区里有内容的几段。旧版本存的没记这个，那时是整个存的。"""
    ranges = (saved or {}).get("ranges")
    if ranges and index < len(ranges):
        return [tuple(r) for r in ranges[index]]
    return [(0, _copy_lengths(card)[index] * SECTOR)]


def _check_copied_user(source, index: int, device, target: int, progress, check) -> None:
    """只搬了有内容的部分之后，在新卡上把 USER 从根目录走一遍：每个文件和文件夹都要完整。
    逐字节的核对已经做过，这里防的是漏搬（比如有内容的簇没算进去）。"""
    _, _, inner, nand, xts, _, fat = _open_user(source, index)
    new = userfs.Plain(device, target + (inner + BOOT_SECTORS + nand.user_start) * SECTOR, xts)
    try:
        userfs.check_tree(fat, new, check)
    except userfs.UserError as exc:
        raise MigrateError(f"虚拟系统写到新卡之后检查不通过：{exc}") from exc


def write_partitions(job, source, plan, device, verify: bool) -> None:
    """把 FAT32 后面的分区原样写到新卡上（虚拟系统读得了 USER 就只搬有内容的部分），写完都读回来核对。
    verify 留着和以前一样的参数：分区不管这个开关都会核对。"""
    kinds = [m.kind for m in plan.moves]
    count = len(plan.moves)
    # 读得了 USER 就只搬有内容的几段，读不了（比如没有 prod.keys）就整个搬
    ranges = {i: [(0, m.length * SECTOR)] for i, m in enumerate(plan.moves)}
    sparse = set()
    for i, move in enumerate(plan.moves):
        if move.kind == "emummc":
            try:
                ranges[i] = used_ranges(source, i, move.length)
                sparse.add(i)
            except userfs.UserError:
                pass
    weights = [sum(size for _, size in ranges[i]) for i in range(count)]
    whole = max(1, sum(weights))
    for index, move in enumerate(plan.moves):
        name = layout.KIND_NAMES[move.kind]
        before = sum(weights[:index]) / whole

        def tick(part: float, phase: str, done: int = 0, total: int = 0, label: str = f"{_part_label(kinds, index)} · {_gb(move.new_size * SECTOR)}",
                 before: float = before, share: float = weights[index] / whole, index: int = index):
            job.check()
            job.progress(before + min(1.0, part) * share, _amount(done, total) if total else "", label,
                         f"第 {index + 1} / {count} 个分区 · {phase}")

        reader, offset = source.open_part(index)
        how = "只复制有内容的部分" if index in sparse else "原样复制"
        target = move.new_start * SECTOR
        digests = copy_ranges(reader, offset, device, target, ranges[index],
                              lambda part, done, total: tick(part / 2, how, done, total))
        if not check_ranges(device, target, ranges[index], digests,
                            lambda part, done, total: tick(0.5 + part / 2, "读回核对", done, total)):
            raise MigrateError(f"{name}分区写到新卡之后内容对不上，新卡或读卡器可能有问题")
        if index in sparse:
            _check_copied_user(source, index, device, target,
                               lambda done, total: tick(1.0, "检查系统空间的文件夹", done, total), job.check)
    skipped = sum(plan.moves[i].length * SECTOR - sum(size for _, size in ranges[i]) for i in sparse)
    job.note(f"{count} 个分区" + (f"，虚拟系统里空着的 {_gb(skipped)} 没有复制" if skipped >= MB_SECTORS * SECTOR else "") + "，都核对过")


def write(job, source, target_number: int, target_size: int, verify: bool) -> dict:
    """把来源写到新卡上。target_size 是用户确认时看到的容量，对不上就不写。分区都原样搬，差的空间算在 FAT32 上。"""
    card = source.card
    target = _find_disk(target_number)
    if target["size"] != target_size:
        raise MigrateError("新卡和刚才确认的不是同一张了，请重新选一次")
    files = measure(source.root)
    summary = {**_summary(card, files, source.root), "parts": groups(card, file_emu_details(source.root))}
    check_target(summary, card, target, source.number)
    total_sectors = target["size"] // SECTOR
    plan = layout.plan(total_sectors, card)

    job.step(STEP_FORMAT, danger=True)
    with disk.locked(target_number):
        device = disk.open_disk(target_number, target["size"], writable=True)
        try:
            device.write_at(0, bytes(ALIGN_SECTORS * SECTOR))                       # 开头 16 MB 清零，旧的分区表不能留
            device.write_at((total_sectors - MB_SECTORS) * SECTOR, bytes(MB_SECTORS * SECTOR))
            for sector, data in plan.tables:
                device.write_at(sector * SECTOR, data)
            job.progress(0, "", "", "清掉旧的分区表，写入新的")
            formatted = fat32.format_partition(device, plan.fat.start, plan.fat.size,
                                   progress=lambda frac: job.progress(frac, "", "", f"建立放文件的 FAT32（{_gb(plan.fat.size * SECTOR)}）"))
            job.note(f"放文件的空间 {_gb(plan.fat.size * SECTOR)}")
            device.flush()
            if plan.moves:
                job.step(STEP_PARTS)
                write_partitions(job, source, plan, device, verify)
        finally:
            device.close()
    disk.rescan(target_number)
    letter = disk.wait_for_volume(target_number, plan.fat.start * SECTOR, serial=formatted["serial"])
    if not letter:
        raise MigrateError("新卡分好区了，但 Windows 没有把它挂出来。把新卡拔下来重新插上，再重新开始一次")
    root = Path(letter)

    job.step(STEP_FILES)
    digests = {} if verify else None
    count = copy_tree(job, source.root, root, files["bytes"], digests, files["files"])
    if verify:
        job.step(STEP_VERIFY)
        # 核对之前：把写进电脑缓存的数据全部写到新卡上，再让 Windows 重新挂一次新卡，缓存跟着清掉。之后读到的就是卡上真正的内容
        job.progress(0, "", "", "把数据写到新卡上，准备从卡上读回来核对")
        disk.remount(letter, formatted["serial"])
        verify_tree(job, root, digests, files["bytes"])
    job.step(STEP_FINISH)
    job.progress(0.3, "", "", "把虚拟系统的位置改成新卡上的")
    changed = [name for old, new in plan.sectors for name in emucfg.fix_sector(root, old, new)]
    # 最后把电脑缓存里的数据全部写到卡上再弹出：用户看到完成马上拔卡也不会丢东西
    job.progress(0.6, "", "", "把数据全部写到新卡上，然后弹出")
    ejected, eject_message = disk.eject(letter)
    job.progress(1.0)
    job.note("，".join(filter(None, [f"改了 {len(changed)} 个配置文件" if changed else "",
                                     "新卡已经安全弹出" if ejected else "新卡没能自动弹出"])))
    return {"letter": letter, "files": count, "bytes": files["bytes"], "parts": len(plan.moves), "changed": changed,
            "ejected": ejected, "eject_message": eject_message, "verified": verify,
            "fat_bytes": plan.fat.size * SECTOR, "name": target["name"], "size": target["size"]}
