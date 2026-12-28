"""收费工具的激活：核对授权、免费次数、购买。

授权是服务器签过名的一小段文字，工具箱里只有公钥，改动任何一个字签名就对不上。存在 %ProgramData%\\NXToolbox\\license，
这台电脑的每个账户都读得到（换卡、线刷提权后可能换成另一个账户在跑）。规矩在 server/rules.js：

- 买断（set）     美化、存档、游戏、版本工具，绑 2 台电脑，永久。激活后不用联网。授权里写着包含哪些工具。
- 以前的买断（full） 2026 年 12 月以前卖的，全部工具都不限次。
- 按次买的         换卡、线刷，1 次或 10 次。付款确认后次数记在服务器上，和临时码是一回事，这里都叫 temp。
- 免费次数（free） 记在服务器上，这里存的只拿来显示。每次开始都要联网占一次，做成了记下，没做成退回。
- 临时码（XS-）    给一个工具（换卡、存档或线刷）多用一次，也记在服务器上，和免费次数一样占、一样退。存档一次可以选多个游戏；
                   线刷一次只能刷一台主机，写到一半先占着（hold），写完用 spend()、恢复原样用 give_back() 了结。

工具只在「开始一次新的写入」时调 begin() 或 start_flash()。接着写、恢复原样绝不能调，做到一半不能被拦住。
服务器出问题时，已经买断的照常用；只有服务器签过名的「停用」才会收回授权。
"""

from __future__ import annotations

import base64
import binascii
import ctypes
import hashlib
import http.client
import json
import logging
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from nxsdk import api, net

SERVER = net.ORIGINS["cn"] + "/api/license/"
FOLDER = Path(os.environ.get("ProgramData") or api.LEGACY_DIR) / "NXToolbox" / "license"
# 平时用第一把。第二把的私钥不在服务器上，服务器长时间起不来时作者拿它手工签（server/emergency.js）
PUBLIC_KEYS = (
    "b0867b3541e1a61548bd295e734c2afa40b2b619aad1447654f2a7b7f6628d54c572bd6b749310e2fd2c91c0c61486a770ac86baf817ce0b206343a1faf5c254",
    "e0156decb7f746423b666323164319947fe5ee35b7bc0e62464bedfc5b7bd8a635e9f48dd0c700bfbf8101d0f97bb3c84c2462092744a7b1b9bd58c140cb071c",
)
DAY = 86400
CHECK_EVERY = 7 * DAY
TIMEOUT = 10
HOW = "回到工具箱首页，可以购买或输入激活码。"
RULES = 2                                                  # 告诉服务器这个版本认得新的买断码
FREE = {"beautify": 3, "saves": 1, "games": 1}             # 还没问过服务器时照这个显示，以服务器的为准。换卡和线刷没有免费次数
OVER = "免费次数已经用完。" + HOW
NEED = "要先激活才能开始。" + HOW
NEED_SWAP = "开始换卡按次收费，现在没有可用的次数。" + HOW
NEED_NET = "使用次数记在服务器上，每次开始前要联网核对。现在连不上，请检查网络后再试"
NEED_FLASH = "写入主机按台收费，现在没有可用的次数。" + HOW
TEMP = ("partition", "saves", "flash")                      # 有临时码、能按次用的工具
ORDER_FOR = 8 * DAY                                         # 没说付过款的订单，过了这么久就不再问
_log = logging.getLogger("nxtoolbox")


class LicenseError(Exception):
    """给用户看的原因。reason 和 data 是服务器给的，页面据此决定下一步（比如选一台电脑换掉）。"""

    def __init__(self, message: str, reason: str = "", data: dict | None = None) -> None:
        super().__init__(message)
        self.reason, self.data = reason, data or {}


class Offline(LicenseError):
    """连不上激活服务器，或者它出了毛病。"""


# ======== 认电脑、认主机 ========

# 主板没写编号时常见的几种假编号，很多电脑都一样，不能用
FAKE_BOARDS = {"03000200-0400-0500-0006-000700080009", "00020003-0004-0005-0006-000700080009", "12345678-1234-5678-90ab-cddeefaabbcc"}


