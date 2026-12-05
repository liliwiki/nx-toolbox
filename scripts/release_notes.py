"""把 docs/release-notes 里的中英文说明拼成 GitHub Release 的正文。

用法（在仓库根目录）：
    python scripts/release_notes.py v1.2.0 > release-notes.md
    gh release create v1.2.0 <文件> --title v1.2.0 --notes-file release-notes.md

Release 标题就是标签。正文先是英文（<标签>-en.md），然后是 <!-- zh-CN --> 标记和折叠起来的
中文（<标签>-zh-CN.md，没有就用 <标签>.md）。Release 页面默认显示英文，中文折叠在下面。
两份里互相跳转的 "[English →]" / "[简体中文 →]" 行去掉；指向仓库文件的相对链接改成完整网址。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "docs" / "release-notes"
ZH_MARKER = "<!-- zh-CN -->"
LINK_LINE = re.compile(r"^\[(English|简体中文|中文|中文版) →\]\(.*\)\s*$")
RELATIVE = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)")


def repo_url() -> str:
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    url = re.sub(r"\.git$", "", url)
    url = re.sub(r"^git@github\.com:", "https://github.com/", url)
    return url


def read(path: Path, repo: str) -> str:
    lines = path.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
    text = "\n".join(line for line in lines if not LINK_LINE.match(line)).strip()

    def absolute(m: re.Match) -> str:
        target = (NOTES / m.group(1)).resolve().relative_to(ROOT).as_posix()
        return f"]({repo}/blob/main/{target})"

    return RELATIVE.sub(absolute, text)


def build(tag: str) -> str:
    repo = repo_url()
    en = NOTES / f"{tag}-en.md"
    zh = next((p for p in (NOTES / f"{tag}-zh-CN.md", NOTES / f"{tag}.md") if p.exists()), None)
    if not en.exists() or zh is None:
        raise SystemExit(f"docs/release-notes 里要有 {tag}-en.md 和 {tag}-zh-CN.md（或 {tag}.md）")
    return (f"{read(en, repo)}\n\n{ZH_MARKER}\n<details>\n<summary>简体中文</summary>\n\n"
            f"{read(zh, repo)}\n\n</details>\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stdout.write(build(sys.argv[1]))
