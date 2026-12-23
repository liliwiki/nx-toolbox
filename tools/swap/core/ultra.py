"""在电脑上照着究极手（Ultrahand）的菜单脚本做事。

整合包的 switch/.packages 是究极手的菜单：一个 ini 文件一页，[名字] 是一项，;key=value 是这一项的选项，
其余的行是命令（set-ini-val、unzip、exec……），命令里可以有 {ini_file(节,键)} 这类变量。主机上点一下就照着执行。
这里不在主机上，也不直接改卡，而是在一张「虚拟的卡」（Disk）上照做一遍：

- Disk 底下是卡本来的样子（Base）：卡上的文件；换包时再叠上要装的整合包、去掉要清理的，就是装好以后的样子。
- 命令只改 Disk 上面那一层，最后得出要写进卡的文件和要删掉的路径（result），快照、写卡都用它。
- try: 分开的几段：前一段失败（下载不到、条件不满足、force_failure）就丢掉这一段改的东西，接着试下一段。
- 只做能在电脑上做的命令；reboot、notify 这类只在主机上有意义的跳过，不认识的命令和变量报 Unsupported，
  菜单里有这种的项不列出来（见 core/extras.py）。

主机上才知道的变量：{ams_version} 用卡上（或整合包里）大气层的版本；{hos_version} 拿不到主机的系统版本，
用的是大气层支持到的版本（只拿来判断「18.5.0 以上才能用」这种），{local_ip} 当作联网了。
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import shlex
import tempfile
import zipfile
from dataclasses import dataclass, field

NULL = "null"          # 究极手里取不到的值就是字符串 null，脚本也靠这个判断
MAX_DEPTH = 24         # exec 套 exec 的层数上限，防止脚本写成死循环

# 只在主机上有意义的命令：照做时跳过
IGNORED = {"notify", "notify-now", "refresh", "refresh-return", "refresh-to", "refresh-package", "set-footer", "back",
           "back-to", "clear", "filter", "logging", "reboot", "shutdown", "open", "master_volume", "volume", "hold"}
# 主机上的操作（重启、关机、打开插件、调音量）：一项里只有这些，就不算设置，也不用告诉用户装不了
DEVICE_ONLY = {"reboot", "shutdown", "open", "master_volume", "volume", "notify", "notify-now"}
COMMANDS = {"set-ini-val", "set-ini-value", "remove-ini-section", "remove-ini-key", "cp", "copy", "mv", "move", "del",
            "delete", "touch", "unzip", "download", "download-no-retry", "exec", "ini_file", "json_file", "path_exists",
            "!path_exists", "matching_ini_val", "!matching_ini_val", "force_failure"} | IGNORED
SOURCES = {"json_source", "json_file_source", "ini_file_source", "list_file_source", "file_source"}
FUNCTIONS = {"ini_file", "json_file", "if_null", "if_==", "if_!=", "if_version_<", "if_version_>", "if_version_<=", "if_version_>=",
             "if_version_==", "math", "split", "slice", "ams_version", "hos_version", "local_ip"}
PLACEHOLDER = re.compile(r"\{([a-z_]+(?:[<>]=?|==|!=)?)(?:\(([^{}]*)\))?\}", re.I)
TYPED = re.compile(r"^(u8|u16|u32|u64)!0x([0-9a-f]+)$", re.I)


class Failure(Exception):
    """这一段没做成：try 的话接着试下一段，否则整项失败。消息是给用户看的（多半是脚本里 notify 的话）。"""


class Unsupported(Exception):
    """脚本里有电脑上做不了的命令或变量。"""


# ---------- 菜单 ini ----------

@dataclass
class Section:
    name: str
    options: dict = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)


def parse_menu(text: str) -> list[Section]:
    """[名字] 开一节；;key=value 是这一节的选项；其余非空行是命令（或者表格的行）。"""
    sections: list[Section] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and "=" not in line:
            sections.append(Section(line[1:-1]))
        elif not sections:
            continue
        elif line.startswith(";"):
            key, _, value = line[1:].partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"" and value[0] not in value[1:-1]:
                value = value[1:-1]        # ;title='大气层设置' 这种整个加了引号的
            sections[-1].options[key.strip()] = value
        else:
            sections[-1].lines.append(line)
    return sections


def split_command(line: str) -> list[str]:
    """按空格分开，单引号、双引号里的算一个（路径里常有空格和中文）。"""
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    lex.escape = ""
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        return line.split()


def is_marker(line: str, word: str) -> bool:
    return line.replace(" ", "").lower() == word + ":"


def split_try(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    """第一个 try: 之前的命令（一定会做），和 try: 分开的几段。没有 try: 时段是空的。"""
    head: list[str] = []
    blocks: list[list[str]] | None = None
    for line in lines:
        if is_marker(line, "try"):
            blocks = (blocks or []) + [[]]
        elif blocks is None:
            head.append(line)
        else:
            blocks[-1].append(line)
    return head, [b for b in (blocks or []) if b]


def toggle_parts(lines: list[str]) -> tuple[list[str], list[str], list[str]]:
    """开关：共同的前半段、on: 那段、off: 那段。前半段里有 try: 的话，on/off 各自就是 try 的一段。"""
    head, on, off, part = [], [], [], None
    for line in lines:
        if is_marker(line, "on"):
            part = on
        elif is_marker(line, "off"):
            part = off
        else:
            (head if part is None else part).append(line)
    if any(is_marker(l, "try") for l in head):
        head = [l for l in head if not is_marker(l, "try")]
        on, off = (["try:"] + on if on else on), (["try:"] + off if off else off)
    return head, on, off


def command_names(lines: list[str]) -> list[str]:
    return [split_command(l)[0].lower() for l in lines if l and not any(is_marker(l, w) for w in ("try", "on", "off"))]


def placeholders(lines: list[str]) -> set[str]:
    names = set()
    for line in lines:
        names |= {m.group(1).lower() for m in PLACEHOLDER.finditer(line)}
    return names


# ---------- 普通 ini（hekate_ipl.ini、system_settings.ini……）----------

def ini_sections(text: str) -> list[tuple[str, dict]]:
    """按顺序列出每一节和它的键值。同名的键取第一个。"""
    result: list[tuple[str, dict]] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            result.append((line[1:-1], {}))
        elif result and "=" in line and not line.startswith((";", "#")):
            key, _, value = line.partition("=")
            result[-1][1].setdefault(key.strip(), value.strip())
    return result


def ini_get(text: str | None, section: str, key: str) -> str | None:
    for name, values in ini_sections(text or ""):
        if name == section and key in values:
            return values[key]
    return None


class IniText:
    """改 ini 的时候保留原来的样子：换行符、BOM、别的行都不动，只改要改的那一行。"""

    def __init__(self, data: bytes | None) -> None:
        raw = data or b""
        self.bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig", "replace")
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.lines = text.replace("\r\n", "\n").split("\n")
        self.tail = not text or text.endswith("\n")     # 原来最后有没有换行
        if self.lines and self.lines[-1] == "":
            self.lines.pop()

    def encode(self) -> bytes:
        body = self.newline.join(self.lines) + (self.newline if self.lines and self.tail else "")
        return (b"\xef\xbb\xbf" if self.bom else b"") + body.encode("utf-8")

    def _span(self, section: str) -> tuple[int, int] | None:
        """这一节从标题那行到下一节之前（不含后面的空行）。"""
        start = None
        for i, raw in enumerate(self.lines):
            line = raw.strip()
            if line.startswith("[") and line.endswith("]"):
                if start is not None:
                    end = i
                    while end > start + 1 and not self.lines[end - 1].strip():
                        end -= 1
                    return start, end
                if line[1:-1] == section:
                    start = i
        if start is None:
            return None
        end = len(self.lines)
        while end > start + 1 and not self.lines[end - 1].strip():
            end -= 1
        return start, end

    def _key_line(self, span: tuple[int, int], key: str) -> int | None:
        for i in range(span[0] + 1, span[1]):
            line = self.lines[i].strip()
            if "=" in line and not line.startswith((";", "#")) and line.partition("=")[0].strip() == key:
                return i
        return None

    def set(self, section: str, key: str, value: str) -> None:
        span = self._span(section)
        if span is None:
            while self.lines and not self.lines[-1].strip():
                self.lines.pop()
            if self.lines:
                self.lines.append("")
            self.lines += [f"[{section}]", f"{key}={value}"]
            return
        index = self._key_line(span, key)
        if index is None:
            self.lines.insert(span[1], f"{key}={value}")
        else:
            self.lines[index] = f"{key}={value}"

    def remove_section(self, section: str) -> None:
        span = self._span(section)
        if span is None:
            return
        start, end = span
        while end < len(self.lines) and not self.lines[end].strip():
            end += 1                       # 连同后面的空行一起去掉
        del self.lines[start:end]
        while self.lines and not self.lines[-1].strip():
            self.lines.pop()

    def remove_key(self, section: str, key: str) -> None:
        span = self._span(section)
        index = self._key_line(span, key) if span else None
        if index is not None:
            del self.lines[index]


def same_value(a: str | None, b: str | None) -> bool:
    """ini 里的值是不是一样：u32!0x1 和 u32!0x00000001 算一样。"""
    if a is None or b is None:
        return a is b
    a, b = a.strip().strip("'\""), b.strip().strip("'\"")
    ta, tb = TYPED.match(a), TYPED.match(b)
    if ta and tb:
        return ta.group(1).lower() == tb.group(1).lower() and int(ta.group(2), 16) == int(tb.group(2), 16)
    return a == b


# ---------- 卡 ----------

def _key(rel: str) -> str:
    return rel.strip("/").lower()


def _parent_dirs(rel: str):
    parts = rel.strip("/").split("/")
    for i in range(1, len(parts)):
        yield "/".join(parts[:i])


class Base:
    """卡本来的样子（只读）。gone：换包时要清掉的路径，当作已经没了；package：(文件来源, 要装的文件)，
    文件来源是 core/run.py 的 _ZipFiles / _FolderFiles（有 open(rel)），这些路径以整合包里的为准。"""

    def __init__(self, root: str | None, gone=(), package=None) -> None:
        self.root = root
        self.gone = [_key(g) for g in gone if _key(g)]
        self.pkg: dict[str, str] = {}
        self.pkg_dirs: set[str] = {""}
        self.files = None
        if package:
            self.files, installs = package
            for rel in installs:
                self.pkg[_key(rel)] = rel
                self.pkg_dirs.update(_key(d) for d in _parent_dirs(rel))

    def _hidden(self, key: str) -> bool:
        return any(key == g or key.startswith(g + "/") for g in self.gone)

    def _real(self, rel: str) -> str | None:
        if not self.root or self._hidden(_key(rel)):
            return None
        return os.path.join(self.root, *[p for p in rel.split("/") if p])

    def is_file(self, rel: str) -> bool:
        real = self._real(rel)
        return _key(rel) in self.pkg or bool(real and os.path.isfile(real))

    def is_dir(self, rel: str) -> bool:
        real = self._real(rel)
        return _key(rel) in self.pkg_dirs or bool(real and os.path.isdir(real))

    def read(self, rel: str) -> bytes | None:
        key = _key(rel)
        if key in self.pkg:
            with self.files.open(self.pkg[key]) as f:
                return f.read()
        real = self._real(rel)
        if real and os.path.isfile(real):
            with open(real, "rb") as f:
                return f.read()
        return None

    def children(self, rel: str) -> dict[str, str]:
        """文件夹里直接的子项：小写名字 → 名字。"""
        names: dict[str, str] = {}
        real = self._real(rel) if rel else (self.root if self.root else None)
        if real and os.path.isdir(real):
            try:
                for name in os.listdir(real):
                    if not self._hidden(_key(f"{rel}/{name}")):
                        names[name.lower()] = name
            except OSError:
                pass
        prefix = _key(rel) + "/" if _key(rel) else ""
        for key, path in list(self.pkg.items()):
            if key.startswith(prefix):
                name = path.strip("/")[len(prefix):].split("/")[0]
                names.setdefault(name.lower(), name)
        return names

    def files_under(self, rel: str) -> dict[str, str]:
        """文件夹下面所有的文件：小写路径 → 路径。"""
        found: dict[str, str] = {}
        real = self._real(rel)
        if real and os.path.isdir(real):
            for folder, _, names in os.walk(real):
                for name in names:
                    path = os.path.relpath(os.path.join(folder, name), self.root).replace(os.sep, "/")
                    if not self._hidden(_key(path)):
                        found[_key(path)] = path
        prefix = _key(rel) + "/"
        for key, path in self.pkg.items():
            if key.startswith(prefix):
                found[key] = path
        return found


@dataclass
class Write:
    rel: str                       # 写到卡上的哪里
    path: str                      # 电脑上的文件（下载的、临时写的，或者 zip）；空字符串表示建一个空文件
    member: str | None = None      # zip 里的哪个文件；None 表示 path 本身
    size: int = 0


@dataclass
class Result:
    writes: list[Write]
    removes: list[str]             # 卡上要删掉的（文件或文件夹），先删再写
    urls: list[str] = field(default_factory=list)   # 用到的下载（坏了要从缓存里删掉）


class Disk:
    """虚拟的卡：Base 上面叠一层改动。内容有几种：bytes（改过的 ini）、local（电脑上的文件）、
    zip（电脑上 zip 里的一个文件）、base（从卡上另一个位置复制来的）。None 表示删掉了。"""

    def __init__(self, base: Base, work_dir: str, fetch=None) -> None:
        self.base, self.work, self.fetch = base, work_dir, fetch
        self.files: dict[str, tuple | None] = {}
        self.names: dict[str, str] = {}
        self.gone: dict[str, str] = {}     # 删掉的文件夹：小写路径 → 路径
        self.urls: list[str] = []
        self.bad: list[str] = []           # 解压不了的下载（坏了，要从缓存里删掉），一段失败也不退回
        self.changes = 0

    # 一段失败时退回去
    def state(self):
        return dict(self.files), dict(self.names), dict(self.gone), list(self.urls), self.changes

    def restore(self, state) -> None:
        self.files, self.names, self.gone, self.urls, self.changes = (
            dict(state[0]), dict(state[1]), dict(state[2]), list(state[3]), state[4])

    def _gone(self, key: str) -> bool:
        return any(key == g or key.startswith(g + "/") for g in self.gone)

    def lookup(self, rel: str) -> tuple | None:
        key = _key(rel)
        if key in self.files:
            return self.files[key]
        if self._gone(key) or not self.base.is_file(rel):
            return None
        return ("base", rel)

    def is_file(self, rel: str) -> bool:
        return self.lookup(rel) is not None

    def is_dir(self, rel: str) -> bool:
        key = _key(rel)
        if not key:
            return True
        prefix = key + "/"
        if any(k.startswith(prefix) and v is not None for k, v in self.files.items()):
            return True
        return not self._gone(key) and self.base.is_dir(rel)

    def exists(self, rel: str) -> bool:
        return self.is_file(rel) or self.is_dir(rel)

    def read(self, rel: str) -> bytes | None:
        content = self.lookup(rel)
        if content is None:
            return None
        kind, value = content[0], content[1]
        if kind == "bytes":
            return value
        if kind == "local":
            with open(value, "rb") as f:
                return f.read()
        if kind == "zip":
            with zipfile.ZipFile(value[0]) as archive:
                return archive.read(value[1])
        return self.base.read(value)

    def read_text(self, rel: str) -> str | None:
        data = self.read(rel)
        return None if data is None else data.decode("utf-8-sig", "replace")

    def put(self, rel: str, content: tuple) -> None:
        key = _key(rel)
        self.files[key], self.names[key] = content, rel.strip("/")
        self.changes += 1

    def write_bytes(self, rel: str, data: bytes) -> None:
        if self.read(rel) != data:         # 内容没变就不算改动，也不用写卡
            self.put(rel, ("bytes", data))

    def files_under(self, rel: str) -> dict[str, str]:
        key = _key(rel)
        prefix = key + "/" if key else ""
        found = {} if self._gone(key) else {k: p for k, p in self.base.files_under(rel).items() if not self._gone(k)}
        for k, content in self.files.items():
            if k.startswith(prefix):
                if content is None:
                    found.pop(k, None)
                else:
                    found[k] = self.names[k]
        return found

    def children(self, rel: str) -> list[str]:
        key = _key(rel)
        names = {} if self._gone(key) else {k: n for k, n in self.base.children(rel).items()
                                            if not self._gone(_key(f"{rel}/{n}"))}
        prefix = key + "/" if key else ""
        for k, content in self.files.items():
            if k.startswith(prefix) and content is not None:
                name = self.names[k][len(prefix):].split("/")[0]
                names.setdefault(name.lower(), name)
        return [n for k, n in names.items() if self.exists(f"{rel}/{n}" if rel else n)]

    def delete(self, rel: str) -> None:
        key = _key(rel)
        if not key:
            raise Unsupported("不会删除整张卡")
        if self.is_dir(rel):
            for k in [k for k in self.files if k.startswith(key + "/")]:
                del self.files[k]
            self.gone[key] = rel.strip("/")
            self.files.pop(key, None)
            self.changes += 1
        elif self.is_file(rel):
            self.files[key], self.names[key] = None, rel.strip("/")
            self.changes += 1

    def glob(self, pattern: str) -> list[str]:
        """只支持一层里的 *（del /atmosphere/contents/*/cheats/toggles.txt 这种）。"""
        paths = [""]
        for part in [p for p in pattern.strip("/").split("/") if p]:
            nxt = []
            for path in paths:
                if any(c in part for c in "*?["):
                    nxt += [f"{path}/{n}" if path else n for n in self.children(path) if fnmatch.fnmatch(n.lower(), part.lower())]
                else:
                    nxt.append(f"{path}/{part}" if path else part)
            paths = nxt
        return [p for p in paths if self.exists(p)]

    def local_copy(self, rel: str) -> str:
        """这个文件在电脑上的路径（zip 要用）。不是电脑上现成的文件就先写一份到临时文件夹。"""
        content = self.lookup(rel)
        if content and content[0] == "local":
            return content[1]
        data = self.read(rel)
        if data is None:
            raise Failure(f"找不到 {rel}")
        return self._temp(data, os.path.basename(rel))

    def _temp(self, data: bytes, name: str = "") -> str:
        os.makedirs(self.work, exist_ok=True)
        fd, path = tempfile.mkstemp(dir=self.work, suffix="-" + re.sub(r"[^\w.]+", "_", name)[-40:])
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return path

    def result(self) -> Result:
        """要从卡上删掉的（卡上本来就有的）和要写进去的，按路径排好。"""
        removes = sorted(rel for rel in self.gone.values() if self.base.is_dir(rel) or self.base.is_file(rel))
        writes = []
        for key, content in sorted(self.files.items()):
            rel = self.names[key]
            if content is None:
                if self.base.is_file(rel) and not self._gone(key):
                    removes.append(rel)
                continue
            kind, value = content[0], content[1]
            if kind == "bytes":
                writes.append(Write(rel, self._temp(value, rel) if value else "", None, len(value)))
            elif kind == "local":
                writes.append(Write(rel, value, None, os.path.getsize(value)))
            elif kind == "zip":
                writes.append(Write(rel, value[0], value[1], value[2]))
            else:
                data = self.base.read(value) or b""
                writes.append(Write(rel, self._temp(data, rel), None, len(data)))
        return Result(writes, removes, list(self.urls))


# ---------- 执行 ----------

def _version(text: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", text.strip()) if p != "")


def _math(expr: str) -> str:
    expr = expr.replace(NULL, "0")
    if not re.fullmatch(r"[0-9+\-*/(). ]+", expr):
        return NULL
    try:
        value = eval(expr, {"__builtins__": {}}, {})       # 只有数字和加减乘除，上面已经确认过
    except Exception:
        return NULL
    return str(int(value)) if float(value).is_integer() else str(value)


