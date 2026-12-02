"""工具箱自身的在线更新。

对外只发布一个 exe（单文件安装程序），更新也用它：
读更新清单 → 下载新的 exe 并核对 SHA-256 → 关掉自己 → 由新的 exe 把安装目录换成新版并启动。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
from pathlib import Path

from nxhost import install
from nxsdk import api as sdk

# 和 1.0 用同一份清单文件：1.0 读最外层的字段，2.0 读 "v2" 这一节
MANIFEST_URL = "https://download.liliwiki.com/toolbox/version.json"
MANIFEST_ENV = "NXTOOLBOX_UPDATE_URL"      # 测试时指向本地的清单
MANIFEST_SECTION = "v2"
UPDATE_DIR = sdk.DATA_DIR / "update"
INSTALLER_NAME = "NXToolbox-update.exe"
USER_AGENT = "NXToolbox/2"
DOWNLOAD_BLOCK = 256 * 1024
NOTES_LINK = "完整说明："


class UpdateError(Exception):
    pass


def manifest_url() -> str:
    return os.environ.get(MANIFEST_ENV) or MANIFEST_URL


def parse_notes(text: str) -> dict:
    """把更新说明拆开，给更新窗口一条条显示。格式见 release-notes.txt：

    第一行是这一版的一句话介绍（"2.0 预览版 2：" 后面的部分）；"- 标题：说明" 是一条要点；
    "完整说明：网址" 是发布页链接，只认 https；其余的行是放在最后的提示。
    旧版本的工具箱只会把整段文字原样显示，所以这个格式本身也要读得通。
    """
    headline, highlights, footer, link = "", [], [], ""
    for line in (raw.strip() for raw in text.strip().splitlines()):
        if not line:
            continue
        if line.startswith("- "):
            title, sep, desc = line[2:].partition("：")
            highlights.append({"title": title.strip(), "text": desc.strip()} if sep else {"title": "", "text": title.strip()})
        elif line.startswith(NOTES_LINK):
            link = line[len(NOTES_LINK):].strip()
        elif not headline and not highlights:
            name, _, intro = line.partition("：")
            headline = intro.strip() or name.strip()
        else:
            footer.append(line)
    return {"headline": headline, "highlights": highlights, "footer": "\n".join(footer),
            "link": link if link.startswith("https://") else ""}


def check(current: str, timeout: float = 10) -> dict:
    """返回 {"current", "latest", "newer", "notes", "date", "url", "sha256", "size",
    "headline", "highlights", "footer", "link"}。清单里没有拆好的要点（旧清单）就从 notes 里拆。"""
    req = urllib.request.Request(manifest_url(), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        manifest = json.loads(resp.read().decode("utf-8-sig"))[MANIFEST_SECTION]
    latest, notes = manifest["version"], manifest.get("notes", "")
    parsed = parse_notes(notes)
    if manifest.get("highlights"):
        parsed.update({k: manifest.get(k, parsed[k]) for k in ("headline", "highlights", "footer")})
    link = manifest.get("link") or parsed["link"]
    return {"current": current, "latest": latest, "newer": install.newer(latest, current),
            "notes": notes, "date": manifest.get("date", ""),
            "url": manifest["url"], "sha256": manifest["sha256"].lower(), "size": int(manifest.get("size", 0)),
            **parsed, "link": link if str(link).startswith("https://") else ""}


def download(info: dict, progress) -> Path:
    """下载新版的 exe 并核对校验值。progress(已下载, 总大小)。"""
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    target = UPDATE_DIR / INSTALLER_NAME
    digest = hashlib.sha256()
    req = urllib.request.Request(info["url"], headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(target, "wb") as out:
        total = int(resp.headers.get("Content-Length") or info["size"] or 0)
        done = 0
        while block := resp.read(DOWNLOAD_BLOCK):
            out.write(block)
            digest.update(block)
            done += len(block)
            progress(done, total)
    if digest.hexdigest() != info["sha256"]:
        target.unlink(missing_ok=True)
        raise UpdateError("下载的更新校验不通过，可能没下完整，请重试")
    return target


def launch_installer(installer: Path, target: Path) -> None:
    """让新的 exe 来替换安装目录。调用后当前进程应当立即退出。"""
    subprocess.Popen([str(installer), "--install-to", str(target), "--wait"], cwd=installer.parent,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)


def cleanup() -> None:
    """启动器启动时清掉上次更新下载的文件。它可能还没完全退出，删不掉就留到下次。"""
    shutil.rmtree(UPDATE_DIR, ignore_errors=True)
