"""从换卡工具 tools/partition/core/migrate.py 摘出来的：换卡时调整虚拟系统大小、删除分区，以及单卡「调整分区」。

换卡现在只把卡原样搬过去。下面分两部分：
1. 只给调大小、删分区用的函数，原样搬出来。
2. 换卡里被简化了的几个函数的完整版（check_target、write_steps、write_partitions、write）：
   它们多了 sizes（分区的 id → 新大小，0 是删掉）和 same（单卡调整，写回同一张卡）两个参数。
   以后放进「系统工具」时用这里的完整版。
groups() 在换卡里只留了名字和大小；这里的完整版会把 emu_details / file_emu_details 给每个虚拟系统算的
resizable、min_bytes、user_used、reason 合进去给页面用。inspect() 原来是 groups(card, emu_details(source), file_emu_details(root))。
save() 里原来还会把 emu_details、file_emu_details 记进 manifest（raw_details、file_details），stage_summary 读它们。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from core import clone, disk, emucfg, emufile, fat32, layout, userfs
from core.layout import ALIGN_SECTORS, BOOT_SECTORS, MB_SECTORS, SECTOR, Card
from core.migrate import (STEP_FILES, STEP_FINISH, STEP_FORMAT, STEP_PARTS, STEP_VERIFY, MigrateError,
                          _amount, _check_copied_user, _cluster_bytes, _find_disk, _gb, _is_same_card, _open_user,
                          _part_label, _summary, check_ranges, copy_ranges, copy_tree, measure, used_ranges,
                          verify_tree)
from core.xts import UNIT, Xts
from nxsdk import api
import emucfg_resize, emufile_resize, userfs_resize                       # 同一个文件夹里摘出来的另外几个

STEP_FILE_EMU, STEP_REFORMAT = "调整文件式虚拟系统", "重新分区"


# ======== 1. 只给调大小、删分区用的 ========

def _open_file_emu(root: Path, name: str):
    """打开文件形式的虚拟系统：(设备, 镜像, 加解密, 明文读写, 文件系统)。用完要关设备。"""
    keys = userfs.read_keys(root)
    if not keys:
        raise userfs.UserError("卡上没有 switch/prod.keys")
    device = emufile.SplitFiles(emufile.gpp_paths(emufile.emmc_dir(root, name)))
    try:
        nand = userfs.read_nand(device, 0)
        xts = Xts(*keys)
        plain = userfs.Plain(device, nand.user_start * SECTOR, xts)
        return device, nand, xts, plain, userfs.read_fat(plain)
    except BaseException:
        device.close()
        raise


def _round_align(sectors: int) -> int:
    """按 16 MB 取整：分区按 16 MB 对齐，后面的分区才能对齐。"""
    return -(-sectors // ALIGN_SECTORS) * ALIGN_SECTORS


def emu_details(source) -> list[dict]:
    """每个分区形式的虚拟系统：现在多大、USER 用了多少、最小能缩到多少。读不了密钥的只能原样搬。"""
    details = []
    for emu in source.card.emummcs:
        index = source.card.extras.index(emu.partition)
        item = {"index": index, "bytes": emu.partition.size * SECTOR, "resizable": False, "reason": ""}
        try:
            _, _, inner, nand, _, _, fat = _open_user(source, index)
            use = userfs_resize.usage(fat)
            fixed = inner + BOOT_SECTORS + nand.user_start + userfs.GPT_SECTORS      # USER 以外占的扇区
            item.update(resizable=True, user_bytes=use["bytes"], user_used=use["used"], fixed_bytes=fixed * SECTOR,
                        min_bytes=min(emu.partition.size, _round_align(fixed + userfs_resize.minimum_sectors(fat))) * SECTOR)
        except userfs.UserError as exc:
            item["reason"] = str(exc)
        except OSError as exc:
            item["reason"] = f"读不了这个虚拟系统：{api.explain(exc)}"
        details.append(item)
    return details


def file_emu_details(root: Path) -> list[dict]:
    """每个文件形式的虚拟系统。bytes 是镜像文件（00、01……）加起来的大小，BOOT0、BOOT1 不算。"""
    details = []
    for name in emucfg.kinds(root)["file"]:
        paths = emufile.gpp_paths(emufile.emmc_dir(root, name))
        size = sum(path.stat().st_size for path in paths)
        item = {"name": name, "bytes": size, "resizable": False, "reason": ""}
        if paths:
            try:
                device, nand, _, _, fat = _open_file_emu(root, name)
                try:
                    use = userfs_resize.usage(fat)
                    fixed = nand.user_start + userfs.GPT_SECTORS
                    item.update(resizable=True, user_bytes=use["bytes"], user_used=use["used"], fixed_bytes=fixed * SECTOR,
                                min_bytes=min(size // SECTOR, _round_align(fixed + userfs_resize.minimum_sectors(fat))) * SECTOR)
                finally:
                    device.close()
            except userfs.UserError as exc:
                item["reason"] = str(exc)
            except OSError as exc:
                item["reason"] = f"读不了这个虚拟系统：{api.explain(exc)}"
        else:
            item["reason"] = "找不到它的镜像文件（eMMC/00）"
        details.append(item)
    return details


def _sizes(summary: dict, sizes: dict | None) -> tuple[dict[int, int], dict[str, int]]:
    """页面给的新大小（字节，0 是删掉）→ (分区：第几个 → 扇区, 文件式虚拟系统：文件夹名 → 镜像的扇区数)。"""
    parts: dict[int, int] = {}
    files: dict[str, int] = {}
    for key, value in (sizes or {}).items():
        group = next((g for g in summary["parts"] if g["id"] == key), None)
        if group is None:
            raise MigrateError("卡上没有这个分区了，请重新读一次卡")
        value = int(value)
        if value == group["bytes"]:
            continue
        if value == 0:
            if not group["deletable"]:
                raise MigrateError(f"{group['label']}不能删除")
            for index in group["indices"]:
                parts[index] = 0
            continue
        if not group["resizable"]:
            raise MigrateError(f"{group['label']}的大小调不了：{group['reason']}")
        if value < group["min_bytes"]:
            raise MigrateError(f"{group['label']}最小只能缩到 {_gb(group['min_bytes'])}")
        sectors = _round_align(value // SECTOR)
        if group["kind"] == "emufile":
            files[group["name"]] = sectors
        else:
            parts[group["indices"][0]] = sectors
    return parts, files


def _file_emu_skip(root: Path, files: dict[str, int]) -> tuple[set[str], int, int]:
    """要重建的文件式虚拟系统：复制文件时跳过它们的镜像文件。返回 (跳过的相对路径, 个数, 字节数)。"""
    skip, size = set(), 0
    for name in files:
        for path in emufile.gpp_paths(emufile.emmc_dir(root, name)):
            skip.add(path.relative_to(root).as_posix().lower())
            size += path.stat().st_size
    return skip, len(skip), size


def write_file_emus(job, source_root: Path, target_root: Path, files: dict[str, int], verify: bool, digests: dict | None = None,
                    fresh=lambda: None) -> None:
    """文件形式的虚拟系统按新大小重建：镜像前面的部分原样复制，USER 重建，分区表改成新的大小。
    先全部写完，调 fresh() 让新卡上的内容不再留在电脑缓存里，再从新卡上读回来核对。
    BOOT0 里的巡检记录会清掉，digests（复制文件时记的校验值）里它的那一项要跟着更新，不然后面核对会对不上。"""
    names = list(files)
    count = len(names)
    written = []

    def ticker(position: int, label: str, base: float, share: float):
        def tick(part: float, phase: str, done: int = 0, total: int = 0):
            job.check()
            job.progress(base + (position + min(1.0, part)) / count * share, _amount(done, total) if total else "", label,
                         f"第 {position + 1} / {count} 个 · {phase}")
        return tick

    for position, name in enumerate(names):
        nand_sectors = files[name]
        tick = ticker(position, f"emuMMC/{name}/eMMC · {_gb(nand_sectors * SECTOR)}", 0.0, 0.6)
        try:
            reader, nand, xts, old_plain, fat = _open_file_emu(source_root, name)
            try:
                resize = userfs_resize.plan(fat, userfs_resize.user_sectors_for(nand, nand_sectors))
                folder = emufile.emmc_dir(target_root, name)
                tick(0, "给镜像文件分配空间")
                writer = emufile_resize.create(folder, nand_sectors * SECTOR)
                try:
                    head = nand.user_start * SECTOR
                    head_digest = clone.copy(reader, 0, writer, 0, head,
                                             lambda done: tick(done / head * 0.2, "复制系统分区（PRODINFO 到 SYSTEM）", done, head))
                    new_plain = userfs.Plain(writer, head, xts)
                    userfs_resize.write_resized(old_plain, fat, resize, new_plain,
                                         lambda done, total: tick(0.2 + done / total * 0.8, f"重建系统空间 USER（调整到 {_gb(nand_sectors * SECTOR)}）",
                                                                  done * UNIT, total * UNIT), job.check)
                    for sector, data in userfs_resize.nand_tables(nand, nand_sectors):
                        writer.write_at(sector * SECTOR, data)
                    writer.flush()
                finally:
                    writer.close()
            finally:
                reader.close()
        except userfs.UserError as exc:
            raise MigrateError(str(exc)) from exc
        boot0 = folder / "BOOT0"
        if boot0.is_file():                                    # 改了大小要清掉巡检记录，和分区式一样
            with open(boot0, "r+b") as handle:
                handle.seek(userfs_resize.NAND_PATROL_SECTOR * SECTOR)
                handle.write(bytes(SECTOR))
            if digests is not None:
                rel = boot0.relative_to(target_root).as_posix().lower()
                key = next((k for k in digests if k.lower() == rel), None)
                if key is not None:
                    digests[key] = hashlib.blake2b(boot0.read_bytes(), digest_size=16).hexdigest()
        written.append((name, nand_sectors, xts, fat, resize, head, head_digest))

    fresh()
    for position, (name, nand_sectors, xts, fat, resize, head, head_digest) in enumerate(written):
        tick = ticker(position, f"emuMMC/{name}/eMMC · {_gb(nand_sectors * SECTOR)}", 0.6, 0.4)
        new_device = emufile.SplitFiles(emufile.gpp_paths(emufile.emmc_dir(target_root, name)))
        old = _open_file_emu(source_root, name) if verify else None
        try:
            if clone.checksum(new_device, 0, head, lambda done: tick(done / head * 0.3, "读回核对系统分区", done, head)) != head_digest:
                raise MigrateError("文件式虚拟系统写到新卡之后内容对不上，新卡或读卡器可能有问题")
            userfs_resize.verify(fat, userfs.Plain(new_device, head, xts), resize, old[3] if old else None,
                          lambda done, total: tick(0.3 + done / max(1, total) * 0.7, "核对系统空间里的内容",
                                                   done * fat.cluster_bytes, total * fat.cluster_bytes), job.check)
        except userfs.UserError as exc:
            raise MigrateError(str(exc)) from exc
        finally:
            new_device.close()
            if old:
                old[0].close()
    job.note(f"{count} 个，都核对过")


# ======== 2. 换卡里简化了的函数的完整版 ========

def groups(card: Card, raw: list[dict], files: list[dict]) -> list[dict]:
    """页面上一行一个：分区形式的虚拟系统各一行、Linux 一行、Android 的那些分区合成一行、文件形式的虚拟系统各一行。
    id 是页面传回来的键；indices 是对应 card.extras 里的哪些分区。"""
    kinds = [card.kind(p) for p in card.extras]
    android = [i for i, kind in enumerate(kinds) if kind == "android"]
    many_emu = kinds.count("emummc") > 1
    out = []
    for index, part in enumerate(card.extras):
        kind = kinds[index]
        if kind == "android":
            if index != android[0]:
                continue
            out.append({"id": "android", "kind": "android", "indices": android, "resizable": False, "deletable": True,
                        "label": "Android" + (f"（{len(android)} 个分区）" if len(android) > 1 else ""),
                        "bytes": sum(card.extras[i].size for i in android) * SECTOR,
                        "reason": "Android 分区里的文件系统现在调不了大小，可以保留或删除"})
        elif kind == "linux":
            out.append({"id": f"p{index}", "kind": "linux", "indices": [index], "resizable": False, "deletable": True,
                        "label": _part_label(kinds, index), "bytes": part.size * SECTOR,
                        "reason": "Linux 分区里的文件系统现在调不了大小，可以保留或删除"})
        else:
            detail = next((d for d in raw if d["index"] == index), {"bytes": part.size * SECTOR, "resizable": False, "reason": ""})
            number = f" {[i for i, k in enumerate(kinds) if k == 'emummc'].index(index) + 1}" if many_emu else ""
            out.append({**detail, "id": f"p{index}", "kind": "emummc", "indices": [index], "deletable": True,
                        "label": f"虚拟系统{number}（分区式）"})
    for detail in files:
        out.append({**detail, "id": "f:" + detail["name"], "kind": "emufile", "indices": [], "deletable": False,
                    "label": f"虚拟系统（文件式 · {detail['name']}）"})
    return out


def check_target(summary: dict, card: Card, target: dict, source_number: int | None, sizes: dict | None = None,
                 same: bool = False) -> dict:
    """新卡行不行。行的话返回新卡会变成什么样，不行抛出原因。sizes：分区的 id → 新的大小（字节，0 是删掉）。
    same：单卡调整，写回的就是来源那张卡。"""
    if not same and (target["number"] == source_number or _is_same_card(card, target)):
        raise MigrateError("新卡和旧卡不能是同一张")
    if len(summary["extras"]) != len(card.extras) or summary["fat_bytes"] != card.fat.size * SECTOR:
        raise MigrateError("卡上的分区和刚才读到的不一样了，请重新选一次这张卡")
    parts, files = _sizes(summary, sizes)
    by_name = {g["name"]: g for g in summary["parts"] if g["kind"] == "emufile"}
    need = summary["files"]["need"] + sum(_cluster_bytes(n * SECTOR) - _cluster_bytes(by_name[k]["bytes"]) for k, n in files.items())
    files_bytes = summary["files"]["bytes"] + sum(n * SECTOR - by_name[k]["bytes"] for k, n in files.items())
    required = (ALIGN_SECTORS + layout.span_sectors(card, parts) + 2 * MB_SECTORS) * SECTOR + need
    if target["size"] < required:
        raise MigrateError(f"这张卡放不下，还差 {_gb(required - target['size'])}")
    try:
        plan = layout.plan(target["size"] // SECTOR, card, parts)
    except layout.LayoutError as exc:
        raise MigrateError(str(exc)) from exc
    spare = plan.fat.size * SECTOR - need
    if spare < 0:
        raise MigrateError(f"这张卡放不下旧卡的文件，还差 {_gb(-spare)}")
    out = []
    for group in summary["parts"]:
        if group["kind"] == "emufile":
            new = files.get(group["name"], group["bytes"] // SECTOR) * SECTOR
        else:
            new = sum(plan.moves[i].new_size for i in group["indices"]) * SECTOR
        top = (new + spare) // (ALIGN_SECTORS * SECTOR) * ALIGN_SECTORS * SECTOR if group["resizable"] and new else new
        out.append({**group, "new_bytes": new, "max_bytes": max(top, new)})
    return {"fat_bytes": plan.fat.size * SECTOR, "old_fat_bytes": card.fat.size * SECTOR, "files_bytes": files_bytes,
            "parts": out, "deleted": [g["label"] for g in out if not g["new_bytes"] and g["bytes"]],
            "extras": [{"kind": m.kind, "bytes": m.new_size * SECTOR} for m in plan.moves if m.new_size]}


def write_steps(summary: dict, verify: bool, sizes: dict | None = None, same: bool = False) -> list[str]:
    parts, files = _sizes(summary, sizes)
    kept = any(parts.get(i, 1) for i in range(len(summary["extras"])))
    return ([STEP_REFORMAT if same else STEP_FORMAT] + ([STEP_PARTS] if kept else []) + [STEP_FILES]
            + ([STEP_FILE_EMU] if files else []) + ([STEP_VERIFY] if verify else []) + [STEP_FINISH])


def write_partitions(job, source, plan, device, verify: bool) -> None:
    """把 FAT32 后面的分区写到新卡上：大小没变的原样搬（虚拟系统只搬有内容的部分），变了的重建里面的 USER，
    删掉的跳过。写完都读回来核对。"""
    kinds = [m.kind for m in plan.moves]
    order = [i for i, m in enumerate(plan.moves) if m.new_size]
    count = len(order)
    # 大小没变的虚拟系统：读得了 USER 就只搬有内容的几段，读不了（比如没有 prod.keys）就整个搬
    ranges = {i: [(0, plan.moves[i].length * SECTOR)] for i in order if plan.moves[i].new_size == plan.moves[i].old.size}
    sparse = set()
    for i in ranges:
        if plan.moves[i].kind == "emummc":
            try:
                ranges[i] = used_ranges(source, i, plan.moves[i].length)
                sparse.add(i)
            except userfs.UserError:
                pass
    weights = {i: (sum(size for _, size in ranges[i]) // SECTOR if i in ranges else plan.moves[i].new_size) for i in order}
    whole = sum(weights.values())
    for position, index in enumerate(order):
        move = plan.moves[index]
        name = layout.KIND_NAMES[move.kind]
        before = sum(weights[i] for i in order[:position]) / whole

        def tick(part: float, phase: str, done: int = 0, total: int = 0, label: str = f"{_part_label(kinds, index)} · {_gb(move.new_size * SECTOR)}",
                 before: float = before, share: float = weights[index] / whole, position: int = position):
            job.check()
            job.progress(before + min(1.0, part) * share, _amount(done, total) if total else "", label,
                         f"第 {position + 1} / {count} 个分区 · {phase}")

        if index in ranges:
            reader, offset = source.open_part(index)
            how = "只复制有内容的部分" if index in sparse else "原样复制"
            target = move.new_start * SECTOR
            digests = copy_ranges(reader, offset, device, target, ranges[index],
                                  lambda part, done, total: tick(part / 2, how, done, total))
            if not check_ranges(device, target, ranges[index], digests,
                                lambda part, done, total: tick(0.5 + part / 2, "读回核对", done, total)):
                raise MigrateError(f"{name}分区写到新卡之后内容对不上，新卡或读卡器可能有问题")
            if index in sparse:
                _check_copied_user(source, index, device, move.new_start * SECTOR,
                                   lambda done, total: tick(1.0, "检查系统空间的文件夹", done, total), job.check)
            continue
        try:
            reader, offset, inner, nand, xts, old_plain, fat = _open_user(source, index)
            nand_sectors = move.new_size - inner - BOOT_SECTORS
            resize = userfs_resize.plan(fat, userfs_resize.user_sectors_for(nand, nand_sectors))
            target = move.new_start * SECTOR
            # USER 前面的部分（保护区、BOOT0/1、PRODINFO 到 SYSTEM）原样搬
            head = (inner + BOOT_SECTORS + nand.user_start) * SECTOR
            digest = clone.copy(reader, offset, device, target, head,
                                lambda done: tick(done / head * 0.1, "复制系统分区（PRODINFO 到 SYSTEM）", done, head))
            if clone.checksum(device, target, head,
                              lambda done: tick(0.1 + done / head * 0.1, "读回核对系统分区", done, head)) != digest:
                raise MigrateError(f"{name}分区写到新卡之后内容对不上，新卡或读卡器可能有问题")
            base = target + (inner + BOOT_SECTORS) * SECTOR
            new_plain = userfs.Plain(device, base + nand.user_start * SECTOR, xts)
            userfs_resize.write_resized(old_plain, fat, resize, new_plain, lambda done, total: tick(0.2 + done / total * 0.4, f"重建系统空间 USER（调整到 {_gb(move.new_size * SECTOR)}）",
                                                    done * UNIT, total * UNIT), job.check)
            for sector, data in userfs_resize.nand_tables(nand, nand_sectors):
                device.write_at(base + sector * SECTOR, data)
            device.write_at(target + (inner + userfs_resize.NAND_PATROL_SECTOR) * SECTOR, bytes(SECTOR))
            device.flush()
            userfs_resize.verify(fat, new_plain, resize, old_plain if verify else None,
                          lambda done, total: tick(0.6 + done / max(1, total) * 0.4, "核对系统空间里的内容",
                                                   done * fat.cluster_bytes, total * fat.cluster_bytes), job.check)
        except userfs.UserError as exc:
            raise MigrateError(str(exc)) from exc
    resized = sum(1 for i in order if plan.moves[i].new_size != plan.moves[i].old.size)
    deleted = len(plan.moves) - count
    skipped = sum(plan.moves[i].length * SECTOR - sum(size for _, size in ranges[i]) for i in sparse)
    job.note(f"{count} 个分区" + (f"，{resized} 个调整了大小" if resized else "") + (f"，删掉 {deleted} 个" if deleted else "")
             + (f"，虚拟系统里空着的 {_gb(skipped)} 没有复制" if skipped >= MB_SECTORS * SECTOR else "") + "，都核对过")


def write(job, source, target_number: int, target_size: int, verify: bool, sizes: dict | None = None, same: bool = False) -> dict:
    """把来源写到新卡上。target_size 是用户确认时看到的容量，对不上就不写。sizes：分区的 id → 新的大小（字节，0 是删掉）。
    same：单卡调整，来源是这张卡存在电脑上的内容，写回这张卡。"""
    card = source.card
    target = _find_disk(target_number)
    if target["size"] != target_size:
        raise MigrateError("新卡和刚才确认的不是同一张了，请重新选一次")
    files = measure(source.root)
    summary = {**_summary(card, files, source.root), "parts": groups(card, emu_details(source), file_emu_details(source.root))}
    check_target(summary, card, target, source.number, sizes, same)
    total_sectors = target["size"] // SECTOR
    part_sizes, file_sizes = _sizes(summary, sizes)
    plan = layout.plan(total_sectors, card, part_sizes)

    job.step(STEP_REFORMAT if same else STEP_FORMAT, danger=True)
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
            if any(m.new_size for m in plan.moves):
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
    skip, skipped, skipped_bytes = _file_emu_skip(source.root, file_sizes)
    count = copy_tree(job, source.root, root, files["bytes"] - skipped_bytes, digests, files["files"] - skipped, skip)
    remounted = []

    def fresh() -> None:
        """核对之前：把写进电脑缓存的数据全部写到新卡上，再让 Windows 重新挂一次新卡，缓存跟着清掉。
        之后读到的就是卡上真正的内容。只需要做一次。"""
        if not remounted:
            job.progress(0, "", "", "把数据写到新卡上，准备从卡上读回来核对")
            disk.remount(letter, formatted["serial"])
            remounted.append(True)

    if file_sizes:
        job.step(STEP_FILE_EMU)
        write_file_emus(job, source.root, root, file_sizes, verify, digests, fresh)
    if verify:
        job.step(STEP_VERIFY)
        fresh()
        verify_tree(job, root, digests, files["bytes"] - skipped_bytes)
    job.step(STEP_FINISH)
    job.progress(0.3, "", "", "把虚拟系统的位置改成新卡上的")
    changed = [name for old, new in plan.sectors if new is not None for name in emucfg.fix_sector(root, old, new)]
    disabled = [name for old, new in plan.sectors if new is None for name in emucfg_resize.disable(root, old)]
    changed += disabled
    # 最后把电脑缓存里的数据全部写到卡上再弹出：用户看到完成马上拔卡也不会丢东西
    job.progress(0.6, "", "", "把数据全部写到新卡上，然后弹出")
    ejected, eject_message = disk.eject(letter)
    job.progress(1.0)
    job.note("，".join(filter(None, [f"改了 {len(changed)} 个配置文件" if changed else "",
                                     "新卡已经安全弹出" if ejected else "新卡没能自动弹出"])))
    return {"letter": letter, "files": count, "bytes": files["bytes"], "parts": sum(1 for m in plan.moves if m.new_size), "changed": changed,
            "resized": sum(1 for m in plan.moves if m.new_size and m.new_size != m.old.size) + len(file_sizes),
            "deleted": sum(1 for m in plan.moves if not m.new_size), "emu_disabled": bool(disabled),
            "ejected": ejected, "eject_message": eject_message, "verified": verify,
            "fat_bytes": plan.fat.size * SECTOR, "name": target["name"], "size": target["size"]}
