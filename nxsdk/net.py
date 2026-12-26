"""下载站的两条线路，和能接着下的下载。

下载站有两个入口，内容完全一样，只是域名不同：国内线路直连国内服务器，海外线路经过 Cloudflare。
程序里的网址一律写国内线路的（ORIGINS["cn"]），真正去连的时候才换成当前用的线路：

- 选线路：和下载站网页的自动识别一样。第一次连下载站时问海外入口的 /api/line/region（Cloudflare 看到的国家），
  在中国大陆（CN）走国内线路，其他地区走海外线路；问不到就走国内线路。
  开着分流代理的国内用户，Cloudflare 看到的是代理出口的国家：到国内服务器的延迟低于 NEAR_MS 就还是按国内算。
- 换线路：一条线路连不上（断网、超时、被拦、服务器出错）就换另一条试；下载中途断了也换另一条接着下。
  换成功的那条，这次运行后面的下载都先用它。
- 接着下：断了从断的地方继续（Range + If-Range），服务器上的文件换了就从头下，不会拼出坏文件。
- 海外入口不接受 HEAD 请求（会返回 403），所以问文件信息用只取 1 个字节的 GET（probe）。

不是下载站的网址（用户自己填的下载地址）原样去连，也一样能接着下。

所有 https 连接都要用 tls()：网吧这类精简过的系统里根证书不全，只靠系统自带的会连不上。
"""

from __future__ import annotations

import functools
import http.client
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi

ORIGINS = {"cn": "https://download.liliwiki.com", "global": "https://global-download.liliwiki.com"}
REGION_PATH = "/api/line/region"   # 下载站网页自动选线路用的同一个接口，返回 {"country": "CN"}
REGION_TIMEOUT = 4                  # 和网页一样最多等 4 秒
NEAR_MS = 120                       # 到国内服务器的延迟低于这个就按国内算（和网页一样）
USER_AGENT = "NXToolbox/2.0"
BLOCK = 256 * 1024
RETRIES = 4                    # 一直没有进展时最多再试几次（每次都会先换线路）
RETRY_WAIT = (1, 2, 4, 8)      # 每次重试前等几秒
FINAL_HTTP = {304, 400, 401, 404, 410, 416}   # 这些换线路、重试也没用，直接抛出（304 是条件请求"没变"）

_lock = threading.Lock()
_line: str | None = None       # 现在先用哪条线路，None 表示还没选


# ======== 安全连接 ========

@functools.cache
def tls() -> ssl.SSLContext:
    """验证服务器用的根证书：系统里的，加上工具箱自己带的一份（certifi）。

    Windows 平时不带全根证书，要用到时才由系统自己去下载，Python 不会触发这一步。网吧电脑每次重启都还原，
    就一直缺着，报 CERTIFICATE_VERIFY_FAILED。系统里的也要留着：公司网络会往里面加自己的证书。"""
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


# ======== 线路 ========

def _split(url: str) -> str | None:
    """下载站的网址返回去掉域名后的路径，别的网址返回 None。"""
    for origin in ORIGINS.values():
        if url.startswith(origin + "/"):
            return url[len(origin):]
    return None


def _country() -> str:
    """Cloudflare 看到的国家代码，问不到返回空字符串。"""
    req = urllib.request.Request(ORIGINS["global"] + REGION_PATH, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=REGION_TIMEOUT, context=tls()) as resp:
            return str(json.loads(resp.read(4096).decode("utf-8")).get("country") or "").upper()
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return ""


