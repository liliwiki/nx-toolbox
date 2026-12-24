"""剩余时间的估算（nxsdk/eta.py）。时钟是假的，按编好的速度把任务走一遍，看每个时刻说了什么。"""

import json
import random
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxsdk import api, eta  # noqa: E402
from nxsdk.eta import Batch, Eta, Part  # noqa: E402

MB, GB = 1 << 20, 1 << 30
TICK = 0.15                                    # 页面多久问一次


class Run:
    """一次假的任务。stages 是 [(步骤, 这一段多少秒走完, 从多少走到多少)]。"""

    def __init__(self, steps, plans, past=None) -> None:
        self.now = 0.0
        with mock.patch.object(eta, "_load", return_value=past or {}):
            self.eta = Eta(steps, clock=lambda: self.now)
        self.steps = steps
        for step, parts in plans.items():
            self.eta.plan(step, parts)

    def play(self, stages, jitter=0.0, pause=None):
        """返回 [(真正还剩几秒, look 的结果)]。pause=(第几秒开始, 停多久)。"""
        seen, whole, gone, noise = [], sum(s for _, s, _, _ in stages), 0.0, random.Random(7)
        for step, seconds, start, end in stages:
            spent = 0.0
            while spent < seconds:
                frac, number = start + (end - start) * spent / seconds, self.steps.index(step)
                if pause and pause[0] <= gone + spent < pause[0] + TICK:
                    for _ in range(int(pause[1] / TICK)):
                        assert self.eta.look(number, frac, True)["state"] == "paused"
                        self.now += TICK
                seen.append((whole - gone - spent, self.eta.look(number, frac)))
                spent += TICK * (1 + noise.uniform(-jitter, jitter))
                self.now += TICK
            gone += seconds
        return seen


def number(text: str) -> int:
    """把「约 2 分 30 秒」变回秒数。"""
    units = {"小时": 3600, "分钟": 60, "分": 60, "秒": 1}
    return sum(int(n) * units[u] for n, u in re.findall(r"(\d+) (小时|分钟|分|秒)", text))


class EtaTest(unittest.TestCase):
    def assert_close(self, seen, slack=0.35):
        for left, say in seen:
            if say["state"] == "all":
                self.assertLess(abs(say["left"] - left), max(15, left * slack), f"还剩 {left:.0f} 秒，说的是 {say['text']}")

    def test_single_download(self):
        run = Run(["下载"], {"下载": [Part("download", 100 * MB)]})
        seen = run.play([("下载", 60, 0, 1)])
        self.assertEqual(seen[0][1]["text"], "正在估算剩余时间…")
        first = next(left for left, say in seen if say["state"] == "all")
        self.assertGreater(first, 56, "两三秒之后就要有数")
        self.assert_close(seen, 0.1)
        self.assertEqual(run.eta.look(0, 1.0)["state"], "finishing")

    def test_numbers_do_not_jump_back(self):
        run = Run(["下载"], {"下载": [Part("download", 100 * MB)]})
        shown = [number(say["text"]) for _, say in run.play([("下载", 200, 0, 1)], jitter=0.9) if say["state"] == "all"]
        self.assertLessEqual(sum(b > a for a, b in zip(shown, shown[1:])), 1, "速度抖动时不能来回跳")

    def test_slowing_down_is_followed(self):
        run = Run(["写"], {"写": [Part("write", GB)]})
        seen = run.play([("写", 60, 0, 0.5), ("写", 240, 0.5, 1)])
        late = [(left, say) for left, say in seen if left < 180]          # 慢了四倍，一分钟后要跟上
        self.assert_close(late)

    def test_total_covers_later_steps_at_their_own_speed(self):
        steps = ["写", "核对"]
        run = Run(steps, {"写": [Part("write", GB)], "核对": [Part("read", GB)]})
        seen = run.play([("写", 100, 0, 1), ("核对", 25, 0, 1)])
        self.assert_close(seen, 0.2)
        self.assertTrue(any(say["text"].startswith("全部完成还要约") for _, say in seen))

    def test_unknown_later_step_is_said_not_guessed(self):
        run = Run(["下载", "附加"], {"下载": [Part("download", 100 * MB)]})
        seen = run.play([("下载", 30, 0, 1), ("附加", 5, 0, 1)])
        states = [say["state"] for _, say in seen]
        self.assertNotIn("all", states)
        middle = next(say for left, say in seen if left < 20)
        self.assertRegex(middle["text"], r"^这一步还要约 \d+ 秒，后面的还估不准$")
        self.assertEqual(seen[-1][1]["text"], "这一步估不准要多久")

    def test_kind_never_measured_needs_last_time(self):
        """下载的时候还没往卡上写过：第一次用只说这一步的，上次量过写卡的速度就能说总的。"""
        plans = {"下载": [Part("download", 100 * MB)], "安装": [Part("install", 100 * MB)], "校验": [Part("verify", 100 * MB)]}
        stages = [("下载", 20, 0, 1), ("安装", 50, 0, 1), ("校验", 20, 0, 1)]
        first = Run(list(plans), plans).play(stages)
        self.assertEqual({say["state"] for left, say in first if 72 < left < 86}, {"step"})
        self.assertEqual({say["state"] for left, say in first if 1 < left < 60}, {"all"})
        again = Run(list(plans), plans, past={"install": 2 * MB, "verify": 5 * MB}).play(stages)
        self.assertEqual({say["state"] for left, say in again if 1 < left < 86}, {"all"})
        self.assert_close(again, 0.1)

    def test_step_too_quick_to_measure_is_still_remembered(self):
        """清理旧文件常常一眨眼就做完，量不够秒数。记不下来的话，每次都说后面的估不准。"""
        steps = ["快照", "清理", "安装"]
        plans = {"快照": [Part("snapshot", 100 * MB)], "清理": [Part("clean", 99)], "安装": [Part("install", 100 * MB)]}
        for took in (0.6, 0.0):                # 问到过几次；两次问进度之间就做完了
            run = Run(steps, plans)
            run.play([("快照", 20, 0, 1), ("清理", took, 0, 1), ("安装", 40, 0, 1)])
            with mock.patch.object(eta, "_save") as save, mock.patch.object(eta, "_load", return_value={}):
                run.eta.remember()
            past = save.call_args[0][0]
            self.assertLessEqual(99 / past["clean"], 1, "记的速度不能离谱")
            again = Run(steps, plans, past)
            seen = again.play([("快照", 20, 0, 1), ("清理", took, 0, 1), ("安装", 40, 0, 1)])
            self.assertNotIn("step", {say["state"] for _, say in seen}, "第二次从头就该给总时间")
            self.assert_close(seen)

    def test_size_known_later(self):
        run = Run(["下载"], {"下载": [Part("download")]})
        for _ in range(40):
            self.assertEqual(run.eta.look(0, 0.0)["state"], "estimating")
            run.now += TICK
        run.eta.plan("下载", [Part("download", 100 * MB)])
        self.assertIn("all", [say["state"] for _, say in run.play([("下载", 20, 0, 1)])])

    def test_steps_with_nothing_to_do_cost_nothing(self):
        run = Run(["写", "空"], {"写": [Part("write", GB)], "空": []})
        self.assert_close(run.play([("写", 60, 0, 1)]), 0.1)

    def test_pause(self):
        run = Run(["写"], {"写": [Part("write", GB)]})
        self.assert_close(run.play([("写", 120, 0, 1)], pause=(30, 600)), 0.1)

    def test_batch_of_mixed_files(self):
        """两千个小文件加一个大文件：按大小算比例，估的不会因为走到大文件就乱掉。"""
        sizes = [4096] * 2000 + [500 * MB]
        batch = Batch(sizes)
        self.assertEqual((batch.frac(0), batch.frac(2001), Batch([]).frac(0)), (0.0, 1.0, 1.0))
        self.assertLess(batch.frac(2000), batch.frac(2000, 100 * MB))
        self.assertEqual(batch.frac(2000, 600 * MB), 1.0)
        fracs = [batch.frac(n) for n in range(2002)]
        self.assertEqual(fracs, sorted(fracs))

    def test_words(self):
        for seconds, text in ((0, "不到 5 秒"), (12, "约 15 秒"), (60, "约 1 分钟"), (61, "约 1 分 10 秒"), (170, "约 2 分 50 秒"), (175, "约 3 分钟"),
                              (200, "约 4 分钟"), (3600, "约 1 小时"), (3700, "约 1 小时 10 分钟"), (7200, "约 2 小时")):
            self.assertEqual(eta.words(eta._round(seconds)), text, seconds)


