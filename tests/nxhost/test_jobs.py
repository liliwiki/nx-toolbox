"""后台任务：跑在线程里，跑的时候电脑不睡眠，跑完（不管成功、失败还是停止）恢复。"""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxhost import jobs as api  # noqa: E402


def wait(job: api.Job) -> dict:
    deadline = time.time() + 5
    while job.snapshot()["running"] and time.time() < deadline:
        time.sleep(0.01)
    return job.snapshot()


class KeepAwakeTest(unittest.TestCase):
    def run_job(self, work) -> tuple[dict, list[bool]]:
        calls = []
        self.calls = calls
        with mock.patch.object(api, "keep_awake", calls.append):
            state = wait(api.Job("测试", ["一步"]).start(work))
        return state, calls

    def test_on_while_running_off_after(self):
        during = []
        state, calls = self.run_job(lambda job: during.append(list(self.calls)) or {"ok": True})
        self.assertEqual(during, [[True]], "任务跑的时候已经打开")
        self.assertEqual(calls, [True, False])
        self.assertEqual(state["result"], {"ok": True})

    def test_off_after_failure_and_stop(self):
        def fail(job):
            raise OSError("坏了")

        def stop(job):
            raise api.Cancelled

        for work in (fail, stop):
            with self.subTest(work=work.__name__):
                _, calls = self.run_job(work)
                self.assertEqual(calls, [True, False])

    def test_real_call_does_not_raise(self):
        api.keep_awake(True)
        api.keep_awake(False)


if __name__ == "__main__":
    unittest.main()
