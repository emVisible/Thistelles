"""DSL 渲染：给 AI 读的产物。

三条判据在这份测试里锁住：
1. 文本永远在引号里。
2. 超出行数上限时给 more=N，而**不是静默截断**。
3. 头部必须带 scale 与来源，否则下游无法正确换算、无法判断可信度。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map.dsl import MAX_TEXT_ROWS, render_rows, render_vision  # noqa: E402
from thistelles.map.vision import Row, TextBlock, VisionResult  # noqa: E402


def row(text, x=0.0, y=0.5):
    return Row(blocks=[TextBlock(text=text, x=x, y=y, width=0.2, height=0.02, confidence=0.9)])


def vision(*texts, blocks=None):
    rows = [row(t) for t in texts]
    return VisionResult(
        rows=rows,
        block_count=blocks if blocks is not None else len(texts),
        elapsed_ms=12.0,
        level="accurate",
        languages=["zh-Hans", "en-US"],
    )


class Rendering(unittest.TestCase):
    def test_header_carries_scale_and_source(self):
        out = render_vision(
            vision("豹豹"),
            app="Warp",
            window_title="终端",
            display=(2560, 1440),
            scale=0.4,
        )
        self.assertIn("scale=0.4", out)
        self.assertIn("src=vision", out)
        self.assertIn("Warp", out)

    def test_text_is_always_quoted(self):
        out = render_vision(vision("rm -rf /tmp"), app="X", window_title="y", display=(1, 1))
        self.assertIn('"rm -rf /tmp"', out)

    def test_quote_in_text_does_not_break_format(self):
        out = render_vision(vision('say "hello"'), app="X", window_title="winner", display=(1, 1))
        # 内部引号被替换为单引号，行结构仍然完整
        self.assertIn("say 'hello'", out)
        self.assertNotIn('""hello""', out)

    def test_rows_are_numbered(self):
        out = render_vision(vision("第一行", "第二行"), app="X", window_title="w", display=(1, 1))
        self.assertIn("t1", out)
        self.assertIn("t2", out)

    def test_block_and_row_counts_in_header(self):
        out = render_vision(vision("a", "b", "c", blocks=9), app="X", window_title="w", display=(1, 1))
        self.assertIn("blocks=9", out)
        self.assertIn("rows=3", out)


class Budget(unittest.TestCase):
    def test_omitted_rows_are_declared_not_silent(self):
        many = [row(f"line {i}") for i in range(MAX_TEXT_ROWS + 7)]
        lines, omitted = render_rows(many)
        self.assertEqual(len(lines), MAX_TEXT_ROWS)
        self.assertEqual(omitted, 7)

    def test_no_more_marker_when_within_limit(self):
        many = [row(f"line {i}") for i in range(3)]
        _, omitted = render_rows(many)
        self.assertEqual(omitted, 0)

    def test_over_budget_is_reported_not_truncated(self):
        # 每行内容必须不同，否则会被 dedupe 合并，测不到预算提示
        long_rows = [row(f"seg{i}-" + "x" * 200) for i in range(30)]
        result = VisionResult(rows=long_rows, block_count=30, elapsed_ms=1.0,
                              level="accurate", languages=["en-US"])
        out = render_vision(result, app="X", window_title="w", display=(1, 1), budget=500)
        self.assertIn("超过预算", out)
        # 内容仍在，没有被砍掉
        self.assertEqual(out.count('"'), 60)

    def test_empty_text_row_skipped(self):
        lines, omitted = render_rows([row("   ")])
        self.assertEqual(lines, [])
        self.assertEqual(omitted, 0)


class ReaderIsAI(unittest.TestCase):
    """主读者是 AI：它要能从产物里直接看出「哪块可信」。"""

    def test_vision_only_is_marked_vision(self):
        out = render_vision(vision("自绘界面"), app="Warp", window_title="w", display=(1, 1))
        self.assertIn("src=vision", out)
        self.assertNotIn("src=both", out)

    def test_mode_is_exposed_so_ai_knows_precision(self):
        fast = render_vision(vision("a"), app="X", window_title="w", display=(1, 1), mode="fast")
        self.assertIn("mode=fast", fast)

class Dedupe(unittest.TestCase):
    """实测 Xcode 窗口里同一条命令重复 11 行，必须合并而不是全给。"""

    def test_identical_rows_collapse(self):
        rows = [row("cd /x &&"), row("cd /x &&"), row("真的不同")]
        lines, omitted = render_rows(rows)
        self.assertEqual(len(lines), 2)
        self.assertIn("cd /x &&", lines[0])
        self.assertEqual(omitted, 1)

    def test_omitted_counts_dedupe_and_overflow_together(self):
        rows = [row("dup")] * 5 + [row(f"u{i}") for i in range(MAX_TEXT_ROWS + 3)]
        lines, omitted = render_rows(rows)
        self.assertEqual(len(lines), MAX_TEXT_ROWS)
        # 5 个 dup 去重掉 4 个 → 44 个唯一；超上限 40 → 4 个。合计 8。
        self.assertEqual(omitted, 8)

    def test_whitespace_only_rows_dropped(self):
        lines, omitted = render_rows([row("   "), row("   "), row("有字")])
        self.assertEqual(len(lines), 1)
        self.assertEqual(omitted, 0)

    def test_dedupe_is_run_before_limit(self):
        # 10 个 same 去重掉 9 个 → 42 个唯一；超上限 40 → 2 个。合计 11。
        rows = [row("same")] * 10 + [row(f"u{i}") for i in range(41)]
        lines, omitted = render_rows(rows)
        self.assertEqual(len(lines), MAX_TEXT_ROWS)
        self.assertEqual(omitted, 9 + 2)

class LongRowSplitting(unittest.TestCase):
    """一行摊太多块时拆开，但保留同源关系（t7a / t7b）。"""

    def test_short_row_not_split(self):
        lines, _ = render_rows([row("a ¦ b")])
        self.assertEqual(lines, ['  t1 "a ¦ b"'])

    def test_long_row_splits_with_suffix(self):
        lines, _ = render_rows([row("a ¦ b ¦ c ¦ d ¦ e")])
        self.assertTrue(lines[0].startswith("  t1a"), lines)
        self.assertTrue(lines[1].startswith("  t1b"), lines)

    def test_split_preserves_all_text(self):
        text = " ¦ ".join(f"w{i}" for i in range(9))
        lines, _ = render_rows([row(text)])
        joined = " ".join(lines)
        for i in range(9):
            self.assertIn(f"w{i}", joined)

    def test_split_does_not_count_as_omitted(self):
        lines, omitted = render_rows([row("a ¦ b ¦ c ¦ d ¦ e")])
        self.assertEqual(omitted, 0)
        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main()
