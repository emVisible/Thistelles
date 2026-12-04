"""Vision 通道的纯逻辑部分：文本块 → 行。

不依赖 Vision 框架，所以能在任何环境跑测试。真正调 Vision 的那部分在
vision.ocr()，本文件只测「给定文本块，行聚得对不对」。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map.vision import (  # noqa: E402
    Row,
    TextBlock,
    blocks_from_observations,
    group_rows,
    languages_for,
    level_for,
)


def block(text, x, y, w=0.1, h=0.02, conf=0.9):
    return TextBlock(text=text, x=x, y=y, width=w, height=h, confidence=conf)


class Grouping(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(group_rows([]), [])

    def test_same_y_merges_into_one_row(self):
        rows = group_rows([block("已连接", 0.6, 0.90), block("最新的是吗", 0.2, 0.902)])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].text, "最新的是吗 ¦ 已连接")

    def test_different_y_makes_two_rows(self):
        rows = group_rows([block("上", 0.1, 0.90), block("下", 0.1, 0.80)])
        self.assertEqual(len(rows), 2)

    def test_rows_are_top_to_bottom(self):
        rows = group_rows([block("下", 0.1, 0.10), block("上", 0.1, 0.90)])
        self.assertEqual([r.text for r in rows], ["上", "下"])

    def test_row_text_is_left_to_right(self):
        rows = group_rows([block("右", 0.8, 0.5), block("左", 0.1, 0.5)])
        self.assertEqual(rows[0].text, "左 ¦ 右")

    def test_tolerance_is_configurable(self):
        blocks = [block("a", 0.1, 0.500), block("b", 0.1, 0.520)]
        self.assertEqual(len(group_rows(blocks, tolerance=0.015)), 2)
        self.assertEqual(len(group_rows(blocks, tolerance=0.030)), 1)

    def test_empty_text_is_dropped_from_row(self):
        rows = group_rows([block("有字", 0.1, 0.5), block("   ", 0.5, 0.5)])
        self.assertEqual(rows[0].text, "有字")


class ObservationConversion(unittest.TestCase):
    """用假对象模拟 VNRecognizedTextObservation，验证转换与过滤。"""

    class _Event:
        def __init__(self, text, conf, x=0.1, y=0.5):
            self._text, self._conf, self._x, self._y = text, conf, x, y

        def topCandidates_(self, n):
            class C:
                def __init__(self, t, c):
                    self._t, self._c = t, c

                def string(self):
                    return self._t

                def confidence(self):
                    return self._c

            return [C(self._text, self._conf)]

        def boundingBox(self):
            class Box:
                origin = type("O", (), {"x": self._x, "y": self._y})()
                size = type("S", (), {"width": 0.2, "height": 0.02})()

            return Box()

    def test_low_confidence_is_dropped(self):
        obs = [self._Event("噪声 ARffj.", 0.5), self._Event("真文本", 0.95)]
        blocks = blocks_from_observations(obs, min_confidence=0.6)
        self.assertEqual([b.text for b in blocks], ["真文本"])

    def test_blank_is_dropped(self):
        blocks = blocks_from_observations([self._Event("   ", 0.99)])
        self.assertEqual(blocks, [])

    def test_confidence_and_text_preserved(self):
        blocks = blocks_from_observations([self._Event("豹豹", 0.87)])
        self.assertEqual(blocks[0].text, "豹豹")
        self.assertAlmostEqual(blocks[0].confidence, 0.87)


class Modes(unittest.TestCase):
    def test_fast_maps_to_fast(self):
        self.assertEqual(level_for("fast"), "fast")

    def test_full_maps_to_accurate(self):
        self.assertEqual(level_for("full"), "accurate")

    def test_unknown_defaults_to_accurate(self):
        self.assertEqual(level_for("whatever"), "accurate")

    def test_english_hint_drops_chinese(self):
        self.assertEqual(languages_for("en"), ["en-US"])

    def test_default_keeps_both(self):
        self.assertEqual(languages_for(None), ["zh-Hans", "en-US"])


class IconNoise(unittest.TestCase):
    """OCR 质量的两个真问题，都来自实测一张深色主题窗口（89 块，40% 低置信）。

    结论：**参数救不了低对比度小字**，能做的是「别把明显的图标误读当成正文」。
    """

    def test_icon_prefix_stripped(self):
        from thistelles.map.vision import strip_icon_edges

        # Vision 把列表前的图标读成 ⑦ / 口 / 回
        self.assertEqual(strip_icon_edges("⑦已编辑 4个文件"), "已编辑 4个文件")
        self.assertEqual(strip_icon_edges("回 已运行 2条命令"), "已运行 2条命令")

    def test_ambiguous_chars_kept_when_they_are_words(self):
        """`口` `日` `回` 是合法汉字。宽松版会把这些词切坏——实测过。"""
        from thistelles.map.vision import strip_icon_edges

        self.assertEqual(strip_icon_edges("回答"), "回答")
        self.assertEqual(strip_icon_edges("日期怎么办"), "日期怎么办")

    def test_pure_symbols_are_noise(self):
        from thistelles.map.vision import is_noise

        for s in ("×", "＋", "〈〉", ""):
            self.assertTrue(is_noise(s, 0.3), f"{s!r} 该判噪声")

    def test_short_high_confidence_content_is_kept(self):
        from thistelles.map.vision import is_noise

        # Q币 / 21h 是真内容，不能因为短就丢
        self.assertFalse(is_noise("Q币", 0.3))
        self.assertFalse(is_noise("21h", 1.0))

    def test_real_chinese_sentence_kept_at_low_confidence(self):
        """低置信不等于噪声：`eslint 和tsc 都没有报错` 置信 0.30 但完全正确。"""
        from thistelles.map.vision import is_noise

        self.assertFalse(is_noise("eslint 和tsc 都没有报错", 0.3))

    def test_language_order_is_chinese_first(self):
        """英文在前会把中文整段丢掉（实测 89 块 → 41 块，且几乎全是乱码）。"""
        from thistelles.map.vision import languages_for

        self.assertEqual(languages_for(None)[0], "zh-Hans")


if __name__ == "__main__":
    unittest.main()
