"""照计划执行：更新整合包（下载、解压、快照、清理、安装、校验）、把固件放进卡、恢复快照。

在线下载的包留在缓存里（见 core/source.py）：装成功了删；没装好留着，重试不用再下；
包本身是坏的（解压失败）也删，重试时重新下载。
"""

from __future__ import annotations

import os
import shutil
import stat
import zlib

from core import snapshots, source
from core.plan import (F_COPY, F_DOWNLOAD, F_EXTRACT, R_RESTORE, S_CLEAN, S_DOWNLOAD, S_EXTRACT, S_INSTALL,
                       S_SNAPSHOT, S_VERIFY, Plan)
from core.rules import NO_SNAPSHOT
from nxhost import net
from nxhost.jobs import Cancelled, Job

CRC_BLOCK = 1024 * 1024
FIRMWARE_SEARCH_DEPTH = 3


def _inside(sd_root: str, rel: str) -> str:
    """所有要动的路径都从这里过，保证不会跑到存储卡外面去。"""
    full = os.path.abspath(os.path.join(sd_root, rel))
    root = os.path.abspath(sd_root)
    if os.path.commonpath([full, root]) != root or full == root:
        raise OSError(f"路径不在存储卡里：{rel}")
    return full


def _force_remove(path: str) -> None:
    def retry(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if os.path.isdir(path):
        shutil.rmtree(path, onerror=retry)
    elif os.path.exists(path):
        try:
            os.remove(path)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)


def _crc(path: str) -> int:
    value = 0
    with open(path, "rb") as f:
        while block := f.read(CRC_BLOCK):
            value = zlib.crc32(block, value)
    return value


def _files_under(root: str) -> list[str]:
    return [os.path.relpath(os.path.join(folder, name), root).replace("\\", "/")
            for folder, _, names in os.walk(root) for name in names]


def _get_archive(job: Job, url: str | None, local: str | None, reuse: str | None, step: str, name: str) -> str:
    """要解压的压缩包：本地的直接用；在线的用已经下载好的，没有就下载。"""
    if not url:
        return local
    if reuse:
        return reuse
    job.step(step)
    meter = net.Meter()
    return source.fetch(url, name, lambda done, total: job.progress(
        done / total if total else 0, meter.text(done, total)), job.check)


def _extract(job: Job, archive: str, dest: str, url: str | None, check_result) -> None:
    """解压，再用 check_result() 看内容对不对。解压失败或内容不对说明包是坏的，在线下载的就不留了。"""
    try:
        source.extract(archive, dest, lambda done, total, name: job.progress(done / total, f"{done} / {total}", name),
                       job.check)
        check_result()
    except Cancelled:
        raise
    except Exception:
        if url:
            source.drop(url)
        raise


# ---- 更新整合包 ----

