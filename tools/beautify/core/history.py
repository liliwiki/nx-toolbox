"""修改记录：每次替换前把要覆盖的原文件（或 package3 里的那一段）存一份，之后可以撤销。

记录放在 %LOCALAPPDATA%\\NXToolbox\\v2\\beautify\\history\\<记录号>\\，里面是 record.json 和原来的内容。
撤销时先看卡上的文件是不是还是当时写进去的样子；之后又被改过（比如换了包、又替换了一次）就先告诉用户，确认了才撤销。

这里也放写卡的办法：整个文件先写到旁边的临时文件再换上去，写完读回来核对。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass

from nxsdk import api

ROOT = api.DATA_DIR / "beautify" / "history"
MAX_RECORDS = 50
TMP_SUFFIX = ".nxtb.tmp"


class WriteError(OSError):
    """写进去的内容读回来对不上。"""


def sha(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def inside(sd: str, rel: str) -> str:
    """卡上的相对路径 → 完整路径，不能跑到卡外面去（ini 里的路径是别人写的）。"""
    root = os.path.abspath(sd)
    full = os.path.abspath(os.path.join(root, rel.replace("/", os.sep)))
    if os.path.commonpath([os.path.normcase(root), os.path.normcase(full)]) != os.path.normcase(root) or full == root:
        raise ValueError(f"路径不在存储卡上：{rel}")
    return full


def read_file(sd: str, rel: str) -> bytes | None:
    try:
        with open(inside(sd, rel), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def read_region(sd: str, rel: str, offset: int, length: int) -> bytes | None:
    try:
        with open(inside(sd, rel), "rb") as f:
            f.seek(offset)
            data = f.read(length)
    except FileNotFoundError:
        return None
    return data if len(data) == length else None


def write_file(sd: str, rel: str, data: bytes) -> None:
    """先写临时文件再换上去，中途拔卡也不会留下写了一半的文件；写完读回来核对。"""
    full = inside(sd, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    tmp = full + TMP_SUFFIX
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, full)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    if sha(read_file(sd, rel)) != sha(data):
        raise WriteError(f"写进卡里的 {rel} 读回来对不上，卡可能有问题")


def write_region(sd: str, rel: str, offset: int, data: bytes) -> None:
    full = inside(sd, rel)
    with open(full, "r+b") as f:
        f.seek(offset)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    if sha(read_region(sd, rel, offset, len(data))) != sha(data):
        raise WriteError(f"写进卡里的 {rel} 读回来对不上，卡可能有问题")


def remove_file(sd: str, rel: str) -> None:
    try:
        os.remove(inside(sd, rel))
    except FileNotFoundError:
        pass


@dataclass
class Change:
    rel: str
    kind: str                        # file：整个文件；region：文件里的一段（package3 的开机画面）
    existed: bool                    # 改之前文件在不在
    blob: str | None                 # 原来的内容存在记录文件夹里的哪个文件
    offset: int = 0
    length: int = 0
    after: str | None = None         # 改完之后内容的哈希，撤销前用来判断有没有被别人又改过


class Recorder:
    """一次替换：改之前 keep_*，全部写完 commit；中途出错 rollback 把已经改的放回去。"""

    def __init__(self, sd: str, card: dict, item: str, title: str) -> None:
        self.sd, self.card, self.item, self.title = sd, card, item, title
        self.id = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"
        self.dir = ROOT / self.id
        self.changes: list[Change] = []

    def _blob(self, data: bytes) -> str:
        self.dir.mkdir(parents=True, exist_ok=True)
        name = f"{len(self.changes)}.bin"
        (self.dir / name).write_bytes(data)
        return name

    def keep_file(self, rel: str) -> None:
        if any(c.rel == rel for c in self.changes):
            return
        data = read_file(self.sd, rel)
        self.changes.append(Change(rel, "file", data is not None, self._blob(data) if data is not None else None))

    def keep_region(self, rel: str, offset: int, length: int) -> None:
        data = read_region(self.sd, rel, offset, length)
        if data is None:
            raise FileNotFoundError(f"读不到 {rel}")
        self.changes.append(Change(rel, "region", True, self._blob(data), offset, length))

    def rollback(self) -> None:
        try:
            for change in reversed(self.changes):
                _restore(self.sd, change, self.dir)
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)

    def commit(self, detail: str = "") -> dict:
        for change in self.changes:
            change.after = _current(self.sd, change)
        record = {"id": self.id, "time": time.strftime("%Y-%m-%d %H:%M"), "card": self.card, "item": self.item,
                  "title": self.title, "detail": detail, "changes": [asdict(c) for c in self.changes]}
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        _prune()
        return _public(record)


def _current(sd: str, change: Change) -> str | None:
    if change.kind == "region":
        return sha(read_region(sd, change.rel, change.offset, change.length))
    return sha(read_file(sd, change.rel))


def _restore(sd: str, change: Change, folder) -> None:
    if change.kind == "region":
        write_region(sd, change.rel, change.offset, (folder / change.blob).read_bytes())
    elif change.existed:
        write_file(sd, change.rel, (folder / change.blob).read_bytes())
    else:
        remove_file(sd, change.rel)


def _public(record: dict) -> dict:
    return {k: record[k] for k in ("id", "time", "card", "item", "title", "detail")} | {
        "files": sorted({c["rel"] for c in record["changes"]})}


def _load(record_id: str) -> dict | None:
    if not record_id or "/" in record_id or "\\" in record_id or ".." in record_id:
        return None
    try:
        return json.loads((ROOT / record_id / "record.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _all() -> list[dict]:
    if not ROOT.is_dir():
        return []
    records = [r for r in (_load(p.name) for p in ROOT.iterdir() if p.is_dir()) if r]
    return sorted(records, key=lambda r: r["id"], reverse=True)


def _prune() -> None:
    for old in _all()[MAX_RECORDS:]:
        shutil.rmtree(ROOT / old["id"], ignore_errors=True)


def records(card_key: str | None = None) -> list[dict]:
    """修改记录，新的在前。card_key 给了就只要这张卡的。"""
    return [_public(r) for r in _all() if card_key is None or r["card"].get("key") == card_key]


def latest(card_key: str, item: str) -> dict | None:
    return next((r for r in records(card_key) if r["item"] == item), None)


def changed_since(sd: str, record_id: str) -> list[str]:
    """这次修改之后，卡上又被改过的文件。"""
    record = _load(record_id)
    if record is None:
        raise KeyError(record_id)
    return [c["rel"] for c in record["changes"] if _current(sd, Change(**c)) != c["after"]]


def undo(sd: str, record_id: str) -> dict:
    """把这次修改之前的内容放回卡上，然后删掉这条记录。"""
    record = _load(record_id)
    if record is None:
        raise KeyError(record_id)
    folder = ROOT / record_id
    for change in reversed([Change(**c) for c in record["changes"]]):
        _restore(sd, change, folder)
    shutil.rmtree(folder, ignore_errors=True)
    return _public(record)


def forget(record_id: str) -> None:
    if _load(record_id) is not None:
        shutil.rmtree(ROOT / record_id, ignore_errors=True)
