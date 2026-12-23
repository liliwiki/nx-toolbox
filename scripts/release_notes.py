"""用 docs/release-notes 里的英文说明生成 GitHub Release 的正文。

用法（在仓库根目录）：
    python scripts/release_notes.py v1.2.0 > release-notes.md
    gh release create v1.2.0 <文件> --title v1.2.0 --notes-file release-notes.md --latest

每一版都是正式发布，不加 --prerelease。Release 标题就是标签。正文是英文说明（<标签>-en.md），开头的 "[简体中文 →](<标签>-zh-CN.md)"
（中文说明没有 -zh-CN 后缀时是 <标签>.md）和其他指向仓库文件的相对链接改成当前分支上的完整网址，点了跳到中文说明
（所以要在 main 上运行，并先推送）。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "docs" / "release-notes"
RELATIVE = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)")


def repo_url() -> str:
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    url = re.sub(r"\.git$", "", url)
    url = re.sub(r"^git@github\.com:", "https://github.com/", url)
    return url


def branch() -> str:
    return subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def read(path: Path, repo: str, ref: str) -> str:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()

    def absolute(m: re.Match) -> str:
        target = (NOTES / m.group(1)).resolve().relative_to(ROOT).as_posix()
        return f"]({repo}/blob/{ref}/{target})"

    return RELATIVE.sub(absolute, text)


def build(tag: str) -> str:
    repo = repo_url()
    en = NOTES / f"{tag}-en.md"
    zh = next((p for p in (NOTES / f"{tag}-zh-CN.md", NOTES / f"{tag}.md") if p.exists()), None)
    if not en.exists() or zh is None:
        raise SystemExit(f"docs/release-notes 里要有 {tag}-en.md 和 {tag}-zh-CN.md（或 {tag}.md）")
    return read(en, repo, branch()) + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stdout.write(build(sys.argv[1]))
