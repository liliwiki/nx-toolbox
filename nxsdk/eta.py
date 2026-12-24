"""剩余时间：所有工具共用的估算和说法。后台任务（nxsdk.api.Job）自带一个，页面用 ui/base.js 的 showEta 显示。

怎么接：任务开始时用 job.plan(步骤, [Part(...)]) 说清楚每一步要做多少事，照常报 job.progress(frac)，
progress() 返回的状态里就有 eta。要守住的只有一条：frac 走过的比例要和 Part 的量一致（按字节，不按个数）。
一批大小不一的文件用 Batch 算 frac；事先不知道要做多少的步骤就不要 plan，页面会照实说估不准。

怎么算：不同的事速度差好几倍，按一步里走过的比例直接推会先多后少。所以每一步拆成几段，每段是哪一类事、多少量都事先知道；
边做边量每一类的速度，剩下的每一段按它自己的速度算，加起来就是剩余时间。没有量过的那一类，先用同类的推，再用上次任务量到的，
都没有就只报这一步的，不编总数。
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from itertools import accumulate

DERIVED = {"read": ("write", 4), "verify": ("install", 2)}     # 还没读过的时候，先当读比写快这么多（实测更快，留点余量）
PER_FILE = {"write": 0.015, "read": 0.005}     # 每个文件另外要花的时间（秒）：建文件、记名字。小文件多的时候主要花在这上面
MEMORY = 30                                    # 速度主要看最近这么多秒，卡写久了变慢也跟得上
ENOUGH, ENOUGH_FOR = 4, {"download": 2}        # 量够这么多秒才开始给数
QUICK = {"clean"}                              # 往往不到一秒就做完，量不够上面的秒数：按整步花的时间算速度，不然总时间永远差这一步
GRACE = 2                                      # 一步刚开始这么多秒内还没 plan，先当正在算，不急着说估不准
SMOOTH = 6                                     # 新估的数和正在显示的差得多时，大约这么多秒靠过去
FILE_COST = 256 * 1024                         # Batch 里每个文件另外算这么多字节：小文件的时间主要花在建文件上


@dataclass
class Part:
    """一步里的一段。kind 是哪一类事（download、write、read、install……，同一类的速度放在一起量），size 是多少量。
    fixed 是时间和量无关的，seconds 是大概要多久。size 是 0 表示还不知道有多少，知道了再 plan 一次。"""
    kind: str
    size: int = 0
    files: int = 0
    seconds: float = 0


class Batch:
    """一批大小不一的文件的进度：按大小加上每个文件的固定开销算，几千个小文件和一个大文件都走得匀。"""

    def __init__(self, sizes) -> None:
        self._before = [0, *accumulate(size + FILE_COST for size in sizes)]
        self.total = self._before[-1]

    def frac(self, index: int, got: int = 0) -> float:
        """前 index 个做完了，第 index 个（从 0 数）又做了 got 字节。"""
        if not self.total:
            return 1.0
        at = self._before[index]
        return min(at + got, self._before[min(index + 1, len(self._before) - 1)]) / self.total


class Eta:
    def __init__(self, steps: list[str], clock=time.monotonic) -> None:
        self.steps, self.work = steps, {}
        self._clock = clock
        self._speed: dict[str, list[float]] = {}   # 哪一类 → 最近的 [量, 秒]
        self._past = _load()                       # 上次任务量到的速度
        self._last = None                          # 上一次看到的 (第几步, 第几段, 这一段做了多少, 时刻)
        self._step, self._since = None, 0.0        # 在第几步、什么时候开始的
        self._scope = None                         # 正在显示的是全部还是哪一步
        self._end = self._shown = self._at = None  # 估的完成时刻、页面上的秒数、上一次看的时刻

    def plan(self, step: str, parts: list[Part] | None) -> None:
        """记下一步要做的事，知道得更准了可以再记一次。各段在这一步进度里占的比例就是 size 的比例。
        空列表是没有事要做，None 是估不了（和没 plan 过一样）。"""
        self.work = {**self.work, step: parts}

    def look(self, step: int, frac: float, paused: bool = False) -> dict:
        """现在的剩余时间。页面每次来问进度时调一次。
        state：estimating 正在估算，all 整个任务的，step 只有这一步的，unknown 估不了，finishing 收尾，paused 暂停；
        left 是秒数（没有就是 None），text 是页面上的整句话，short 是放在按钮里的短说法。"""
        now, work = self._clock(), self.work
        parts = work.get(self.steps[step])
        index, done = _locate(parts, frac) if parts else (0, 0.0)
        self._measure((step, index, done), parts, paused, now)
        if step != self._step:
            self._quick(step, now)
            self._step, self._since = step, now
        span, self._at = now - (now if self._at is None else self._at), now
        if paused:
            if self._end is not None:
                self._end += span
            return _say("paused", "已暂停")
        if step == len(self.steps) - 1 and frac >= 1:
            return _say("finishing", "正在收尾…")
        if parts is None and now - self._since >= GRACE:
            return _say("unknown", "这一步估不准要多久")
        if parts is None:
            return _say("estimating", "正在估算剩余时间…", short="正在估算")
        here = self._sum([(part, 1 - done if n == index else 1.0) for n, part in enumerate(parts) if n >= index])
        unsized = bool(parts) and parts[index].kind != "fixed" and not parts[index].size and not parts[index].files
        if here is None or unsized or not any(self._measured(kind) for kind in self._speed):
            return _say("estimating", "正在估算剩余时间…", short="正在估算")
        later = [work.get(name) for name in self.steps[step + 1:]]
        rest = self._sum([(part, 1.0) for each in later for part in each]) if None not in later else None
        if rest is None:
            left = self._steady(("step", step), here, span, now)
            return _say("step", f"这一步还要{left}，后面的还估不准", here, f"这一步{left}")
        left = self._steady(("all",), here + rest, span, now)
        return _say("all", f"{'全部完成' if len(self.steps) > 1 else ''}还要{left}", here + rest, left)

    def remember(self) -> None:
        """任务结束时把量到的速度存下来，下次任务刚开始、后面的步骤还没做过时用。"""
        seen = {kind: speed[0] / speed[1] for kind, speed in self._speed.items() if self._measured(kind)}
        seen |= {kind: self._past[kind] for kind in QUICK if kind in self._past}
        if seen:
            _save({**_load(), **seen})

    # ---- 量速度 ----

    def _measure(self, at: tuple[int, int, float], parts: list[Part] | None, paused: bool, now: float) -> None:
        last, self._last = self._last, (*at, now)
        if paused or not parts or last is None or last[0] != at[0] or last[1] > at[1] or at[1] >= len(parts):
            return
        crossed = parts[last[1]:at[1] + 1]
        part = parts[at[1]]
        if part.kind == "fixed" or any(p.kind != part.kind for p in crossed):     # 跨过了不同的事，分不清各花了多久
            return
        shares = [1.0] * len(crossed)
        shares[-1] = at[2]
        shares[0] -= last[2]
        spent = now - last[3]
        moved = max(0.0, sum(share * p.size for share, p in zip(shares, crossed)))
        files = max(0.0, sum(share * p.files for share, p in zip(shares, crossed)))
        fade = math.exp(-spent / MEMORY)
        busy = max(spent * 0.1, spent - files * PER_FILE.get(part.kind, 0))
        speed = self._speed.setdefault(part.kind, [0.0, 0.0])
        speed[0], speed[1] = speed[0] * fade + moved, speed[1] * fade + busy

    def _quick(self, step: int, now: float) -> None:
        """走到第 step 步了：刚做完的步骤里有很快的那几类，按花的时间记下速度。
        可能两次问进度之间就做完了，这时只知道不会比这段时间更久，按最久的算。"""
        if self._step is None:
            return
        for index in range(self._step, step):
            parts = self.work.get(self.steps[index]) or []
            size = sum(part.size for part in parts)
            took = now - (self._since if index == self._step else self._at)
            if size and took > 0 and all(part.kind in QUICK for part in parts):
                self._past[parts[0].kind] = size / took

    def _measured(self, kind: str) -> bool:
        size, seconds = self._speed.get(kind, (0, 0))
        return seconds >= ENOUGH_FOR.get(kind, ENOUGH) and size > 0

    def _rate(self, kind: str) -> float:
        if self._measured(kind):
            return self._speed[kind][0] / self._speed[kind][1]
        base, times = DERIVED.get(kind, (None, 0))
        if base and self._measured(base):
            return self._rate(base) * times
        return self._past.get(kind, 0.0)

    def _sum(self, rest: list[tuple[Part, float]]) -> float | None:
        """这些段一共要多少秒，有一段估不了就是 None。"""
        total = 0.0
        for part, share in rest:
            if part.kind == "fixed":
                total += share * part.seconds
            elif part.size or part.files:
                rate = self._rate(part.kind)
                if not rate:
                    return None
                total += share * (part.size / rate + part.files * PER_FILE.get(part.kind, 0))
        return total

    # ---- 显示的数不来回跳 ----

    def _steady(self, scope: tuple, left: float, span: float, now: float) -> str:
        """显示的数照着完成时刻往下走，新估的只慢慢靠过去；变少马上改，变多要多出一截才改。"""
        if scope != self._scope or self._end is None:
            self._scope, self._end, self._shown = scope, now + left, None
        else:
            self._end += (now + left - self._end) * (1 - math.exp(-span / SMOOTH))
        remain = max(0.0, self._end - now)
        nice = _round(remain)
        if self._shown is None or nice < self._shown or remain > self._shown + max(5, self._shown * 0.1):
            self._shown = nice
        return words(self._shown)


def _say(state: str, text: str, left: float | None = None, short: str = "") -> dict:
    return {"state": state, "left": left, "text": text, "short": short}


def _round(seconds: float) -> int:
    """往上取整：一分钟内按 5 秒，三分钟内按 10 秒，一小时内按分钟，再长按 10 分钟。"""
    step = 5 if seconds <= 60 else 10 if seconds <= 180 else 60 if seconds <= 3600 else 600
    return max(5, math.ceil(seconds / step) * step)


def words(seconds: int) -> str:
    if seconds <= 5:
        return "不到 5 秒"
    if seconds < 60:
        return f"约 {seconds} 秒"
    if seconds < 3600:
        return f"约 {seconds // 60} 分 {seconds % 60} 秒" if seconds % 60 else f"约 {seconds // 60} 分钟"
    minutes = seconds % 3600 // 60
    return f"约 {seconds // 3600} 小时" + (f" {minutes} 分钟" if minutes else "")


def _locate(parts: list[Part], frac: float) -> tuple[int, float]:
    """这一步走到 frac 时在第几段、这一段做了多少（0~1）。"""
    total = sum(part.size for part in parts)
    if not total:
        return 0, frac
    at = frac * total
    for index, part in enumerate(parts):
        if at < part.size or index == len(parts) - 1:
            return index, min(1.0, at / part.size) if part.size else 1.0
        at -= part.size
    return len(parts) - 1, 1.0


# ---- 上次量到的速度 ----

def _file():
    from nxsdk import api                  # api 要用这个文件，放在开头会互相引用
    return api.DATA_DIR / "speeds.json"


def _load() -> dict[str, float]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items() if float(v) > 0}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _save(speeds: dict[str, float]) -> None:
    path = _file()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(speeds), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                               # 存不下来只是下次开头少个参考