class RealCardTest(unittest.TestCase):
    """2026-12-21 真卡换卡时量到的各步用时：写和读回核对交替着来，还有几百个小文件。"""

    SIZES = {"分区": [("write", 2.65, 0, 142), ("read", 2.65, 0, 20)], "虚拟系统": [("write", 2.81, 0, 125), ("read", 2.81, 0, 19)],
             "文件": [("write", 0.12, 782, 18)], "核对": [("read", 0.12, 782, 6)]}

    def test_replay(self):
        plans = {"格式化": [Part("fixed", seconds=5)], **{step: [Part(kind, int(gb * GB), files) for kind, gb, files, _ in parts]
                                                       for step, parts in self.SIZES.items()}, "收尾": [Part("fixed", seconds=5)]}
        stages = [("格式化", 3, 0, 1)]
        for step, parts in self.SIZES.items():
            stages += [(step, seconds, n / len(parts), (n + 1) / len(parts)) for n, (*_, seconds) in enumerate(parts)]
        seen = Run(list(plans), plans).play([*stages, ("收尾", 1, 0, 1)])
        known = [(left, say) for left, say in seen if say["state"] == "all"]
        self.assertGreater(len(known), len(seen) * 0.95, "开头几秒之后一直要有数")
        for left, say in known:
            self.assertLess(abs(say["left"] - left), max(20, left * 0.35), f"还剩 {left:.0f} 秒，说的是 {say['text']}")


class JobTest(unittest.TestCase):
    def test_job_carries_eta_and_remembers_speed(self):
        def work(job):
            job.plan("下载", [Part("download", 100)])
            job.step("下载")
            for n in range(1, 51):
                time.sleep(0.05)
                job.progress(n / 50)
            return {}

        job, seen = api.Job("测试", ["下载"]).start(work), []
        while (state := job.snapshot())["running"]:
            seen.append(state["eta"]["state"])
            time.sleep(0.02)
        self.assertEqual(seen[0], "estimating")
        self.assertIn("all", seen)
        self.assertIsNone(state["eta"], "结束以后不再有剩余时间")
        self.assertIsNone(state["error"])
        saved = json.loads(eta._file().read_text(encoding="utf-8"))
        self.assertTrue(20 < saved["download"] < 60, saved)
        json.dumps(state, ensure_ascii=False)

    def test_broken_speed_file_is_ignored(self):
        path = eta._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        for text in ("[]", "{", '{"a": "x"}'):
            path.write_text(text, encoding="utf-8")
            self.assertEqual(eta._load(), {})


if __name__ == "__main__":
    unittest.main()
