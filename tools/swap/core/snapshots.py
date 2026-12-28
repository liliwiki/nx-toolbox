"""快照：更新前把要清掉和要覆盖的文件存一份，之后可以放回去。"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from nxsdk import api, tidy
from nxsdk.eta import Batch

SNAPSHOT_DIR = api.DATA_DIR / "snapshots"
INDEX_FILE = SNAPSHOT_DIR / "index.json"
_ID = re.compile(r"\d{8}_\d{6}")
MAX_SNAPSHOTS = 10
_made: str | None = None        # 正在做的这件事之前存的那份


def _load() -> list[dict]:
    try:
        return json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(index: list[dict]) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")


def list_all() -> list[dict]:
    return list(reversed(_load()))


def total_mb() -> float:
    return round(sum(s.get("mb", 0) for s in _load()), 1)


def _files_of(sd_root: str, items: list[tuple[str, bool]]):
    for rel, is_dir in items:
        source = os.path.join(sd_root, rel)
        if not is_dir:
            if os.path.isfile(source):
                yield rel
            continue
        for folder, _, names in os.walk(source):
            for name in names:
                yield os.path.relpath(os.path.join(folder, name), sd_root)


def create(sd_root: str, title: str, items: list[tuple[str, bool]], progress, check, plan=lambda amount: None) -> dict | None:
    """items 是 (相对路径, 是否文件夹)。没有可备份的文件时返回 None。plan(总量) 在数清楚有多少之后调一次。"""
    # 一个文件可能既在要清掉的文件夹里、又在要覆盖的列表里
    files = list({os.path.normcase(os.path.normpath(f)): f for f in _files_of(sd_root, items)}.values())
    if not files:
        return None
    global _made
    snapshot_id = time.strftime("%Y%m%d_%H%M%S")
    target = SNAPSHOT_DIR / snapshot_id
    size = 0
    try:
        batch = Batch([os.path.getsize(os.path.join(sd_root, rel)) for rel in files])
        plan(batch.total)
        for index, rel in enumerate(files, 1):
            check()
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(os.path.join(sd_root, rel), dest)
            size += dest.stat().st_size
            progress(batch.frac(index), f"{index} / {len(files)}", rel)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    meta = {"id": snapshot_id, "time": time.strftime("%Y-%m-%d %H:%M"), "title": title, "sd": sd_root,
            "files": len(files), "mb": round(size / 1048576, 1), "finished": False}
    index = _load() + [meta]
    while len(index) > MAX_SNAPSHOTS:
        shutil.rmtree(SNAPSHOT_DIR / index.pop(0)["id"], ignore_errors=True)
    _save(index)
    _made = snapshot_id
    return meta


def begin() -> None:
    """要开始做一件事了，之后存的快照才算它的。"""
    global _made
    _made = None


def finished() -> None:
    """存完快照要做的事做成了。没做成的话，那份快照是卡没动过之前的样子，重试以后也还要留着。"""
    global _made
    if _made:
        _save([{**s, "finished": True} if s["id"] == _made else s for s in _load()])
        _made = None


def trim(count: int) -> None:
    """关掉工具后只留最近这么多份，再加上它们前面没做成的那几次。没存完的也删掉。"""
    index = _load()
    start = max(0, len(index) - count)
    while start and not index[start - 1].get("finished", True):          # 以前的版本不记这个，当作做成了
        start -= 1
    if start:
        for meta in index[:start]:
            tidy.remove(SNAPSHOT_DIR / meta["id"])
        _save(index[start:])
    known = {meta["id"] for meta in index}
    for folder in SNAPSHOT_DIR.iterdir() if INDEX_FILE.is_file() else ():
        if folder.is_dir() and folder.name not in known and _ID.fullmatch(folder.name):
            tidy.remove(folder)


def restore(snapshot_id: str, sd_root: str, progress, check, plan=lambda amount: None) -> int:
    source = SNAPSHOT_DIR / snapshot_id
    files = [p for p in source.rglob("*") if p.is_file()]
    if not files:
        raise OSError("这个快照里没有文件")
    batch = Batch([p.stat().st_size for p in files])
    plan(batch.total)
    for index, path in enumerate(files, 1):
        check()
        rel = path.relative_to(source)
        dest = Path(sd_root) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        progress(batch.frac(index), f"{index} / {len(files)}", str(rel))
    return len(files)


def delete(snapshot_id: str) -> None:
    index = _load()
    if any(s["id"] == snapshot_id for s in index):
        shutil.rmtree(SNAPSHOT_DIR / snapshot_id, ignore_errors=True)
        _save([s for s in index if s["id"] != snapshot_id])


def delete_all() -> None:
    for meta in _load():
        shutil.rmtree(SNAPSHOT_DIR / meta["id"], ignore_errors=True)
    _save([])
