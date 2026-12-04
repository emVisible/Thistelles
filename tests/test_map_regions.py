"""区域切分：实测驱动的回归。

第一版按「y 间隔断开」切区域，在 MangoDisk 窗口上失败：32 行文本的最大间隔
只有中位行距的 1.7 倍，阈值 2.5 倍永远达不到，全部归成一个区域。密集文本
界面上没有「明显的空白带」。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map.runner import _regions_from_rows  # noqa: E402
from thistelles.map.vision import Row, TextBlock  # noqa: E402


def row(y, h=0.02, text="x"):
    return Row(blocks=[TextBlock(text=text, x=0.0, y=y, width=0.5, height=h, confidence=0.9)])


class RegionSplitting(unittest.TestCase):
    def test_empty_gives_no_regions(self):
        self.assertEqual(_regions_from_rows([], 1000, 800), [])

    def test_dense_text_is_not_one_giant_region(self):
        # 这条是实测回归：均匀密集的 32 行，间隔都很小，必须切成多块。
        rows = [row(0.95 - i * 0.027) for i in range(32)]
        regions = _regions_from_rows(rows, 1280, 800)
        self.assertGreaterEqual(len(regions), 3, "密集文本被归成太少区域")

    def test_capped_at_six_regions(self):
        rows = [row(0.99 - i * 0.01) for i in range(200)]
        self.assertLessEqual(len(_regions_from_rows(rows, 800, 600)), 6)

    def test_each_region_at_most_twelve_rows(self):
        rows = [row(0.99 - i * 0.02) for i in range(48)]
        regions = _regions_from_rows(rows, 1280, 800)
        for _name, _x, _y, _w, h in regions:
            # 高度除以行高估算行数，允许 1 行误差
            approx_rows = h / (0.02 * 800)
            self.assertLessEqual(approx_rows, 13.5, f"区域含太多行: {approx_rows:.1f}")

    def test_single_row_is_one_region(self):
        self.assertEqual(len(_regions_from_rows([row(0.5)], 800, 600)), 1)

    def test_regions_are_named_in_order(self):
        rows = [row(0.9 - i * 0.03) for i in range(12)]
        names = [r[0] for r in _regions_from_rows(rows, 800, 600)]
        self.assertEqual(names, [f"r{i}" for i in range(len(names))])

    def test_regions_stay_inside_window(self):
        rows = [row(0.95 - i * 0.02) for i in range(24)]
        for _n, x, y, w, h in _regions_from_rows(rows, 1280, 800):
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)
            self.assertLessEqual(y + h, 800 + 40, "区域超出窗口下边界")


if __name__ == "__main__":
    unittest.main()
