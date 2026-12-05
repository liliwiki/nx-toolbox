""".nxtheme 主题文件：读出名字、用在哪个界面、背景图和布局；新建主题；给已有的主题换背景、换布局。

主题只写到存储卡的 themes 文件夹里，装到系统上要在主机上用 NXThemes Installer。
安装器的背景图规则：有 image.dds 就用它，没有才用 image.jpg（1280×720）。所以换背景时要把旧的 image.dds 一起去掉。
布局是主题里的 layout.json（改这个界面）和 common.json（改 common.szs，有的布局才有）。主题可以只有布局没有背景。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from core import archive, images
from core.archive import ArchiveError, Files
from core.images import ImageError

MANIFEST = "info.json"
BACKGROUND = "image.jpg"
LEGACY_BACKGROUND = "image.dds"
LAYOUT = "layout.json"
COMMON = "common.json"
KEEP = object()                                 # edit() 里表示布局不动
PREVIEWS = ("preview.jpg", "preview.png")       # 主题网站自己的截图，换了背景就过时了
VERSION = 17                                    # 安装器从 17 开始认 ZIP 格式
WIDTH, HEIGHT = 1280, 720

# 主题能用在哪些界面。info.json 里的 Target 用左边的短名字（安装器一直认的写法），
# 主题网站做的主题有时写成长名字，读的时候也认
TARGETS = {"home": "主菜单", "lock": "锁屏", "apps": "全部应用", "set": "设置",
           "news": "新闻", "user": "用户页面", "psl": "玩家选择"}
_LONG_NAMES = {"residentmenu": "home", "homemenu": "home", "entrance": "lock", "lockscreen": "lock",
               "flaunch": "apps", "allapps": "apps", "settings": "set", "notification": "news",
               "mypage": "user", "userpage": "user", "playerselect": "psl"}


class ThemeError(ValueError):
    """主题文件有问题，内容是给用户看的话。"""


def target_key(value: str) -> str | None:
    value = (value or "").strip()
    lower = value.lower().removesuffix(".szs")
    if lower in TARGETS:
        return lower
    return _LONG_NAMES.get(lower)


def target_label(value: str) -> str:
    key = target_key(value)
    return TARGETS[key] if key else (value or "未知界面")


@dataclass
class Theme:
    container: str                  # zip / yaz0（SZS）/ sarc（没压缩的 SARC）
    files: Files
    info: dict = field(default_factory=dict)

    def find(self, name: str) -> bytes | None:
        name = name.lower()
        return next((blob for n, blob in self.files if n.lower() == name), None)

    @property
    def name(self) -> str:
        return str(self.info.get("ThemeName") or "")

    @property
    def target(self) -> str:
        return str(self.info.get("Target") or "")

    @property
    def has_layout(self) -> bool:
        return self.find(LAYOUT) is not None or self.find(COMMON) is not None

    @property
    def layout_name(self) -> str:
        """布局叫什么：info.json 的 LayoutInfo，没写就看 layout.json 的 PatchName。"""
        if not self.has_layout:
            return ""
        name = str(self.info.get("LayoutInfo") or "").strip()
        if not name:
            try:
                name = str(json.loads((self.find(LAYOUT) or b"{}").decode("utf-8-sig")).get("PatchName") or "")
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                name = ""
        return name or "自定义布局"

    def background(self) -> tuple[str, bytes] | None:
        """和安装器一样：image.dds 优先。"""
        dds = self.find(LEGACY_BACKGROUND)
        if dds is not None:
            return "dds", dds
        jpg = self.find(BACKGROUND)
        return ("jpg", jpg) if jpg is not None else None


def load(data: bytes) -> Theme:
    try:
        if archive.is_zip(data):
            container, files = "zip", archive.zip_read(data)
        elif archive.is_yaz0(data):
            container, files = "yaz0", archive.sarc_read(archive.yaz0_decode(data))
        else:
            container, files = "sarc", archive.sarc_read(data)
    except ArchiveError as exc:
        raise ThemeError(f"读不了这个主题：{exc}") from None
    theme = Theme(container, files)
    raw = theme.find(MANIFEST)
    if raw is None:
        raise ThemeError("这个主题里没有 info.json，不是有效的主题")
    try:
        info = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ThemeError("这个主题的 info.json 已损坏") from None
    if not isinstance(info, dict):
        raise ThemeError("这个主题的 info.json 已损坏")
    theme.info = info
    return theme


def background_preview(theme: Theme) -> dict | None:
    """给页面看的背景缩略图。JPEG 直接交给页面，DDS 先在这里解出来。"""
    found = theme.background()
    if found is None:
        return None
    kind, blob = found
    if kind == "jpg":
        return {"src": images.data_uri("image/jpeg", blob)}
    try:
        rgba, w, h = images.decode_dds(blob)
    except ImageError:
        return None
    return images.thumbnail(images.opaque(rgba), w, h)


def check_background(jpeg: bytes) -> None:
    try:
        size = images.jpeg_size(jpeg)
    except ImageError as exc:
        raise ThemeError(str(exc)) from None
    if size != (WIDTH, HEIGHT):
        raise ThemeError(f"主题背景要 {WIDTH}×{HEIGHT}，这张是 {size[0]}×{size[1]}")


def _pack(container: str, files: Files) -> bytes:
    if container == "zip":
        return archive.zip_write(files)
    sarc = archive.sarc_write(files)
    return archive.yaz0_encode(sarc) if container == "yaz0" else sarc


def _layout_files(layout) -> list:
    """layout 是 layouts.Built（有 layout、common 两份 JSON）。"""
    files = []
    if layout.layout is not None:
        files.append((LAYOUT, layout.layout))
    if layout.common is not None:
        files.append((COMMON, layout.common))
    return files


def build(name: str, author: str, target: str, jpeg: bytes | None, layout=None) -> bytes:
    """新建主题（ZIP 格式）：背景、布局至少要有一样。layout 是 layouts.Built 或 None。"""
    key = target_key(target)
    if key is None:
        raise ThemeError("没有这个界面")
    if jpeg is None and layout is None:
        raise ThemeError("主题至少要有背景或布局")
    files = []
    if jpeg is not None:
        check_background(jpeg)
        files.append((BACKGROUND, jpeg))
    if layout is not None:
        files += _layout_files(layout)
    manifest = {"Version": VERSION, "ThemeName": name.strip() or "我的主题", "Author": author.strip(),
                "Target": key, "LayoutInfo": layout.info if layout is not None else ""}
    files.append((MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")))
    return _pack("zip", files)


def edit(data: bytes, jpeg: bytes | None = None, layout=KEEP) -> bytes:
    """改已有的主题，其他内容（图标、名字）不动，原来是什么格式还存成什么格式。
    jpeg 是新背景（None 不换）；layout 是 KEEP（不动）、None（去掉布局）或 layouts.Built（换成这个）。"""
    theme = load(data)
    files = list(theme.files)
    if jpeg is not None:
        check_background(jpeg)
        drop = {BACKGROUND, LEGACY_BACKGROUND, *PREVIEWS}
        files = [(n, blob) for n, blob in files if n.lower() not in drop]
        files.insert(0, (BACKGROUND, jpeg))
    if layout is not KEEP:
        drop = {LAYOUT, COMMON, *PREVIEWS}
        files = [(n, blob) for n, blob in files if n.lower() not in drop]
        if layout is not None:
            files += _layout_files(layout)
        info = {**theme.info, "LayoutInfo": layout.info if layout is not None else ""}
        files = [(n, json.dumps(info, ensure_ascii=False, indent=2).encode("utf-8") if n.lower() == MANIFEST else blob)
                 for n, blob in files]
    if not any(n.lower() in (BACKGROUND, LEGACY_BACKGROUND, LAYOUT, COMMON) for n, _ in files):
        raise ThemeError("去掉布局后这个主题就什么都没有了，不如直接删掉")
    return _pack(theme.container, files)


def replace_background(data: bytes, jpeg: bytes) -> bytes:
    """换掉背景，其他内容（布局、图标、名字）不动。"""
    return edit(data, jpeg)