class Runner:
    """照着做一项。env：ams_version、hos_version；texts：exec 用到的菜单文件（卡上没有的，比如在线菜单），
    小写的卡上路径 → 内容；pick：选项类的那一项选的是哪个（json 的一项，或者 {"*": 名字}）。"""

    def __init__(self, disk: Disk, env: dict | None = None, texts: dict | None = None) -> None:
        self.disk, self.env, self.texts = disk, env or {}, texts or {}
        self.ini: str | None = None
        self.message = ""
        self.pick: dict | None = None
        self.number: int | None = None     # 滑块（trackbar）拖到的值：{value}
        self.json: str | None = None       # json_file 命令指定的文件：{json_file(...)} 从这里取
        self.depth = 0

    # 路径：/开头是卡上的绝对路径，其余（./xx、xx）相对这个菜单文件所在的文件夹
    @staticmethod
    def path(value: str, here: str) -> str:
        value = value.strip()
        if value.lower().startswith("sdmc:"):
            value = value[5:]
        folder = value.endswith("/")
        joined = value if value.startswith("/") else posixpath.join("/" + here.strip("/"), value)
        norm = posixpath.normpath(joined)
        if not norm.startswith("/") or norm.startswith("/.."):
            raise Unsupported(f"路径不在卡上：{value}")
        rel = norm.strip("/")
        return rel + "/" if folder and rel else rel

    def expand(self, text: str) -> str:
        for _ in range(64):
            changed = PLACEHOLDER.sub(lambda m: self._call(m.group(1).lower(), m.group(2)), text)
            if changed == text:
                return text
            text = changed
        raise Unsupported("变量套得太深")

    def _call(self, name: str, args: str | None) -> str:
        parts = [a.strip() for a in args.split(",")] if args is not None else []
        if name in SOURCES:
            if self.pick is None:
                raise Unsupported(name)
            key = parts[1] if len(parts) > 1 else "*"
            value = self.pick.get(key)
            return NULL if value is None else str(value)
        if name == "json_file":
            return self._json_value(parts)
        if name == "value" and args is None:
            if self.number is None:
                raise Unsupported("{value}")
            return str(self.number)
        if name in ("ams_version", "hos_version"):
            return self.env.get(name) or NULL
        if name == "local_ip":
            return "127.0.0.1"
        if name == "ini_file":
            text = self.disk.read_text(self.ini) if self.ini else None
            if len(parts) == 1 and parts[0].isdigit():
                names = [n for n, _ in ini_sections(text or "")]
                index = int(parts[0])
                return names[index] if index < len(names) else NULL
            if len(parts) == 2:
                value = ini_get(text, parts[0], parts[1])
                return NULL if value is None else value
            return NULL
        if name == "if_null":
            return parts[1] if len(parts) > 1 and parts[0] in ("", NULL) else (parts[0] if parts else NULL)
        if name in ("if_==", "if_!=") and len(parts) >= 4:
            return parts[2] if (parts[0] == parts[1]) == (name == "if_==") else parts[3]
        if name.startswith("if_version_") and len(parts) >= 4:
            a, b, op = _version(parts[0]), _version(parts[1]), name[len("if_version_"):]
            hit = {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "==": a == b}.get(op)
            if hit is None:
                raise Unsupported(name)
            return parts[2] if hit else parts[3]
        if name == "math" and parts:
            return _math(parts[0])
        if name == "split" and len(parts) >= 3:
            pieces = parts[0].split(parts[1]) if parts[1] else [parts[0]]
            index = int(parts[2]) if parts[2].lstrip("-").isdigit() else 0
            return pieces[index] if -len(pieces) <= index < len(pieces) else NULL
        if name == "slice" and len(parts) >= 3:
            try:
                return parts[0][int(parts[1]):int(parts[2])]
            except ValueError:
                return NULL
        raise Unsupported(f"{{{name}}}")

    # ---- 一段一段地做 ----

    def run(self, lines: list[str], here: str) -> None:
        head, blocks = split_try(lines)
        for line in head:
            self.command(line, here)
        if not blocks:
            return
        errors: list[str] = []
        for block in blocks:
            saved, ini = self.disk.state(), self.ini
            try:
                for line in block:
                    self.command(line, here)
                return
            except Failure as exc:
                self.disk.restore(saved)
                self.ini = ini
                errors.append(str(exc))
        error = next((e for e in errors if e), "")
        if self.message and self.message not in error:
            error = f"{error}。{self.message}" if error else self.message   # 脚本自己的提示（比如「开不了就是还没有这个版本」）
        raise Failure(error)

    def condition(self, tokens: list[str], here: str) -> bool:
        name = tokens[0].lower().lstrip("!")
        if name == "path_exists" and len(tokens) >= 2:      # a|b：有一个在就算（只有工具箱自己改过的菜单这样写）
            return any(self.disk.exists(self.path(p, here).rstrip("/")) for p in tokens[1].split("|"))
        if name == "matching_ini_val" and len(tokens) >= 5:
            value = ini_get(self.disk.read_text(self.path(tokens[1], here)), tokens[2], tokens[3])
            return same_value(value, tokens[4])
        raise Unsupported(tokens[0])

    def _json_value(self, parts: list[str]) -> str:
        """{json_file(packages,title=名字,name)}：json_file 那个文件里 packages 列表中 title 是这个名字的那一项的 name。"""
        if not self.json or not parts:
            return NULL
        text = self.disk.read_text(self.json)
        if text is None:
            text = self.texts.get(_key(self.json))
        try:
            data = json.loads(text or "")
        except ValueError:
            return NULL
        node = data.get(parts[0]) if isinstance(data, dict) else None
        if len(parts) == 1:
            return NULL if node is None else str(node)
        filters = [p.split("=", 1) for p in parts[1:-1] if "=" in p]
        for entry in node if isinstance(node, list) else []:
            if isinstance(entry, dict) and all(str(entry.get(k.strip())) == v.strip().strip("'\"") for k, v in filters):
                value = entry.get(parts[-1])
                return NULL if value is None else str(value)
        return NULL

    def command(self, line: str, here: str) -> None:
        tokens = [self.expand(t) for t in split_command(line)]
        if not tokens or tokens[0] in ("", NULL):
            return                         # 命令本身是变量、取出来是空的（比如充电速度里的 {json_source(*,command)}）
        name = tokens[0].lower()
        args = tokens[1:]
        if name in IGNORED:
            if name in ("notify", "notify-now") and args:
                self.message = args[0]
            return
        if name in ("path_exists", "!path_exists", "matching_ini_val", "!matching_ini_val"):
            if self.condition(tokens, here) == name.startswith("!"):
                raise Failure("")          # 条件不满足：这一段不做（try 的话接着试下一段）
            return
        if name == "force_failure":
            raise Failure(self.message)
        if name == "ini_file":
            self.ini = self.path(args[0], here) if args else None
            return
        if name == "json_file":
            self.json = self.path(args[0], here) if args else None
            return
        if name in ("set-ini-val", "set-ini-value", "remove-ini-section", "remove-ini-key"):
            self._ini_edit(name, args, here)
        elif name in ("cp", "copy", "mv", "move"):
            if len(args) < 2:
                raise Unsupported(line)
            self._copy(self.path(args[0], here), self.path(args[1], here), move=name in ("mv", "move"))
        elif name in ("del", "delete"):
            target = self.path(args[0], here) if args else ""
            for rel in (self.disk.glob(target) if any(c in target for c in "*?[") else [target.rstrip("/")]):
                if rel:
                    self.disk.delete(rel)
        elif name == "touch":
            target = self.path(args[0], here).rstrip("/")
            if not self.disk.exists(target):
                self.disk.write_bytes(target, b"")
        elif name == "unzip":
            self._unzip(self.path(args[0], here).rstrip("/"), self.path(args[1], here) if len(args) > 1 else "")
        elif name in ("download", "download-no-retry"):
            self._download(args, here)
        elif name == "exec":
            self._exec(args, here)
        else:
            raise Unsupported(tokens[0])

    def _ini_edit(self, name: str, args: list[str], here: str) -> None:
        need = {"remove-ini-section": 2, "remove-ini-key": 3}.get(name, 3)
        if len(args) < need:
            raise Unsupported(name)
        rel = self.path(args[0], here)
        if not args[1] or (args[1] == NULL and rel.lower().startswith("bootloader/")):
            return                         # 节名取不到时不往 hekate 的配置里写一节 [null]
        ini = IniText(self.disk.read(rel))
        if name == "remove-ini-section":
            if self.disk.read(rel) is None:
                return
            ini.remove_section(args[1])
        elif name == "remove-ini-key":
            if self.disk.read(rel) is None:
                return
            ini.remove_key(args[1], args[2])
        else:
            ini.set(args[1], args[2], " ".join(args[3:]) if len(args) > 3 else "")
        self.disk.write_bytes(rel, ini.encode())

    def _copy(self, src: str, dest: str, move: bool) -> None:
        if src.endswith("/") or (self.disk.is_dir(src) and not self.disk.is_file(src)):
            source = src.rstrip("/")
            if not self.disk.is_dir(source) or not source:
                return
            target = dest.rstrip("/") if src.endswith("/") else (dest + posixpath.basename(source) if dest.endswith("/") else dest)
            for key, rel in self.disk.files_under(source).items():
                rest = rel[len(source):].lstrip("/")
                self.disk.put(f"{target}/{rest}" if target else rest, self.disk.lookup(rel))
            if move:
                self.disk.delete(source)
            return
        content = self.disk.lookup(src)
        if content is None:
            return                         # 主机上也是什么都不做
        target = dest + posixpath.basename(src) if dest.endswith("/") or not dest else dest
        if _key(target) == _key(src):
            return
        self.disk.put(target, content)
        if move:
            self.disk.delete(src)

    def _unzip(self, src: str, dest: str) -> None:
        if not self.disk.is_file(src):
            raise Failure(self.message or f"找不到要解压的 {src}")
        local = self.disk.local_copy(src)
        dest = dest.rstrip("/")
        try:
            with zipfile.ZipFile(local) as archive:
                for info in archive.infolist():
                    name = info.filename.replace("\\", "/")
                    parts = [p for p in name.split("/") if p not in ("", ".")]
                    if info.is_dir() or not parts or ".." in parts:
                        continue
                    rel = "/".join(parts)
                    self.disk.put(f"{dest}/{rel}" if dest else rel, ("zip", (local, info.filename, info.file_size)))
        except zipfile.BadZipFile:
            content = self.disk.lookup(src)
            if content and content[0] == "local":
                self.disk.bad.append(local)
            raise Failure(f"{posixpath.basename(src)} 是坏的压缩包") from None

    def _download(self, args: list[str], here: str) -> None:
        if len(args) < 2 or not args[0].lower().startswith(("http://", "https://")):
            raise Unsupported("download")
        if self.disk.fetch is None:
            raise Unsupported("download")
        url, dest = args[0], self.path(args[1], here)
        local = self.disk.fetch(url)       # 下载不到时抛 Failure，接着试下一段
        if dest.endswith("/") or not dest:
            dest = dest + posixpath.basename(url.split("?", 1)[0])
        self.disk.urls.append(url)
        self.disk.put(dest, ("local", local))

    def _exec(self, args: list[str], here: str) -> None:
        if not args or args[0] in ("", NULL):
            return
        file = self.path(args[1], here) if len(args) > 1 else posixpath.join(here, "boot_package.ini")
        text = self.disk.read_text(file)
        if text is None:
            text = self.texts.get(_key(file))
        if text is None:
            return                         # 主机上 exec 不存在的文件、不存在的节，什么都不做
        section = next((s for s in parse_menu(text) if s.name == args[0]), None)
        if section is None:
            return
        if self.depth >= MAX_DEPTH:
            raise Unsupported("exec 套得太深")
        self.depth += 1
        try:
            self.run(section.lines, posixpath.dirname(file))
        finally:
            self.depth -= 1


def load_json(text: str | None) -> list[dict]:
    try:
        data = json.loads(text or "")
    except (ValueError, TypeError):
        return []
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