def _hash(kind: str, value: str) -> str:
    return hashlib.sha256(f"nxtoolbox:{kind}:{value}".encode("utf-8")).hexdigest()[:32]


def _board_uuid(table: bytes) -> str:
    """从 SMBIOS 表里取这台电脑的 UUID（第 1 类结构），没有或者是假的返回空字符串。"""
    data, at = table[8:], 0
    while at + 4 <= len(data):
        kind, length = data[at], data[at + 1]
        if length < 4 or kind == 127:
            break
        if kind == 1 and length >= 0x18:
            raw = data[at + 8:at + 24]
            if len(raw) < 16 or len(set(raw)) <= 2:            # 全 0、全 F 之类
                return ""
            value = str(uuid.UUID(bytes_le=raw))
            return "" if value in FAKE_BOARDS else value
        end = data.find(b"\0\0", at + length)
        if end < 0:
            break
        at = end + 2
    return ""


def _smbios() -> bytes:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    provider = int.from_bytes(b"RSMB", "big")
    size = kernel32.GetSystemFirmwareTable(provider, 0, None, 0)
    buffer = ctypes.create_string_buffer(size)
    got = kernel32.GetSystemFirmwareTable(provider, 0, buffer, size)
    return buffer.raw[:got] if 0 < got <= size else b""


def _windows_id() -> str:
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        return str(winreg.QueryValueEx(key, "MachineGuid")[0]).lower()


_machine: dict | None = None


def machine() -> dict:
    """这台电脑的编号，只留加了料的哈希，服务器看不出原来的编号。重装系统后 board 不变。"""
    global _machine
    if _machine is None:
        found = {}
        for name, read in (("board", lambda: _board_uuid(_smbios())), ("win", _windows_id)):
            try:
                value = read()
            except (OSError, AttributeError, ImportError):
                value = ""
            found[name] = _hash(name, value) if value else ""
        _machine = found
    return dict(_machine)


def _same(a: dict, b: dict) -> bool:
    if a.get("board") and b.get("board"):
        return a["board"] == b["board"]
    return bool(a.get("win")) and a["win"] == b.get("win")


def console_ids(emmc: str = "", certificate: str = "") -> list[str]:
    """主机的编号：eMMC 的序列号和证书里的设备编号，有哪个给哪个。对上一个就算同一台。"""
    return [_hash(kind, value.strip().lower()) for kind, value in (("emmc", emmc), ("cert", certificate)) if value.strip()]


# ======== 签名 ========

class _KeyBlob(ctypes.Structure):
    _fields_ = [("magic", ctypes.c_uint32), ("size", ctypes.c_uint32), ("point", ctypes.c_ubyte * 64)]


def _verify(data: bytes, signature: bytes, key_hex: str) -> bool:
    """用 Windows 自带的 CNG 验 ECDSA P-256。"""
    bcrypt = ctypes.WinDLL("bcrypt")
    algorithm, key = ctypes.c_void_p(), ctypes.c_void_p()
    if bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(algorithm), ctypes.c_wchar_p("ECDSA_P256"), None, 0):
        raise OSError("这台电脑的系统组件验不了签名")
    try:
        blob = _KeyBlob(0x31534345, 32, (ctypes.c_ubyte * 64)(*bytes.fromhex(key_hex)))        # "ECS1"
        if bcrypt.BCryptImportKeyPair(algorithm, None, ctypes.c_wchar_p("ECCPUBLICBLOB"), ctypes.byref(key), ctypes.byref(blob), ctypes.sizeof(blob), 0):
            return False
        digest = hashlib.sha256(data).digest()
        return bcrypt.BCryptVerifySignature(key, None, digest, len(digest), signature, len(signature), 0) == 0
    finally:
        if key:
            bcrypt.BCryptDestroyKey(key)
        bcrypt.BCryptCloseAlgorithmProvider(algorithm, 0)


def read_ticket(text: str) -> dict | None:
    """签名对得上才返回内容。"""
    try:
        data, sig = str(text).strip().split(".")
        signature = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
        if len(signature) != 64 or not any(_verify(data.encode("ascii"), signature, key) for key in PUBLIC_KEYS):
            return None
        payload = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8"))
        return payload if isinstance(payload, dict) and payload.get("v") == 1 else None
    except (ValueError, binascii.Error):
        return None


