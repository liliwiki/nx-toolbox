"""照计划执行：更新整合包（下载、解压、快照、清理、安装、校验）、把固件放进卡、恢复快照。

在线下载的包留在缓存里（见 core/source.py），关掉窗口前再装几次都不用重新下；
包本身是坏的（解压失败、读出来校验不对）就删掉，重试时重新下载。

zip 包不先解压到电脑，直接从压缩包里一个个读出来写进卡（_ZipFiles），校验时拿卡上文件的 CRC 和 zip 里记的比；
7z、rar 先解压到这个窗口的缓存文件夹，再从那里复制（_FolderFiles）。
"""

from __future__ import annotations

import os
import shutil
import stat
import zipfile
import zlib

from core import snapshots, source
from core.plan import (F_COPY, F_DOWNLOAD, F_EXTRACT, R_RESTORE, S_CLEAN, S_DOWNLOAD, S_EXTRACT, S_INSTALL,
                       S_SNAPSHOT, S_VERIFY, Plan)
from core.rules import NO_SNAPSHOT
from nxsdk import net
from nxsdk.api import Cancelled, Job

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
        source.extract(archive, dest, job.progress, job.check)
        check_result()
    except Cancelled:
        raise
    except Exception:
        if url:
            source.drop(url)
        raise


class _FolderFiles:
    """解压到电脑上的文件。"""

    def __init__(self, root: str) -> None:
        self.root = root

    def files(self) -> list[str]:
        return _files_under(self.root) if os.path.isdir(self.root) else []

    def size(self, rel: str) -> int:
        return os.path.getsize(os.path.join(self.root, rel))

    def open(self, rel: str):
        return open(os.path.join(self.root, rel), "rb")

    def same(self, rel: str, dest: str) -> bool:
        src = os.path.join(self.root, rel)
        return os.path.getsize(src) == os.path.getsize(dest) and _crc(src) == _crc(dest)

    def close(self) -> None:
        pass


class _ZipFiles:
    """直接从 zip 里读，不解压到电脑。prefix 是压缩包里多套的那层文件夹。
    zipfile 读完一个文件会自己核对 CRC，压缩包坏了会抛 BadZipFile。"""

    def __init__(self, path: str, prefix: str = "") -> None:
        self.zip = zipfile.ZipFile(path)
        self.prefix = prefix
        self.infos = {i.filename: i for i in self.zip.infolist() if not i.is_dir()}

    def files(self) -> list[str]:
        return [n[len(self.prefix):] for n in self.infos if n.startswith(self.prefix)]

    def size(self, rel: str) -> int:
        return self.infos[self.prefix + rel].file_size

    def open(self, rel: str):
        return self.zip.open(self.prefix + rel)

    def same(self, rel: str, dest: str) -> bool:
        info = self.infos[self.prefix + rel]
        return os.path.getsize(dest) == info.file_size and _crc(dest) == info.CRC

    def close(self) -> None:
        self.zip.close()


