"""标签分配：等长 + 无前缀冲突 + 左右手交替优先。

这个模块存在的原因是 Vimium 的一个真实 bug：混用一字符与两字符标签时，
`j` 会是 `ja` 的前缀，于是 `j` 永远选不中。修法不是排序，是**同批等长**。
"""

import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map import labels as L  # noqa: E402


class LabelInvariants(unittest.TestCase):
    def test_small_counts_are_single_char(self):
        for n in range(1, 10):
            got = L.labels(n)
            self.assertEqual(len(got), n)
            self.assertTrue(L.all_equal_length(got), f"n={n} 混了长度")
            self.assertFalse(L.has_prefix_conflict(got), f"n={n} 有前缀冲突")

    def test_ten_targets_switch_to_two_char(self):
        got = L.labels(10)
        self.assertEqual(len(got), 10)
        self.assertTrue(all(len(x) == 2 for x in got), "10 个以上必须全两字符")
        self.assertFalse(L.has_prefix_conflict(got))

    def test_no_conflict_across_all_supported_sizes(self):
        for n in [1, 8, 9, 10, 20, 32, 33, 50, 81]:
            got = L.labels(n)
            self.assertEqual(len(got), n, f"n={n} 数量不对")
            self.assertTrue(L.all_equal_length(got), f"n={n} 混了长度")
            self.assertFalse(L.has_prefix_conflict(got), f"n={n} 有前缀冲突")

    def test_alternating_hands_come_first(self):
        got = L.labels(12)
        # 第 1 个应是「左手 + 右手」的交替组合，而不是同手 aa
        self.assertIn(got[0][0], L.LEFT)
        self.assertIn(got[0][1], L.RIGHT)
        self.assertNotEqual(got[0][0], got[0][1])

    def test_over_limit_raises_instead_of_going_to_three_chars(self):
        with self.assertRaises(L.TooManyTargets):
            L.labels(82)

    def test_zero(self):
        self.assertEqual(L.labels(0), [])

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            L.labels(-1)

    def test_deterministic(self):
        self.assertEqual(L.labels(37), L.labels(37))


if __name__ == "__main__":
    unittest.main()
