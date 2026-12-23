"""Switch 软件商店（hb-appstore / libget）：列出商店软件、读卡上装了哪些，和装/更新时用到的小工具。

商店的插件 zip 是加密的（见 nxsdk.store_decrypt），解密后是标准 libget 包：
  - manifest.install：每行 `U: <卡上路径>`，列出这个软件装了哪些文件；
  - info.json：版本号；
  - 其余条目就是要装到卡上的文件，条目名就是它在卡上的路径。
装一个软件 = 把这些文件解到卡上，再把 manifest.install 和 info.json 记到
switch/appstore/.get/packages/<名字>/（商店自己也是记在这，rules.store_apps 认的就是它）。

真正的下载、解密、写卡在 core/run.py 的 store() 里（要联网、要进度条）。
"""
from __future__ import annotations

import json
import os

from core import rules
from core.rules import STORE_DIR
from nxsdk import api, net

BASE = "https://download.nswiki.cn/gayking/store"
REPO = f"{BASE}/repo.json"
RECORD = "manifest.install"
INFO = "info.json"
FIELDS = ("name", "title", "version", "author", "description", "details", "category", "updated", "binary", "md5")

# 本地缓存每个商店包该装哪些文件（解密一次后存起来），用来判断「卡上装了但没记录」的软件。
# {名字: {"md5":.., "files":[U/E 相对路径], "manifest":"原文", "version":".."}}
FILE_CACHE = api.DATA_DIR / "store_files.json"
SCAN_MAX_KB = 6000      # 比这大的包不解密去核对（太慢），只靠记录/binary 认


def zip_url(name: str) -> str:
    return f"{BASE}/zips/{name}.zip"


def icon_url(name: str) -> str:
    return f"{BASE}/packages/{name}/icon.png"


def screen_url(name: str) -> str:
    return f"{BASE}/packages/{name}/screen.png"