def _write(files, rel: str, dest: str, check, done=None) -> None:
    """一块一块地写进卡，停止时不用等一个大文件写完。done(字节数) 报进度。"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest) and not os.access(dest, os.W_OK):
        os.chmod(dest, stat.S_IWRITE)
    with files.open(rel) as fin, open(dest, "wb") as fout:
        while block := fin.read(CRC_BLOCK):
            check()
            fout.write(block)
            if done:
                done(len(block))


def _open_zip(path: str, prefix: str, url: str | None) -> _ZipFiles:
    try:
        return _ZipFiles(path, prefix)
    except (zipfile.BadZipFile, OSError):
        if url:
            source.drop(url)        # 下载下来的包是坏的，不留
        raise


def _broken(url: str | None, what: str):
    """读 zip 时校验不对：包坏了。在线下载的删掉，重试时重新下载。"""
    if url:
        source.drop(url)
    return OSError(f"{what}压缩包是坏的（读出来的内容校验不对）" + ("，重试会重新下载" if url else "，请换一个压缩包"))


# ---- 更新整合包 ----

def update(job: Job, plan: Plan) -> dict:
    sd_root, listing, deletes = plan.card_path, plan.listing, plan.deletes
    unsafe = [n.path for n in deletes if not plan.ruleset.may_delete(n.path)]
    if unsafe:
        raise OSError(f"这里不是存储卡，不会删除 {unsafe[0]}")
    url = listing.location if listing and listing.kind == "online" else None
    work_dir = source.work_dir() if listing else None
    files = None
    try:
        installs: list[str] = []
        if listing:
            archive = _get_archive(job, url, listing.location, plan.cached, S_DOWNLOAD, "package.zip")

            def pick() -> None:
                # 同一个压缩包里顺带的固件不装进卡根目录，它走「固件」
                installs[:] = [f for f in files.files() if plan.ruleset.will_install(f)
                               and not source._is_firmware(listing.prefix + f, listing.firmware)]
                if not installs:
                    raise OSError("整合包里没有要装的文件")

            if source.is_zip(archive):
                files = _open_zip(archive, listing.prefix, url)
                try:
                    pick()
                except OSError:
                    if url:
                        source.drop(url)
                    raise
            else:
                job.step(S_EXTRACT)
                out = os.path.join(work_dir, "package")
                files = _FolderFiles(os.path.join(out, listing.prefix.replace("/", os.sep)) if listing.prefix else out)
                _extract(job, archive, out, url, pick)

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
            try:
                job.step(S_INSTALL, danger=True)
                for index, rel in enumerate(installs, 1):
                    job.check()
                    _write(files, rel, _inside(sd_root, rel), job.check)
                    job.progress(index / len(installs), f"{index} / {len(installs)}", rel)

                job.step(S_VERIFY)
                for index, rel in enumerate(installs, 1):
                    job.check()
                    if not files.same(rel, os.path.join(sd_root, rel)):
                        raise OSError(f"校验失败：{rel} 写到存储卡上的内容和整合包不一致，请检查存储卡后重试")
                    job.progress(index / len(installs), f"{index} / {len(installs)}", rel)
            except zipfile.BadZipFile:
                raise _broken(url, "整合包") from None

        # 在线下载的包不删，关掉窗口前再装一次不用重新下载（见 core/source.py）
        return {"deleted": deleted, "installed": len(installs), "kept": sum(n.verdict.keep for n in plan.nodes),
                "snapshot": snapshot_meta, "package": bool(listing), "mode": plan.mode,
                "ams": listing.ams if listing else None, "hos": listing.hos if listing else None}
    finally:
        if files:
            files.close()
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


def _nca_root(names: list[str]) -> str | None:
    """固件就是一堆 .nca 文件：zip 里离根目录最近的那个直接装着它们的文件夹（和 _find_nca_folder 一样）。"""
    folders = [f for f in (source._nca_folder(n) for n in names) if f is not None]
    return min(folders, key=lambda f: (f.count("/") if f else -1, f)) if folders else None


def firmware(job: Job, sd_root: str, item: dict, reuse: str | None = None) -> dict:
    """把固件放进卡上以固件名命名的文件夹。reuse：已经下载好的在线固件，有就跳过下载。

    文件夹是这次新建的：停止或失败时整个删掉，卡上不留装了一半的固件。
    卡上本来就有同名文件夹：没法还原，返回前标记 danger，页面上提醒用户别用它安装。"""
    url = item.get("url")
    archive = _get_archive(job, url, item.get("path"), reuse, F_DOWNLOAD, os.path.basename(item.get("file") or "firmware.zip"))
    work_dir = source.work_dir()
    files = None
    try:
        if source.is_zip(archive):
            probe = _open_zip(archive, "", url)
            folder = _nca_root(probe.files())
            probe.close()
            if folder is None:
                if url:
                    source.drop(url)
                raise OSError("压缩包里没有找到固件文件（.nca）")
            files = _open_zip(archive, folder + "/" if folder else "", url)
        else:
            job.step(F_EXTRACT)
            found: list[str] = []

            def check() -> None:
                folder = _find_nca_folder(work_dir)
                if folder is None:
                    raise OSError("压缩包里没有找到固件文件（.nca）")
                found.append(folder)

            _extract(job, archive, work_dir, url, check)
            files = _FolderFiles(found[0])

        name = item["name"]
        target = _inside(sd_root, name)
        fresh = not os.path.exists(target)
        job.step(F_COPY, danger=not fresh)
        todo = files.files()
        count = len(todo) or 1
        state = {"index": 0, "size": 0, "got": 0}

        def show(rel: str) -> None:
            """按文件数报进度（下载才按 MB）；进度条在一个大文件里也跟着走。"""
            part = min(state["got"] / state["size"], 1.0) if state["size"] else 0.0
            job.progress((state["index"] + part) / count, f"{state['index']} / {len(todo)} 个文件", rel)

        def done(size: int) -> None:
            state["got"] += size
            show(todo[state["index"]])

        try:
            for index, rel in enumerate(todo):
                state.update(index=index, size=files.size(rel), got=0)
                show(rel)
                _write(files, rel, os.path.join(target, rel), job.check, done)
            state.update(index=len(todo), size=0, got=0)
            show("")
        except BaseException as exc:
            if fresh:
                shutil.rmtree(target, ignore_errors=True)
            if isinstance(exc, zipfile.BadZipFile):
                raise _broken(url, "固件") from None
            raise
        return {"folder": name, "files": len(todo)}
    finally:
        if files:
            files.close()
        source.remove_work_dir(work_dir)


# ---- 快照 ----

def restore(job: Job, snapshot_id: str, sd_root: str) -> dict:
    job.step(R_RESTORE, danger=True)
    return {"files": snapshots.restore(snapshot_id, sd_root, job.progress, job.check)}