def _direct_rtt() -> float:
    """到国内服务器的往返延迟（毫秒），和网页一样：同一条连接上问两次 REGION_PATH，取快的那次
    （第二次不用再握手，约等于一次往返）。不走代理设置，但开着 TUN 模式代理时量到的就是实际走的路。
    连不上返回无穷大。"""
    parts = urllib.parse.urlsplit(ORIGINS["cn"])
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=2, context=tls())
    else:
        conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=2)
    best = float("inf")
    try:
        for _ in range(2):
            start = time.perf_counter()
            conn.request("GET", REGION_PATH, headers={"User-Agent": USER_AGENT})
            conn.getresponse().read()
            best = min(best, (time.perf_counter() - start) * 1000)
    except (OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return best


def _detect() -> str:
    """在不在中国大陆。问不到就当在国内：海外线路在国内经常连不上，国内线路在海外只是慢。"""
    country = _country()
    if not country or country == "CN":
        return "cn"
    return "cn" if _direct_rtt() < NEAR_MS else "global"


def line() -> str:
    """现在先用的线路："cn" 或 "global"。第一次调用时才去选（要连一下网，最多等 REGION_TIMEOUT 秒，再加测延迟的 2 秒）。"""
    global _line
    with _lock:
        if _line is None:
            _line = _detect()
        return _line


def _prefer(key: str) -> None:
    global _line
    with _lock:
        _line = key


def _other(key: str) -> str:
    return "global" if key == "cn" else "cn"


def candidates(url: str) -> list[tuple[str | None, str]]:
    """按先后顺序列出要试的 (线路, 网址)。不是下载站的网址只有它自己，线路是 None。"""
    path = _split(url)
    if path is None:
        return [(None, url)]
    first = line()
    return [(key, ORIGINS[key] + path) for key in (first, _other(first))]


def _final(exc: BaseException) -> bool:
    """换线路、重试都没用的错误。"""
    return isinstance(exc, urllib.error.HTTPError) and exc.code in FINAL_HTTP


def open_url(url: str, headers: dict | None = None, timeout: float = 20):
    """连上网址，返回 urlopen 的结果（要自己关）。下载站的网址先用当前线路，连不上换另一条；
    两条都不行就抛第一条线路的错误。"""
    first_error = None
    for key, real in candidates(url):
        req = urllib.request.Request(real, headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            resp = urllib.request.urlopen(req, timeout=timeout, context=tls())
        except (OSError, http.client.HTTPException) as exc:
            if _final(exc):
                raise
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()                         # 错误页的连接用不上了，先关掉
            first_error = first_error or exc
            continue
        if key:
            _prefer(key)
        return resp
    raise first_error


def _demote(url: str) -> None:
    """这条线路下载到一半断了：下次先试另一条。"""
    for key, origin in ORIGINS.items():
        if url.startswith(origin + "/"):
            _prefer(_other(key))


# ======== 文件信息 ========

def _total(resp) -> int:
    """文件总大小：206 看 Content-Range 的 /后面，200 看 Content-Length。"""
    content_range = resp.headers.get("Content-Range") or ""
    if resp.status == 206 and "/" in content_range:
        tail = content_range.rsplit("/", 1)[1].strip()
        return int(tail) if tail.isdigit() else 0
    return int(resp.headers.get("Content-Length") or 0)


def identity(resp) -> dict:
    """用来判断服务器上的文件换没换：大小、ETag、最后修改时间。"""
    return {"size": _total(resp), "etag": resp.headers.get("ETag") or "",
            "modified": resp.headers.get("Last-Modified") or ""}


def probe(url: str, timeout: float = 10) -> dict:
    """问服务器这个文件现在是什么样的：identity 加上 "ranges"（能不能分段读）。
    用只取 1 个字节的 GET 代替 HEAD。"""
    with open_url(url, {"Range": "bytes=0-0", "Accept-Encoding": "identity"}, timeout) as resp:
        return {**identity(resp), "ranges": resp.status == 206}


def read_range(url: str, start: int, end: int, timeout: float = 20) -> bytes:
    """读文件的第 start 到 end 字节（都包含）。"""
    with open_url(url, {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}, timeout) as resp:
        if resp.status != 206:
            raise OSError("服务器不支持分段读取")
        return resp.read()


# ======== 下载 ========

def download(url: str, out, progress=None, check=None, timeout: float = 60) -> dict:
    """下载到打开着的二进制文件 out（从头写）。返回服务器上这个文件的 identity。

    progress(已下载字节, 总字节)；check() 要取消时抛异常（比如 Cancelled），原样往外抛。
    断了就接着下：先换线路，再从断的地方继续；连着 RETRIES 次没有进展才报错。"""
    out.seek(0)
    out.truncate()
    info, done, failures = None, 0, 0
    while True:
        if check:
            check()
        headers = {"Accept-Encoding": "identity"}
        if done and info:
            headers["Range"] = f"bytes={done}-"
            validator = _validator(info)
            if validator:
                headers["If-Range"] = validator
        before, used = done, None
        try:
            with open_url(url, headers, timeout) as resp:
                used = resp.geturl()
                if done and resp.status != 206:          # 服务器不能接着给，或者文件换了：从头来
                    out.seek(0)
                    out.truncate()
                    done, info = 0, None
                elif done and _range_start(resp) != done:  # 给的不是从断开的地方开始：不拼，从头来
                    out.seek(0)
                    out.truncate()
                    done, info = 0, None
                    raise OSError("服务器给的续传位置不对")
                if info is None:
                    info = identity(resp)
                while True:
                    if check:
                        check()
                    block = resp.read(BLOCK)
                    if not block:
                        break
                    if info["size"] and done + len(block) > info["size"]:   # 比文件大小还多：不对劲，从头来
                        out.seek(0)
                        out.truncate()
                        done, info = 0, None
                        raise OSError("收到的数据比文件大小还多")
                    out.write(block)
                    done += len(block)
                    if progress:
                        progress(done, info["size"])
            if not info["size"] or done == info["size"]:
                return info
            raise http.client.IncompleteRead(b"", info["size"] - done)
        except (OSError, http.client.HTTPException) as exc:
            if _final(exc):
                raise
            failures = 0 if done > before else failures + 1
            if failures > RETRIES:
                if info and info["size"] and done < info["size"]:
                    raise OSError(f"下载不完整（{done / 1048576:.1f} / {info['size'] / 1048576:.1f} MB），"
                                  "请检查网络后重试") from exc
                raise
            if used:
                _demote(used)
            _wait(RETRY_WAIT[min(failures, len(RETRY_WAIT)) - 1] if failures else 0, check)


def _validator(info: dict) -> str:
    """If-Range 用的标记：强 ETag 优先；弱 ETag（W/ 开头）按规范不能用，改用修改时间。"""
    etag = info["etag"]
    return etag if etag and not etag.startswith("W/") else info["modified"]


def _range_start(resp) -> int:
    """206 回复里 Content-Range 的起点，看不懂返回 -1。"""
    value = (resp.headers.get("Content-Range") or "").strip()
    if not value.startswith("bytes "):
        return -1
    first = value[6:].split("-", 1)[0].strip()
    return int(first) if first.isdigit() else -1


def _wait(seconds: float, check) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check:
            check()
        time.sleep(min(0.2, max(0.0, end - time.monotonic())))


def download_file(url: str, path: str | os.PathLike, progress=None, check=None, timeout: float = 60) -> dict:
    """下载到 path（覆盖）。失败时留下的半截文件由调用的人处理。"""
    with open(path, "wb") as out:
        return download(url, out, progress, check, timeout)


# ======== 进度：速度和剩余时间（和下载站网页的算法一样） ========

class Meter:
    """把 (已下载, 总大小) 变成 "12.3 / 45.6 MB · 2.1 MB/s · 剩余 16 秒"。
    剩余时间另外显示的地方（见 nxsdk/eta.py）用 left=False，只要前两样。
    至少隔 SAMPLE 秒采样一次，速度按 新 0.6 + 旧 0.4 平滑，数字不乱跳。"""
    SAMPLE = 0.25

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._at = clock()
        self._bytes = 0
        self.speed = 0.0                 # 字节/秒

    def update(self, done: int) -> None:
        now = self._clock()
        elapsed = now - self._at
        if done < self._bytes:           # 从头下了
            self._at, self._bytes, self.speed = now, done, 0.0
            return
        if elapsed < self.SAMPLE:
            return
        instant = (done - self._bytes) / elapsed
        self.speed = instant * 0.6 + self.speed * 0.4 if self.speed > 0 else instant
        self._at, self._bytes = now, done

    def text(self, done: int, total: int, left: bool = True) -> str:
        self.update(done)
        parts = [f"{done / 1048576:.1f} / {total / 1048576:.1f} MB" if total else f"{done / 1048576:.1f} MB"]
        if self.speed > 0 and done < total:
            parts.append(_speed(self.speed))
            if left:
                parts.append(f"剩余 {_remaining(int(-(-(total - done) // self.speed)))}")
        return " · ".join(parts)


def _speed(bps: float) -> str:
    return f"{bps / 1048576:.1f} MB/s" if bps >= 1048576 else f"{bps / 1024:.0f} KB/s"


def _remaining(seconds: int) -> str:
    if seconds < 60:
        return f"{max(seconds, 1)} 秒"
    if seconds < 3600:
        return f"{seconds // 60} 分 {seconds % 60} 秒"
    return f"{seconds // 3600} 小时 {seconds % 3600 // 60} 分"