def catalog() -> list[dict]:
    """商店里所有软件（repo.json）。联网。"""
    with net.open_url(REPO, {"Accept-Encoding": "identity"}, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8-sig", "replace"))
    return [{k: p.get(k) for k in FIELDS} for p in data.get("packages", [])
            if isinstance(p, dict) and p.get("name")]


def installed(sd_root: str) -> dict[str, str]:
    """卡上商店装的软件：名字 → 版本（读 switch/appstore/.get/packages）。"""
    folder = os.path.join(sd_root, *STORE_DIR.split("/"))
    found: dict[str, str] = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        if os.path.isfile(os.path.join(folder, name, RECORD)):
            found[name] = rules.store_version(sd_root, name)
    return found


def norm_rel(entry: str) -> str:
    """zip 里的条目名 / manifest 里的路径 → 卡上的相对路径（去掉开头的斜杠）。"""
    return entry.replace("\\", "/").lstrip("/")


def record_dir(sd_root: str, name: str) -> str:
    return os.path.join(sd_root, *STORE_DIR.split("/"), name)


# manifest.install 每行开头一个字母，定义这个文件装/更新/卸载时怎么处理（libget 的规矩）：
#   U 每次更新都覆盖，卸载时删；
#   E 覆盖，但卸载时保留；
#   G 只有卡上没有时才写（保住用户改过的配置），卸载时删；
#   L 本地文件，不从包里解。
FLAGS = "UEGL"
OVERWRITE = "UE"       # 装/更新时覆盖写卡的
UNINSTALL = "UGL"      # 卸载时要删的（E 保留）


def parse_manifest(text: str) -> list[tuple[str, str]]:
    """manifest.install 文本 → [(标志, 卡上相对路径), ...]，保持原顺序。行格式 `X: /路径`。"""
    out: list[tuple[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if len(line) >= 2 and line[0] in FLAGS and line[1] == ":":
            rel = norm_rel(line[2:].strip())
            if rel:
                out.append((line[0], rel))
    return out


def record_manifest(sd_root: str, name: str) -> str:
    """卡上已装记录里的 manifest.install 原文（没有就返回空串）。"""
    try:
        with open(os.path.join(record_dir(sd_root, name), RECORD), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def record_entries(sd_root: str, name: str) -> list[tuple[str, str]]:
    """已装记录里列的 (标志, 相对路径)。"""
    return parse_manifest(record_manifest(sd_root, name))


def record_files(sd_root: str, name: str) -> list[str]:
    """已装记录 manifest.install 里列的所有文件（相对卡的路径），不分标志。"""
    return [rel for _flag, rel in record_entries(sd_root, name)]


# ---- 「卡上装了但没记录」的识别：靠 binary 文件或该装的文件在不在卡上 ----

def on_card(sd_root: str, rel: str) -> bool:
    rel = norm_rel(rel)
    return bool(rel) and os.path.isfile(os.path.join(sd_root, *rel.split("/")))


def files_on_card(sd_root: str, files: list[str]) -> bool:
    """这个包该装的文件是不是都在卡上（严格全中，避免共用一两个文件就误判）。"""
    return bool(files) and all(on_card(sd_root, rel) for rel in files)


def load_file_cache() -> dict:
    data = api._read_json(FILE_CACHE, {})
    return data if isinstance(data, dict) else {}


def save_file_cache(cache: dict) -> None:
    api._write_json(FILE_CACHE, cache)


def cache_get(cache: dict, name: str, md5: str | None) -> dict | None:
    """缓存里这个包的清单（md5 对得上才算数），没有就 None。"""
    entry = cache.get(name)
    if isinstance(entry, dict) and entry.get("md5", "") == (md5 or ""):
        return entry
    return None


def cache_put(cache: dict, name: str, md5: str | None, manifest_text: str, version: str,
              hashes: dict | None = None) -> dict:
    ue = [rel for flag, rel in parse_manifest(manifest_text) if flag in OVERWRITE]
    entry = {"md5": md5 or "", "files": ue, "manifest": manifest_text, "version": version or "",
             "hashes": {k: v for k, v in (hashes or {}).items()}}
    cache[name] = entry
    return entry


# ---- 认出卡上「版本未知」软件的真实版本（分优先级：权威版本 → 和最新包逐字节比对）----

# 少数固定载荷文件的软件，版本号就内嵌在载荷里（hekate 这种，不是标准 nro）。
# {商店名字: [(卡上文件路径, 版本号前缀的正则片段 bytes), ...]}，命中第一个就用。
PAYLOAD_VERSION = {
    "Hekate": [("bootloader/update.bin", rb"v(\d+\.\d+\.\d+)"),
               ("payload.bin", rb"v(\d+\.\d+\.\d+)")],
}


def _read_file(sd_root: str, rel: str, limit: int | None = None) -> bytes:
    try:
        with open(os.path.join(sd_root, *norm_rel(rel).split("/")), "rb") as f:
            return f.read() if limit is None else f.read(limit)
    except OSError:
        return b""


def card_md5(sd_root: str, rel: str) -> str:
    """卡上这个文件的 md5；文件不存在才返回空串（0 字节文件也算数，返回空内容的 md5）。"""
    import hashlib
    try:
        with open(os.path.join(sd_root, *norm_rel(rel).split("/")), "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except OSError:
        return ""


def nacp_version(sd_root: str, binary_rel: str) -> str:
    """从卡上的 .nro 主程序读内嵌版本号（NACP 的显示版本，自制软件的规范做法）。读不到返回空串。"""
    import struct
    if not binary_rel.lower().endswith(".nro"):
        return ""
    data = _read_file(sd_root, binary_rel)
    # NRO 头：0x10 处 magic "NRO0"，0x18 处是 NRO 大小；其后接 ASET（资源段），内含 NACP。
    if len(data) < 0x20 or data[0x10:0x14] != b"NRO0":
        return ""
    try:
        nro_size = struct.unpack_from("<I", data, 0x18)[0]
        if nro_size + 0x28 > len(data) or data[nro_size:nro_size + 4] != b"ASET":
            return ""
        nacp_off = struct.unpack_from("<Q", data, nro_size + 0x18)[0]
        base = nro_size + nacp_off
        # NACP 的显示版本在偏移 0x3060，长 0x10。
        if base + 0x3070 > len(data):
            return ""
        return data[base + 0x3060:base + 0x3070].split(b"\x00")[0].decode("utf-8", "replace").strip()
    except (struct.error, ValueError):
        return ""


def payload_version(sd_root: str, name: str) -> str:
    """hekate 这类：从固定载荷文件里抠出内嵌版本号。读不到返回空串。"""
    import re
    for rel, pat in PAYLOAD_VERSION.get(name, []):
        data = _read_file(sd_root, rel)
        if not data:
            continue
        m = re.search(pat, data)
        if m:
            return m.group(1).decode("latin1")
    return ""


def authoritative_version(sd_root: str, pkg: dict) -> str:
    """能从卡上文件里读出的「权威版本号」：nro 的 NACP，或 hekate 这类内嵌版本。拿不到返回空串。"""
    binary = (pkg.get("binary") or "").strip()
    if binary and binary.lower().endswith(".nro") and on_card(sd_root, binary):
        ver = nacp_version(sd_root, binary)
        if ver:
            return ver
    return payload_version(sd_root, pkg["name"])


def identical_to_latest(sd_root: str, entry: dict | None) -> bool:
    """卡上文件是不是和商店最新包逐字节全同（靠缓存里每个 U/E 文件的 md5）。
    没缓存哈希就返回 False（宁可说不知道，也不乱判）。"""
    hashes = (entry or {}).get("hashes") or {}
    if not hashes:
        return False
    return all(card_md5(sd_root, rel) == want for rel, want in hashes.items())


def installed_version(sd_root: str, pkg: dict, entry: dict | None) -> dict:
    """已认定装在卡上、但没有 .get 记录的软件，判它的版本。
    返回 {"version":.., "status": latest|known|unknown}：
      latest  和商店最新版一致（权威版本相同，或逐字节全同）；
      known   读出了权威版本，但和商店版本不一样（装的是别的版本，可更新）；
      unknown 读不出版本、也和最新包不一样，只能留「版本未知」。
    次序：先找权威版本（nro/内嵌），再逐字节比对最新包。权威版本优先，
    这样 hekate 那种「版本相同但掺了定制文件」不会被逐字节比对误判成旧版。"""
    store_ver = str(pkg.get("version") or "")
    auth = authoritative_version(sd_root, pkg)
    if auth:
        same = bool(store_ver) and auth == store_ver
        return {"version": auth, "status": "latest" if same else "known"}
    if identical_to_latest(sd_root, entry):
        return {"version": store_ver, "status": "latest"}
    return {"version": "", "status": "unknown"}