def update(job: Job, plan: Plan) -> dict:
    sd_root, listing, deletes = plan.card_path, plan.listing, plan.deletes
    unsafe = [n.path for n in deletes if not plan.ruleset.may_delete(n.path)]
    if unsafe:
        raise OSError(f"这里不是存储卡，不会删除 {unsafe[0]}")
    url = listing.location if listing and listing.kind == "online" else None
    work_dir = source.work_dir() if listing else None
    try:
        installs: list[str] = []
        root = ""
        if listing:
            archive = _get_archive(job, url, listing.location, plan.cached, S_DOWNLOAD, "package.zip")
            job.step(S_EXTRACT)
            out = os.path.join(work_dir, "package")
            root = os.path.join(out, listing.prefix.replace("/", os.sep)) if listing.prefix else out

            def check() -> None:
                installs[:] = [f for f in _files_under(root) if plan.ruleset.will_install(f)] if os.path.isdir(root) else []
                if not installs:
                    raise OSError("整合包解压出来是空的")

            _extract(job, archive, out, url, check)

        snapshot_meta = None
        if plan.snapshot:
            job.step(S_SNAPSHOT)
            # 要清掉的和要被覆盖的可能是同一个文件，按路径去重。游戏、影音和虚拟系统太大，不进快照
            items = list({path.lower(): (path, is_dir) for path, is_dir in
                          [(f, False) for f in installs if os.path.isfile(os.path.join(sd_root, f))]
                          + [(n.path.replace("\\", "/"), n.is_dir) for n in deletes if n.verdict.group not in NO_SNAPSHOT]}.values())
            snapshot_meta = snapshots.create(sd_root, plan.snapshot_title, items, job.progress, job.check)

        deleted = 0
        if deletes:
            job.step(S_CLEAN, danger=True)
            total = sum(n.files for n in deletes) or 1
            for node in deletes:
                job.check()
                _force_remove(_inside(sd_root, node.path))
                deleted += node.files
                job.progress(deleted / total, f"{deleted} / {total}", node.path)

        if listing:
            job.step(S_INSTALL, danger=True)
            for index, rel in enumerate(installs, 1):
                job.check()
                dest = _inside(sd_root, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest) and not os.access(dest, os.W_OK):
                    os.chmod(dest, stat.S_IWRITE)
                shutil.copyfile(os.path.join(root, rel), dest)
                job.progress(index / len(installs), f"{index} / {len(installs)}", rel)

            job.step(S_VERIFY)
            for index, rel in enumerate(installs, 1):
                job.check()
                src, dest = os.path.join(root, rel), os.path.join(sd_root, rel)
                if os.path.getsize(src) != os.path.getsize(dest) or _crc(src) != _crc(dest):
                    raise OSError(f"校验失败：{rel} 写到存储卡上的内容和整合包不一致，请检查存储卡后重试")
                job.progress(index / len(installs), f"{index} / {len(installs)}", rel)

        if url:
            source.drop(url)
        return {"deleted": deleted, "installed": len(installs), "kept": sum(n.verdict.keep for n in plan.nodes),
                "snapshot": snapshot_meta, "package": bool(listing), "mode": plan.mode,
                "ams": listing.ams if listing else None, "hos": listing.hos if listing else None}
    finally:
        if work_dir:
            source.remove_work_dir(work_dir)


# ---- 固件 ----

def _find_nca_folder(root: str) -> str | None:
    """固件就是一堆 .nca 文件，找到直接装着它们的那个文件夹。"""
    level = [root]
    for _ in range(FIRMWARE_SEARCH_DEPTH):
        next_level = []
        for folder in level:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            if any(e.name.lower().endswith(".nca") for e in entries):
                return folder
            next_level += [e.path for e in entries if e.is_dir()]
        level = next_level
    return None


def firmware(job: Job, sd_root: str, item: dict, reuse: str | None = None) -> dict:
    """把固件放进卡上以固件名命名的文件夹。reuse：已经下载好的在线固件，有就跳过下载。"""
    url = item.get("url")
    archive = _get_archive(job, url, item.get("path"), reuse, F_DOWNLOAD, os.path.basename(item.get("file") or "firmware.zip"))
    work_dir = source.work_dir()
    try:
        job.step(F_EXTRACT)
        found: list[str] = []

        def check() -> None:
            folder = _find_nca_folder(work_dir)
            if folder is None:
                raise OSError("压缩包里没有找到固件文件（.nca）")
            found.append(folder)

        _extract(job, archive, work_dir, url, check)
        job.step(F_COPY)
        folder = item["name"]
        target = os.path.join(sd_root, folder)
        names = os.listdir(found[0])
        os.makedirs(target, exist_ok=True)
        for index, name in enumerate(names, 1):
            job.check()
            path = os.path.join(found[0], name)
            if os.path.isdir(path):
                shutil.copytree(path, os.path.join(target, name), dirs_exist_ok=True)
            else:
                shutil.copyfile(path, os.path.join(target, name))
            job.progress(index / len(names), f"{index} / {len(names)}", name)
        if url:
            source.drop(url)
        return {"folder": folder, "files": len(names)}
    finally:
        source.remove_work_dir(work_dir)


# ---- 快照 ----

def restore(job: Job, snapshot_id: str, sd_root: str) -> dict:
    job.step(R_RESTORE, danger=True)
    return {"files": snapshots.restore(snapshot_id, sd_root, job.progress, job.check)}