# ======== 存在电脑上的授权 ========

def _folder() -> Path:
    if not FOLDER.is_dir():
        FOLDER.mkdir(parents=True, exist_ok=True)
        # 提权的工具建的文件，普通权限的工具箱也要能换掉
        subprocess.run(["icacls", str(FOLDER), "/grant", "*S-1-5-32-545:(OI)(CI)M"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return FOLDER


def _save(name: str, text: str) -> None:
    target = _folder() / name
    temp = target.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, target)


def _load(name: str) -> str:
    try:
        return (FOLDER / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _notes() -> dict:
    """不用签名的小事：上次问服务器的时间、上次看到的使用次数、没处理完的订单。"""
    try:
        notes = json.loads(_load("notes.json") or "{}")
        return notes if isinstance(notes, dict) else {}
    except json.JSONDecodeError:
        return {}


def _note(**changes) -> None:
    notes = {**_notes(), **changes}
    _save("notes.json", json.dumps({k: v for k, v in notes.items() if v is not None}, ensure_ascii=False))


def _ticket(kind: str) -> dict | None:
    """这台电脑上某一种授权的内容，不看有没有到期。"""
    payload = read_ticket(_load(f"{kind}.txt"))
    return payload if payload and payload.get("kind") == kind and _same(payload.get("machine") or {}, machine()) else None


def _owned(tool: str) -> bool:
    """这个工具买断过没有。"""
    return bool(_ticket("full")) or tool in _set()


def _set() -> list[str]:
    """新的买断包含哪些工具，没买是空的。"""
    return [str(tool) for tool in (_ticket("set") or {}).get("tools") or []]


def _keep(text: str) -> dict:
    """收下服务器给的授权。"""
    payload = read_ticket(text)
    if not payload or payload.get("kind") not in ("full", "set") or not _same(payload.get("machine") or {}, machine()):
        raise LicenseError("这份授权不是给这台电脑的，或者内容不完整")
    _save(f"{payload['kind']}.txt", text.strip())
    return payload


# ======== 和服务器说话 ========

def _post(name: str, body: dict | None = None) -> dict:
    """两条线路先后试。服务器明确拒绝就抛 LicenseError，连不上或者服务器出错抛 Offline。"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    problem: BaseException | None = None
    for _line, url in net.candidates(SERVER + name):
        request = urllib.request.Request(url, data=data, headers={"User-Agent": net.USER_AGENT, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT, context=net.tls()) as resp:
                answer = json.loads(resp.read().decode("utf-8"))
                if isinstance(answer, dict):
                    return answer
                problem = ValueError("服务器的回答看不懂")
        except urllib.error.HTTPError as exc:
            with exc:
                try:
                    answer = json.loads(exc.read().decode("utf-8"))
                except (ValueError, OSError, http.client.HTTPException):
                    answer = None
            if exc.code < 500 and isinstance(answer, dict) and answer.get("reason"):
                raise LicenseError(str(answer.get("error") or "服务器拒绝了"), answer["reason"], answer) from None
            problem = exc
        except (OSError, ValueError, http.client.HTTPException) as exc:
            problem = exc
    _log.warning("连不上激活服务器（%s）：%r", name, problem)
    raise Offline("连不上激活服务器，请检查网络后再试")


# ======== 免费次数 ========

# 每开始一次就在授权文件夹里放一个 use-<编号>.json，记着做到哪了：running 正在做，done 做成了，failed 没做成。
# 结果报给服务器之后删掉。报的时候没网也没关系，下次联网补上；没补上之前那一次一直占着。
_live: set[str] = set()                 # 这个进程里正在做的


def _alive(pid: int) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5                     # 没权限看，说明它还在
    code = ctypes.c_uint32()
    kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259                                    # STILL_ACTIVE


def _write_use(use_id: str, tool: str, state: str) -> None:
    _save(f"use-{use_id}.json", json.dumps({"id": use_id, "tool": tool, "state": state, "pid": os.getpid()}))


def _results() -> list[dict]:
    """等着报给服务器的结果。工具被强行关掉、停电的，按没做成算。"""
    found = []
    for path in sorted(FOLDER.glob("use-*.json"))[:100]:
        try:
            use = json.loads(path.read_text(encoding="utf-8"))
            if use["state"] == "running":
                recent = time.time() - path.stat().st_mtime < 2 * DAY           # 编号会被别的程序重用，太久的不信
                if use["id"] in _live or (recent and use["pid"] != os.getpid() and _alive(int(use["pid"]))):
                    continue
            found.append({"id": str(use["id"]), "tool": str(use["tool"]), "ok": use["state"] == "done"})
        except (OSError, ValueError, KeyError, TypeError):
            path.unlink(missing_ok=True)
    return found


def _ask(tool: str | None = None, use_id: str | None = None, **how) -> dict:
    """把结果报给服务器，再问还剩几次；带上 use_id 就是要开始这一次，how 是 temp（要用临时码）和 consoles。
    返回签过名的回答，里面的随机数必须是这次刚编的。"""
    results, nonce = _results(), uuid.uuid4().hex
    body = {"machine": machine(), "nonce": nonce, "results": results, **({"tool": tool, "id": use_id} if use_id else {}), **how}
    try:
        answer = _post("free", body)
    except LicenseError as exc:
        if exc.reason in ("used_up", "no_code", "spent", "stuck", "voided", "other_console"):
            _reported(results)
            _show(read_ticket(exc.data.get("ticket") or ""))
        raise
    permit = read_ticket(answer.get("ticket") or "")
    if (not permit or permit.get("kind") != "free" or permit.get("nonce") != nonce or not _same(permit.get("machine") or {}, machine())
            or (use_id and (permit.get("id"), permit.get("tool")) != (use_id, tool))):
        raise Offline("激活服务器的回答不对，请稍后再试")
    _reported(results)
    _show(permit)
    return permit


def _reported(results: list[dict]) -> None:
    for result in results:
        (FOLDER / f"use-{result['id']}.json").unlink(missing_ok=True)


def _show(permit: dict | None) -> None:
    if permit and isinstance(permit.get("uses"), dict):
        _note(uses=permit["uses"])


def report_uses() -> None:
    """把等着报的结果报上去。没网就算了，下次再报。"""
    try:
        if _results():
            _ask()
    except (LicenseError, OSError) as exc:
        _log.warning("免费次数的结果还没报上去：%r", exc)


def _report_later() -> None:
    threading.Thread(target=report_uses, daemon=True).start()


class Use:
    """一次使用。买断的不计次数，id 是空的，下面几个方法都什么也不做。"""

    def __init__(self, tool: str = "", use_id: str = "") -> None:
        self.tool, self.id = tool, use_id

    def _end(self, state: str) -> None:
        if not self.id or self.id not in _live:
            return
        try:
            if state == "held":
                (FOLDER / f"use-{self.id}.json").unlink(missing_ok=True)
            else:
                _write_use(self.id, self.tool, state)
        except OSError as exc:
            _log.warning("没能记下这一次的结果：%r", exc)
        _live.discard(self.id)
        if state != "held":
            _report_later()

    def done(self) -> None:
        """做成了，算一次。"""
        self._end("done")

    def failed(self) -> None:
        """没做成或者取消了，退回。"""
        self._end("failed")

    def hold(self) -> None:
        """前半程做完了，这一次先占着，后半程用同一个 id 接着做。"""
        self._end("held")


def begin(tool: str, tool_name: str, held: str = "", offline: bool = False, need_code: str = "", consoles: list[str] | None = None) -> tuple[Use, dict | None]:
    """换卡、美化、存档开始一次新的操作之前调，返回 (这一次, 不能用的原因)。能用时原因是 None，做完要调 done() 或 failed()。

    held     接着用以前占下的那一次（存在电脑上的旧卡）
    offline  连不上服务器也放行，只给前半程已经核对过的后半程用
    need_code  免费次数不够格，要买断或临时码才行；内容是没有码时给用户看的话
    consoles  线刷要写的主机，console_ids() 的结果"""
    try:
        if _owned(tool):
            return Use(), None
        use_id = held or uuid.uuid4().hex
        try:
            _ask(tool, use_id, **({"temp": True} if need_code else {}), **({"consoles": consoles} if consoles else {}))
        except LicenseError as exc:
            if exc.reason == "spent" and held:
                return begin(tool, tool_name, need_code=need_code, consoles=consoles)
            if exc.reason in ("used_up", "no_code"):
                raise LicenseError(need_code or (OVER if tool in FREE else NEED_SWAP if tool in TEMP else NEED), exc.reason) from None
            if isinstance(exc, Offline) or exc.reason == "limited":
                if not held:                                # 可能占上了、只是回答没收到：下次联网退回
                    _write_use(use_id, tool, "failed")
                if not (held and offline):
                    raise LicenseError(NEED_NET, "offline") from None
            else:
                raise
        use = Use(tool, use_id)
        _live.add(use_id)
        _write_use(use_id, tool, "running")
        return use, None
    except LicenseError as exc:
        return Use(), {"error": f"{tool_name}：{exc}", "license": True}
    except OSError as exc:
        return Use(), {"error": f"{tool_name}：{api.report(exc, '核对免费次数')}", "license": True}


def _settle(tool: str, use_id: str, state: str) -> None:
    if use_id:
        _write_use(use_id, tool, state)
        _report_later()


def give_back(tool: str, use_id: str) -> None:
    """占着的那一次不做了（删掉了存在电脑上的旧卡、线刷恢复了原样），退回。"""
    _settle(tool, use_id, "failed")


def spend(tool: str, use_id: str) -> None:
    """占着的那一次后来做成了（线刷写到一半，之后接着写完），算一次。不联网也能记，下次联网补报。"""
    _settle(tool, use_id, "done")


def _left(uses: dict | None = None) -> dict:
    uses = uses or _notes().get("uses") or {}
    return {tool: max(0, int(uses.get(tool, {}).get("limit", limit)) - int(uses.get(tool, {}).get("used", 0))) for tool, limit in FREE.items()}


def _temps(uses: dict | None = None) -> dict:
    """每个工具按次买的和临时码一共还剩几次。"""
    uses = uses or _notes().get("uses") or {}
    return {tool: int(uses.get(tool, {}).get("temp") or 0) for tool in TEMP}


def free_left(tool: str, consoles: list[str] | None = None) -> dict:
    """工具窗口里显示用：买断过是 {"full": True}，不然联网问还剩几次（按次买的和临时码另外写在 temp），连不上带上 offline。
    线刷带上 consoles，这台 30 天内刷过、再刷不扣时有 again。"""
    if _owned(tool):
        return {"full": True}
    try:
        permit = _ask(**({"consoles": consoles} if consoles else {}))
        uses, extra = permit["uses"], {"again": True} if permit.get("again") else {}
    except (LicenseError, OSError):
        uses, extra = None, {"offline": True}
    temp = _temps(uses).get(tool)
    return {"left": _left(uses).get(tool, 0), **({"temp": temp} if temp else {}), **extra}


# ======== 线刷：开始写入之前问一声 ========

def start_flash(consoles: list[str], held: str = "") -> tuple[Use, dict | None]:
    """线刷开始写一台主机之前调，consoles 是 console_ids() 的结果，返回和 begin() 一样。接着写（resume）和恢复原样（restore）不要调。

    开始往主机写之前把 use.id 记进写入记录，再调 use.hold() 占住：断电、关掉工具都不会退回，也不会再扣。写成功后 30 天内同一台再刷，服务器也不扣。
    写完调 spend("flash", id)，恢复原样之后调 give_back("flash", id)。上次写到一半又重新写的，把那次的 id 当 held 传进来。"""
    return begin("flash", "线刷", held=held, need_code=NEED_FLASH, consoles=list(consoles))


# ======== 工具箱首页调用 ========

def state() -> dict:
    """现在是什么状态，不联网。full 是全部工具都不限次，set 是买断了哪些工具。free 是每个工具还能免费用几次，temp 是按次买的和临时码
    还剩几次，都是上次问服务器时看到的。orders 是说过付款、还没确认的订单 {买的哪一项: 订单号}。"""
    full, part, here = bool(_ticket("full")), _set(), machine()
    return {
        "full": full, "set": part, "code": _load("code.txt").strip() if full or part else "",
        "free": _left(), "temp": _temps(),
        "orders": {o["item"]: no for no, o in _orders().items() if o.get("claimed")}, "machine": f"{here['board']}-{here['win']}",
    }


def activate(text: str, replace: str | None = None) -> dict:
    """输入激活码。也认作者用第二把密钥手工签的授权（一长串带点的文字）。返回新的状态和 kind；临时码和按次的码 kind 是 temp，另外带上 tool。"""
    text = str(text or "").strip()
    if not text:
        raise LicenseError("请输入激活码")
    if "." in text:
        ticket = "".join(text.split())
        code = ""
    else:
        nonce = uuid.uuid4().hex
        answer = _post("activate", {"code": text, "machine": machine(), "nonce": nonce, "v": RULES, **({"replace": replace} if replace else {})})
        ticket, code = answer["ticket"], text.upper()
        if answer.get("tool"):                              # 按次的码：记在服务器上，这里只更新显示的次数
            permit = read_ticket(ticket)
            _show(permit if permit and permit.get("nonce") == nonce else None)
            return {"kind": "temp", "tool": answer["tool"], **state()}
    kind = _keep(ticket)["kind"]
    _save("code.txt", code)
    return {"kind": kind, **state()}


def shop() -> dict:
    """能买的几项和价格，见 server/rules.js 的 _items()。"""
    return _post("info")


def _orders() -> dict:
    """没处理完的订单 {订单号: {item, claimed, at}}。0.5.1 以前只记一个订单号。"""
    notes = _notes()
    orders = notes["orders"] if isinstance(notes.get("orders"), dict) else {}
    old = notes.get("order")
    return {**({str(old): {"item": "", "claimed": True, "at": int(time.time())}} if old else {}), **orders}


def _forget_order(no: str) -> None:
    _note(order=None, orders={n: o for n, o in _orders().items() if n != no} or None)


def _order(name: str, body: dict) -> dict:
    """问一笔订单，有了结果就记下来。到账确认了：买断的直接激活，按次的更新显示的次数。"""
    nonce = uuid.uuid4().hex
    answer = _post(name, {**body, "machine": machine(), "nonce": nonce})
    no, status = answer["no"], answer.get("state")
    if status == "done":
        if answer.get("tool"):
            permit = read_ticket(answer["ticket"])
            _show(permit if permit and permit.get("nonce") == nonce else None)
        else:
            _keep(answer["ticket"])
            _save("code.txt", answer["code"])
    if status in ("done", "closed"):
        _forget_order(no)
    else:
        known = _orders()
        _note(order=None, orders={**known, no: {"item": answer.get("item") or "", "claimed": status != "open", "at": known.get(no, {}).get("at") or int(time.time())}})
    return {k: v for k, v in answer.items() if k != "ticket"}


def order(item: str) -> dict:
    """买一项，item 是 shop() 里的 id。"""
    return _order("order", {"item": str(item)})


def claim(no: str) -> dict:
    return _order("claim", {"no": str(no)})


def order_state(no: str) -> dict:
    return _order("orderstate", {"no": str(no)})


def refresh() -> dict:
    """工具箱打开时、有订单在等的时候在后台跑：订单可能已经确认了；买断的隔几天问一次还在不在。连不上就算了。"""
    try:
        if not _ticket("full"):
            report_uses()
        for no, known in _orders().items():
            if not known.get("claimed") and time.time() > int(known.get("at") or 0) + ORDER_FOR:
                _forget_order(no)
                continue
            try:
                order_state(no)
            except Offline:
                raise
            except LicenseError:
                _forget_order(no)
        held = [t for t in (_ticket("full"), _ticket("set")) if t]
        if held and int(time.time()) >= int(_notes().get("checked") or 0) + CHECK_EVERY:
            for ticket in held:
                answer = _post("check", {"id": ticket["id"], "machine": machine()})
                gone = read_ticket(answer.get("ticket") or "") if answer.get("state") == "revoked" else None
                if gone and gone.get("kind") == "revoked" and gone.get("id") == ticket["id"]:
                    (FOLDER / f"{ticket['kind']}.txt").unlink(missing_ok=True)
            _note(checked=int(time.time()))
    except (LicenseError, OSError) as exc:
        _log.warning("没能核对授权：%r", exc)
    return state()
