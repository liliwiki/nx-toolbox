"""照计划执行：更新整合包（下载、解压、快照、清理、安装、校验）、把固件放进卡、恢复快照。

在线下载的包留在缓存里（见 core/source.py），关掉窗口前再装几次都不用重新下；
包本身是坏的（解压失败、读出来校验不对）就删掉，重试时重新下载。

zip 包不先解压到电脑，直接从压缩包里一个个读出来写进卡（_ZipFiles），校验时拿卡上文件的 CRC 和 zip 里记的比；
7z、rar 先解压到这个窗口的缓存文件夹，再从那里复制（_FolderFiles）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import zipfile
import zlib

from core import extras, snapshots, source, store, ultra
from core.plan import (F_COPY, F_DOWNLOAD, F_EXTRACT, R_RESTORE, S_CLEAN, S_DOWNLOAD, S_EXTRACT, S_EXTRAS_DOWNLOAD,
                       S_EXTRAS_INSTALL, S_INSTALL, S_SNAPSHOT, S_STORE_DECRYPT, S_STORE_DOWNLOAD, S_STORE_INSTALL,
                       S_STORE_REMOVE, S_VERIFY, Plan)
from core.rules import NO_SNAPSHOT
from nxsdk import api, net, store_decrypt
from nxsdk.api import Cancelled, Job
from nxsdk.eta import FILE_COST, Batch, Part

CRC_BLOCK = 1024 * 1024
FIRMWARE_SEARCH_DEPTH = 3
DECRYPT_SPEED = 50 * 1024 * 1024        # 解密每秒大约多少字节：中途不报进度，只用来估剩余时间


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


def _prune_empty(sd_root: str, deleted: list[str], ruleset) -> None:
    """清掉的东西原来在的文件夹，空了就一起删，一层层往上，到卡的根目录为止。还有东西的、用户手动保留的不动。"""
    for rel in deleted:
        parent = os.path.dirname(rel.replace("\\", "/"))
        while parent:
            verdict = ruleset.evaluate(parent.lower())
            if verdict.keep and verdict.why == "user":
                break
            full = _inside(sd_root, parent)
            try:
                if os.path.isdir(full):
                    if os.listdir(full):
                        break
                    os.chmod(full, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)     # 只读的文件夹 Windows 不让删
                    os.rmdir(full)
            except OSError:
                break           # 删不掉只是多一个空文件夹，不影响换包
            parent = os.path.dirname(parent)


def _prune_empty_dirs(sd_root: str, rel: str) -> None:
    """删文件后，顺着往上删掉已经空了的文件夹，到卡根或遇到非空就停（只在卡里动）。"""
    rel = rel.replace("\\", "/").strip("/")
    while rel:
        try:
            path = _inside(sd_root, rel)
        except OSError:
            return
        try:
            os.rmdir(path)               # 只有空文件夹才会删掉
        except OSError:
            return
        rel = rel.rsplit("/", 1)[0] if "/" in rel else ""


def _crc(path: str) -> int:
    value = 0
    with open(path, "rb") as f:
        while block := f.read(CRC_BLOCK):
            value = zlib.crc32(block, value)
    return value


def _files_under(root: str) -> list[str]:
    return [os.path.relpath(os.path.join(folder, name), root).replace("\\", "/")
            for folder, _, names in os.walk(root) for name in names]


def _snapshot(job: Job, sd_root: str, title: str, items: list[tuple[str, bool]]) -> dict | None:
    return snapshots.create(sd_root, title, items, job.progress, job.check, lambda amount: job.plan(S_SNAPSHOT, [Part("snapshot", amount)]))


def _get_archive(job: Job, url: str | None, local: str | None, reuse: str | None, step: str, name: str, sized=lambda total: None) -> str:
    """要解压的压缩包：本地的直接用；在线的用已经下载好的，没有就下载。sized(总字节) 在知道有多大之后调，用来估后面的步骤。"""
    if not url:
        return local
    if reuse:
        return reuse
    job.plan(step, [Part("download")])          # 多大要连上服务器才知道
    job.step(step)
    meter, known = net.Meter(), None

    def show(done: int, total: int) -> None:
        nonlocal known
        if total != known:
            known = total
            job.plan(step, [Part("download", total)] if total else None)
            sized(total)
        job.progress(done / total if total else 0, meter.text(done, total, left=False))

    return source.fetch(url, name, show, job.check)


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
    """一块一块地写进卡，停止时不用等一个大文件写完。done(这个文件写了多少字节) 报进度。"""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest) and not os.access(dest, os.W_OK):
        os.chmod(dest, stat.S_IWRITE)
    got = 0
    with files.open(rel) as fin, open(dest, "wb") as fout:
        while block := fin.read(CRC_BLOCK):
            check()
            fout.write(block)
            got += len(block)
            if done:
                done(got)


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

def _plan_update(job: Job, plan: Plan) -> None:
    """开始前把每一步要做多少事说清楚，用来估剩余时间。真正做到那一步时再按数清楚的说一次。"""
    listing, sizes = plan.listing, plan.listing.sizes if plan.listing else {}
    saved = [n for n in plan.deletes if n.verdict.group not in NO_SNAPSHOT]
    amount = sum(n.size + n.files * FILE_COST for n in saved)
    if listing:
        job.plan(S_EXTRACT, [Part("unpack", listing.size)])
        if sizes:                               # 7z、rar 的要解压出来才知道
            batch = Batch(sizes.get(f, 0) for f in plan.installs)
            _plan_install(job, batch)
            if plan.mode != "install":          # 卡上有大气层：当作要装的文件卡上都有，会被覆盖
                amount += batch.total
    if not listing or sizes:
        job.plan(S_SNAPSHOT, [Part("snapshot", amount)])
    job.plan(S_CLEAN, [Part("clean", plan.delete_files)])
    if not (plan.picks.actions or plan.picks.restore):    # 只改设置，很快；要下载的事先不知道多大，不估
        job.plan(S_EXTRAS_DOWNLOAD, [Part("fixed", seconds=2)])
        job.plan(S_EXTRAS_INSTALL, [Part("fixed", seconds=2)])


def _plan_install(job: Job, batch: Batch) -> None:
    job.plan(S_INSTALL, [Part("install", batch.total)])
    job.plan(S_VERIFY, [Part("verify", batch.total)])


def update(job: Job, plan: Plan) -> dict:
    sd_root, listing, deletes = plan.card_path, plan.listing, plan.deletes
    unsafe = [n.path for n in deletes if not plan.ruleset.may_delete(n.path)]
    if unsafe:
        raise OSError(f"这里不是存储卡，不会删除 {unsafe[0]}")
    url = listing.location if listing and listing.kind == "online" else None
    work_dir = source.work_dir() if listing else None
    scratch = None                      # 附加功能的临时文件
    files = None
    _plan_update(job, plan)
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
            batch = Batch(files.size(f) for f in installs)
            _plan_install(job, batch)

        done: list[str] = []
        more: ultra.Result | None = None
        if plan.picks:
            # 在「装好以后的卡」上演：卡上的，去掉要清理的，再叠上整合包里要装的
            job.step(S_EXTRAS_DOWNLOAD)
            scratch = source.work_dir()
            base = ultra.Base(sd_root, [n.path.replace("\\", "/") for n in deletes], (files, installs) if listing else None)
            done, more = _prepare(job, base, plan.picks, plan.texts, plan.env, scratch, sd_root)
            job.plan(S_EXTRAS_INSTALL, [Part("install", _writes(more).total)])

        snapshot_meta = None
        if plan.snapshot:
            job.step(S_SNAPSHOT)
            # 要清掉的和要被覆盖的可能是同一个文件，按路径去重。游戏、影音和虚拟系统太大，不进快照
            items = list({path.lower(): (path, is_dir) for path, is_dir in
                          [(f, False) for f in installs if os.path.isfile(os.path.join(sd_root, f))]
                          + _touched(sd_root, more)
                          + [(n.path.replace("\\", "/"), n.is_dir) for n in deletes if n.verdict.group not in NO_SNAPSHOT]}.values())
            snapshot_meta = _snapshot(job, sd_root, plan.snapshot_title, items)

        deleted = 0
        if deletes:
            job.step(S_CLEAN, danger=True)
            total = sum(n.files for n in deletes) or 1
            for node in deletes:
                job.check()
                _force_remove(_inside(sd_root, node.path))
                deleted += node.files
                job.progress(deleted / total, f"{deleted} / {total}", node.path)
            _prune_empty(sd_root, [n.path for n in deletes], plan.ruleset)

        if listing:
            try:
                job.step(S_INSTALL, danger=True)
                for index, rel in enumerate(installs, 1):
                    job.check()
                    _write(files, rel, _inside(sd_root, rel), job.check,
                           lambda got: job.progress(batch.frac(index - 1, got), f"{index - 1} / {len(installs)}", rel))
                    job.progress(batch.frac(index), f"{index} / {len(installs)}", rel)

                job.step(S_VERIFY)
                for index, rel in enumerate(installs, 1):
                    job.check()
                    if not files.same(rel, os.path.join(sd_root, rel)):
                        raise OSError(f"校验失败：{rel} 写到存储卡上的内容和整合包不一致，请检查存储卡后重试")
                    job.progress(batch.frac(index), f"{index} / {len(installs)}", rel)
            except zipfile.BadZipFile:
                raise _broken(url, "整合包") from None

        if more and (more.writes or more.removes):
            job.step(S_EXTRAS_INSTALL, danger=True)
            _install_extras(job, sd_root, more)
        elif plan.picks:
            job.step(S_EXTRAS_INSTALL)          # 设置和卡上一样，没有要写的

        # 在线下载的包不删，关掉窗口前再装一次不用重新下载（见 core/source.py）
        return {"deleted": deleted, "installed": len(installs), "kept": sum(n.verdict.keep for n in plan.nodes),
                "extras": done,
                "snapshot": snapshot_meta, "package": bool(listing), "mode": plan.mode,
                "ams": listing.ams if listing else None, "hos": listing.hos if listing else None}
    finally:
        if files:
            files.close()
        for folder in (work_dir, scratch):
            if folder:
                source.remove_work_dir(folder)


# ---- 附加功能 ----

def _prepare(job: Job, base: ultra.Base, picks: extras.Picks, texts: dict, env: dict, scratch: str,
             sd_root: str | None = None) -> tuple[list[str], ultra.Result]:
    """在虚拟的卡上把要做的下载内容和设置照做一遍（要下载的这时候下载），得出要写什么、删什么（见 core/extras.py）。
    picks.keep：sd_root 是换包前的卡，那上面现在的设置，整合包装好后变了的也改回来。
    返回真的做了的项的名字，和要写进卡的东西。"""
    state = {"index": 0, "total": 1, "title": "", "local": {}}

    def fetch(url: str) -> str:
        meter = net.Meter()
        try:
            # 这个窗口里下载过、服务器上也没换，就直接用；换了或者问不到以外的情况都重新下
            path = source.lookup(url, source.remote_identity(url)) or source.fetch(
                url, os.path.basename(url.split("?", 1)[0]) or "extra.bin",
                lambda got, total: job.progress((state["index"] + (got / total if total else 0)) / state["total"],
                                                meter.text(got, total).replace("剩余", "这个文件剩余"), state["title"]), job.check)
        except Cancelled:
            raise
        except Exception as exc:
            raise ultra.Failure(api.explain(exc)) from None
        state["local"][path] = url
        return path

    def on_item(index: int, total: int, item: extras.Item) -> None:
        state.update(index=index, total=total or 1, title=item.title)
        job.check()
        job.progress(index / (total or 1), f"{index + 1} / {total}", item.title)

    disk = ultra.Disk(base, scratch, fetch)
    try:
        catalog = extras.build(disk, texts)
        if (picks.keep or picks.restore) and sd_root:
            card = ultra.Disk(ultra.Base(sd_root), scratch)
            kept = extras.carried(extras.build(card, texts), card, catalog, disk, picks.tweaks) if picks.keep else {}
            lost = extras.lost_downloads(catalog, picks.paths, card, disk, picks.actions) if picks.restore else []
            picks = extras.Picks(picks.actions + lost, {**kept, **picks.tweaks})
        done = extras.apply(catalog, picks, disk, env, texts, on_item)
    except ultra.Failure as exc:
        raise OSError(str(exc)) from None
    finally:
        for path in disk.bad:               # 下载下来解压不了的，从缓存里删掉，重试会重新下载
            if path in state["local"]:
                source.drop(state["local"][path])
    job.progress(1, f"{state['total']} / {state['total']}", "")
    return done, disk.result()


def _touched(sd_root: str, result: ultra.Result | None) -> list[tuple[str, bool]]:
    """附加功能会覆盖和删掉的、卡上本来就有的东西，(相对路径, 是否文件夹)，给快照用。"""
    if not result:
        return []
    paths = [w.rel for w in result.writes] + list(result.removes)
    return [(p, os.path.isdir(os.path.join(sd_root, p))) for p in paths if os.path.exists(os.path.join(sd_root, p))]


def extras_only(job: Job, sd_root: str, picks: extras.Picks, texts: dict, env: dict, snapshot: bool,
                title: str = "安装下载内容") -> dict:
    """「附加功能」页上直接写进卡：不动整合包，也不清理卡上别的东西。"""
    scratch = source.work_dir()
    if not picks.actions:                       # 只改设置，很快；要下载的事先不知道多大，不估
        job.plan(S_EXTRAS_DOWNLOAD, [Part("fixed", seconds=2)])
    try:
        job.step(S_EXTRAS_DOWNLOAD)
        done, result = _prepare(job, ultra.Base(sd_root), picks, texts, env, scratch)
        job.plan(S_EXTRAS_INSTALL, [Part("install", _writes(result).total)])
        meta = None
        if snapshot and result.writes + result.removes:
            job.step(S_SNAPSHOT)
            meta = _snapshot(job, sd_root, title, _touched(sd_root, result))
        job.step(S_EXTRAS_INSTALL, danger=True)
        _install_extras(job, sd_root, result)
        return {"extras": done, "files": len(result.writes), "snapshot": meta}
    finally:
        source.remove_work_dir(scratch)


def _writes(result: ultra.Result) -> Batch:
    return Batch(w.size for w in result.writes)


def _install_extras(job: Job, sd_root: str, result: ultra.Result) -> None:
    total, batch = len(result.writes) or 1, _writes(result)
    for rel in result.removes:
        job.check()
        _force_remove(_inside(sd_root, rel))
    archives: dict[str, zipfile.ZipFile] = {}
    try:
        for count, w in enumerate(result.writes, 1):
            job.check()
            dest = _inside(sd_root, w.rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest) and not os.access(dest, os.W_OK):
                os.chmod(dest, stat.S_IWRITE)
            if w.member is None:
                if w.path:
                    shutil.copyfile(w.path, dest)
                else:
                    open(dest, "wb").close()        # 空文件（touch、清空的 ini）
            else:
                archive = archives.get(w.path) or archives.setdefault(w.path, zipfile.ZipFile(w.path))
                with archive.open(w.member) as fin, open(dest, "wb") as fout:   # 读完会核对 CRC，不对抛 BadZipFile
                    while block := fin.read(CRC_BLOCK):
                        job.check()
                        fout.write(block)
            if w.path and os.path.getsize(dest) != w.size:
                raise OSError(f"校验失败：{w.rel} 写到存储卡上的大小不对，请检查存储卡后重试")
            job.progress(batch.frac(count), f"{count} / {total}", w.rel)
    except zipfile.BadZipFile:
        for url in result.urls:
            source.drop(url)
        raise OSError("附加内容的压缩包是坏的（读出来的内容校验不对），重试会重新下载") from None
    finally:
        for archive in archives.values():
            archive.close()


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

    def sized(total: int) -> None:              # 固件是加密的，压不小：先当解压后和压缩包一样大
        job.plan(F_EXTRACT, [Part("unpack", total)])
        job.plan(F_COPY, [Part("install", total)])

    archive = _get_archive(job, url, item.get("path"), reuse, F_DOWNLOAD, os.path.basename(item.get("file") or "firmware.zip"), sized)
    sized(os.path.getsize(archive))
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
        todo = files.files()
        batch = Batch(files.size(f) for f in todo)
        job.plan(F_COPY, [Part("install", batch.total)])
        job.step(F_COPY, danger=not fresh)

        def show(index: int, rel: str, got: int = 0) -> None:
            """显示的是文件数（下载才按 MB）；进度条在一个大文件里也跟着走。"""
            job.progress(batch.frac(index, got), f"{index} / {len(todo)} 个文件", rel)

        try:
            for index, rel in enumerate(todo):
                show(index, rel)
                _write(files, rel, os.path.join(target, rel), job.check, lambda got: show(index, rel, got))
            show(len(todo), "")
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


# ---- 软件商店 ----

def store_app(job: Job, sd_root: str, pkg: dict, snapshot: bool = True) -> dict:
    """从商店装一个软件，或更新到新版本：下载加密 zip → 解密 → 解到卡上 → 写商店记录。

    更新时，旧版装过、新版里没有的文件装好后删掉。pkg 是 repo.json 里的一项（见 core/store.py）。
    下载的加密包按窗口缓存（和整合包一样），解密出来的明文临时文件装完就删。
    """
    name = pkg["name"]
    title = pkg.get("title") or name
    url = store.zip_url(name)
    was = name in store.installed(sd_root)

    def sized(total: int) -> None:              # 装进卡多大要解开才知道，先当和包差不多大
        job.plan(S_STORE_DECRYPT, [Part("fixed", seconds=1 + total / DECRYPT_SPEED)])
        job.plan(S_SNAPSHOT, [Part("snapshot", total)] if was else [])
        job.plan(S_STORE_INSTALL, [Part("install", total)])

    enc = _get_archive(job, url, None, None, S_STORE_DOWNLOAD, f"{name}.zip", sized)
    sized(os.path.getsize(enc))
    work_dir = source.work_dir()
    dec = os.path.join(work_dir, f"{name}.zip")
    files = None
    try:
        job.step(S_STORE_DECRYPT)
        try:
            store_decrypt.decrypt(enc, dec)
        except Exception as exc:
            source.drop(url)                 # 多半是下坏了，重试会重新下
            raise OSError(f"解密失败：{api.explain(exc)}") from None

        files = _open_zip(dec, "", None)
        names = files.files()
        zip_by_rel = {store.norm_rel(n): n for n in names if store.norm_rel(n) not in (store.RECORD, store.INFO)}
        if not zip_by_rel:
            raise OSError("这个商店软件的包里没有要装的文件")

        # manifest.install 定义了每个文件的标志（U/E/G/L），按它来装（见 core/store.py）
        rec_entry = next((n for n in names if store.norm_rel(n) == store.RECORD), None)
        man_text = ""
        if rec_entry:
            try:
                man_text = files.open(rec_entry).read().decode("utf-8", "replace")
            except (OSError, zipfile.BadZipFile):
                man_text = ""
        entries = store.parse_manifest(man_text)
        if not entries:                              # 包里没 manifest：所有文件都当 U 覆盖（老办法）
            entries = [("U", rel) for rel in zip_by_rel]

        todo = []            # [(rel, zip_entry)] 这回真正要写进卡的
        owned = set()        # 这软件「拥有」的文件（U/E），更新时据此清旧版多出来的
        for flag, rel in entries:
            if flag in store.OVERWRITE:
                owned.add(rel)
            entry = zip_by_rel.get(rel)
            if entry is None or flag == "L":
                continue                             # 不在包里 / 本地文件：不写
            if flag == "G" and os.path.isfile(_inside(sd_root, rel)):
                continue                             # G：卡上已有就跳过，保住用户改过的（多半是配置）
            todo.append((rel, entry))
        if not todo and not owned:
            raise OSError("这个商店软件的包里没有要装的文件")

        # 更新：旧版 manifest 里 U/E 的文件，这回没有了的，装好后删掉（不碰 G/用户配置）
        old_owned = {rel for flag, rel in store.record_entries(sd_root, name) if flag in store.OVERWRITE}
        stale = [p for p in old_owned if p not in owned]

        batch = Batch(files.size(entry) for _, entry in todo)
        job.plan(S_STORE_INSTALL, [Part("install", batch.total)])
        meta = None
        if snapshot:
            job.step(S_SNAPSHOT)
            touched = [(p, False) for p in [r for r, _ in todo] + stale if os.path.isfile(_inside(sd_root, p))]
            if touched:
                meta = _snapshot(job, sd_root, f"{'更新' if was else '安装'} {title}", touched)

        try:
            job.step(S_STORE_INSTALL, danger=True)
            total = len(todo)
            for index, (rel, entry) in enumerate(todo, 1):
                job.check()
                dest = _inside(sd_root, rel)
                _write(files, entry, dest, job.check,
                       lambda got: job.progress(batch.frac(index - 1, got), f"{index - 1} / {total}", rel))
                if os.path.getsize(dest) != files.size(entry):
                    raise OSError(f"校验失败：{rel} 写到存储卡上的大小不对，请检查存储卡后重试")
                job.progress(batch.frac(index), f"{index} / {total}", rel)
        except zipfile.BadZipFile:
            raise _broken(url, "商店软件") from None

        # 写商店记录：manifest.install（原样，标志不丢）和 info.json（带上版本，和商店写的一致）
        rec_dir = store.record_dir(sd_root, name)
        os.makedirs(rec_dir, exist_ok=True)
        if rec_entry:
            _write(files, rec_entry, os.path.join(rec_dir, store.RECORD), job.check)
        else:
            with open(os.path.join(rec_dir, store.RECORD), "w", encoding="utf-8") as f:
                f.write("".join(f"U: /{rel}\n" for rel, _ in todo))
        info_entry = next((n for n in names if store.norm_rel(n) == store.INFO), None)
        info: dict = {}
        if info_entry:
            try:
                info = json.loads(files.open(info_entry).read().decode("utf-8-sig", "replace"))
            except ValueError:
                info = {}
        if not isinstance(info, dict):
            info = {}
        info.setdefault("version", pkg.get("version") or "")
        for key in ("name", "title", "author"):
            if pkg.get(key) and key not in info:
                info[key] = pkg[key]
        with open(os.path.join(rec_dir, store.INFO), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)

        if man_text.strip():                 # 顺手缓存这个包的清单（核对已装/换包补记录用，省得再解密）
            try:
                cache = store.load_file_cache()
                store.cache_put(cache, name, pkg.get("md5"), man_text, str(info.get("version") or ""))
                store.save_file_cache(cache)
            except OSError:
                pass

        for rel in stale:                    # 更新：删掉旧版多出来的文件
            job.check()
            _force_remove(_inside(sd_root, rel))

        return {"name": name, "title": title, "version": str(info.get("version") or ""),
                "files": len(todo), "removed": len(stale), "update": was, "snapshot": meta}
    finally:
        if files:
            files.close()
        source.remove_work_dir(work_dir)


class _NullJob:
    """核对已装时下载/解密用：不报进度、不响应停止。"""
    def plan(self, *a, **k): pass
    def step(self, *a, **k): pass
    def progress(self, *a, **k): pass
    def check(self): pass


def store_manifest_info(pkg: dict) -> dict:
    """下载+解密一个商店包，读出 manifest.install 原文和版本（给「核对已装」缓存用，不写卡）。"""
    name = pkg["name"]
    enc = _get_archive(_NullJob(), store.zip_url(name), None, None, S_STORE_DOWNLOAD, f"{name}.zip")
    work_dir = source.work_dir()
    dec = os.path.join(work_dir, f"{name}.zip")
    files = None
    try:
        store_decrypt.decrypt(enc, dec)
        files = _open_zip(dec, "", None)
        names = files.files()
        man_entry = next((n for n in names if store.norm_rel(n) == store.RECORD), None)
        man_text = files.open(man_entry).read().decode("utf-8", "replace") if man_entry else ""
        info_entry = next((n for n in names if store.norm_rel(n) == store.INFO), None)
        version = ""
        if info_entry:
            try:
                data = json.loads(files.open(info_entry).read().decode("utf-8-sig", "replace"))
                version = str(data.get("version") or "") if isinstance(data, dict) else ""
            except ValueError:
                version = ""
        # 顺手算出每个 U/E 文件解密后的 md5，给「和最新包逐字节比对」判版本用。
        want = {rel: entry for entry in names for rel in [store.norm_rel(entry)]}
        hashes = {}
        for flag, rel in store.parse_manifest(man_text):
            if flag in store.OVERWRITE and rel in want:
                try:
                    hashes[rel] = hashlib.md5(files.open(want[rel]).read()).hexdigest()
                except (KeyError, OSError):
                    pass
        return {"manifest": man_text, "version": version or str(pkg.get("version") or ""), "hashes": hashes}
    finally:
        if files:
            files.close()
        source.remove_work_dir(work_dir)


def store_adopt(sd_root: str, pkg: dict, entry: dict) -> bool:
    """换包后补记录：把已经在卡上的商店软件登记进 .get（manifest 原样 + info.json 版本），不动卡上文件。"""
    man = (entry or {}).get("manifest") or ""
    if not man.strip():
        return False
    rec_dir = store.record_dir(sd_root, pkg["name"])
    os.makedirs(rec_dir, exist_ok=True)
    with open(os.path.join(rec_dir, store.RECORD), "w", encoding="utf-8") as f:
        f.write(man)
    info = {"version": entry.get("version") or str(pkg.get("version") or "")}
    for key in ("name", "title", "author"):
        if pkg.get(key):
            info[key] = pkg[key]
    with open(os.path.join(rec_dir, store.INFO), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False)
    return True


def store_remove(job: Job, sd_root: str, name: str, snapshot: bool = True) -> dict:
    """删掉商店装的一个软件：照记录的 manifest.install，删 U/G/L 文件、保留 E，再删商店记录。"""
    title = name
    try:
        with open(os.path.join(store.record_dir(sd_root, name), store.INFO), encoding="utf-8-sig") as f:
            title = json.load(f).get("title") or name
    except (OSError, ValueError):
        pass
    victims = [rel for flag, rel in store.record_entries(sd_root, name) if flag in store.UNINSTALL]
    job.plan(S_STORE_REMOVE, [Part("clean", len(victims))])

    meta = None
    if snapshot:
        job.step(S_SNAPSHOT)
        touched = [(p, False) for p in victims if os.path.isfile(_inside(sd_root, p))]
        if touched:
            meta = _snapshot(job, sd_root, f"删除 {title}", touched)

    job.step(S_STORE_REMOVE, danger=True)
    removed = 0
    total = len(victims)
    for index, rel in enumerate(victims, 1):
        job.check()
        path = _inside(sd_root, rel)
        if os.path.isfile(path):
            _force_remove(path)
            _prune_empty_dirs(sd_root, os.path.dirname(rel))
            removed += 1
        job.progress(index / total if total else 1, f"{index} / {total}", rel)
    _force_remove(store.record_dir(sd_root, name))              # 删商店记录
    return {"name": name, "title": title, "removed": removed, "update": False, "snapshot": meta}


# ---- 快照 ----

def restore(job: Job, snapshot_id: str, sd_root: str) -> dict:
    job.plan(R_RESTORE, [Part("install")])
    job.step(R_RESTORE, danger=True)
    return {"files": snapshots.restore(snapshot_id, sd_root, job.progress, job.check, lambda amount: job.plan(R_RESTORE, [Part("install", amount)]))}
