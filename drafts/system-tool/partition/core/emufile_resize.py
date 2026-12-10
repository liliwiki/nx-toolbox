"""从换卡工具 tools/partition/core/emufile.py 摘出来的：按新的大小建文件式虚拟系统的镜像文件。"""

from __future__ import annotations

from pathlib import Path

from core.emufile import MAX_PARTS, SINGLE_LIMIT, SPLIT_BYTES, SplitFiles, gpp_paths, part_names


def layout_for(total: int) -> list[int]:
    """镜像有 total 字节时每个文件多大，和 hekate 建的一样。"""
    if total <= SINGLE_LIMIT:
        return [total]
    sizes = [SPLIT_BYTES] * (total // SPLIT_BYTES)
    if total % SPLIT_BYTES:
        sizes.append(total % SPLIT_BYTES)
    return sizes


def create(folder: Path, total: int) -> SplitFiles:
    """建好一组新的镜像文件，先把大小定下来，让文件系统给它们分连续的空间。"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for old in gpp_paths(folder):
        old.unlink()
    paths = []
    for name, size in zip(part_names(MAX_PARTS), layout_for(total)):
        path = folder / name
        with open(path, "wb") as handle:
            handle.truncate(size)
        paths.append(path)
    return SplitFiles(paths, writable=True)
