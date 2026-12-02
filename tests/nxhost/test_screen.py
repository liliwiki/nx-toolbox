"""窗口放进屏幕可用区域：放得下不动大小，放不下缩小，都在这块屏幕上居中。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support  # noqa: E402,F401
from nxhost import screen  # noqa: E402


class FitTest(unittest.TestCase):
    def test_fits_as_is(self):
        self.assertEqual(screen.fit((1060, 780), (560, 420), (0, 0, 2560, 1400)), (750, 310, 1060, 780, (560, 420)))

    def test_high_scaling_shrinks_to_work_area(self):
        # 1920×1080、150% 缩放：逻辑上只有 1280×（720 减去任务栏）
        self.assertEqual(screen.fit((1060, 780), (560, 420), (0, 0, 1280, 688)), (110, 0, 1060, 688, (560, 420)))

    def test_min_size_never_bigger_than_screen(self):
        self.assertEqual(screen.fit((1060, 780), (560, 420), (0, 0, 500, 400)), (0, 0, 500, 400, (500, 400)))

    def test_second_monitor_on_the_left(self):
        self.assertEqual(screen.fit((800, 700), (560, 420), (-1920, 0, 0, 1040)), (-1360, 170, 800, 700, (560, 420)))

    def test_place_always_gives_a_size(self):
        placed = screen.place((800, 700), (560, 420))
        self.assertLessEqual(placed["width"], 800)
        self.assertLessEqual(placed["min_size"][0], placed["width"])


if __name__ == "__main__":
    unittest.main()
