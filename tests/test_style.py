"""Markdown 扫描：纯字符串逻辑，不碰 AppKit。

panel 里看到的排版都是这里的结果，所以位置与优先级必须钉死：
块级（标题/引用/列表/代码块）与行内（粗体/斜体/行内代码/链接）是
两层属性，可以叠加；行内代码与代码块内部不再解析别的记号。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import style  # noqa: E402


class ThemeFromConfig(unittest.TestCase):
    def _theme(self, raw):
        return style.theme_from_config(
            lambda key, default=None: raw if key == "palette_style" else default
        )

    def test_defaults_without_override(self):
        theme = self._theme(None)
        self.assertEqual(theme["font_size"], style.DEFAULT_THEME["font_size"])

    def test_override_known_keys(self):
        theme = self._theme({"font_size": 18, "image_max_width": 300})
        self.assertEqual(theme["font_size"], 18.0)
        self.assertEqual(theme["image_max_width"], 300.0)

    def test_unknown_and_wrong_types_ignored(self):
        theme = self._theme({"nope": 1, "font_size": "big", "text_color": 5})
        self.assertEqual(theme["font_size"], style.DEFAULT_THEME["font_size"])
        self.assertEqual(theme["text_color"], style.DEFAULT_THEME["text_color"])

    def test_non_positive_sizes_rejected(self):
        theme = self._theme({"font_size": 0, "image_max_width": -5})
        self.assertEqual(theme["font_size"], style.DEFAULT_THEME["font_size"])
        self.assertEqual(theme["image_max_width"], style.DEFAULT_THEME["image_max_width"])

    def test_garbage_config_value(self):
        theme = style.theme_from_config(lambda key, default=None: "not a dict")
        self.assertEqual(theme["font_size"], style.DEFAULT_THEME["font_size"])


class Blocks(unittest.TestCase):
    def test_plain_text_has_no_blocks(self):
        blocks, spans = style.scan("普通一句话，没有任何记号。")
        self.assertEqual(blocks, [])
        self.assertEqual(spans, [])

    def test_headings(self):
        text = "# 一级\n### 三级\n#标签不是标题"
        blocks, _ = style.scan(text)
        self.assertEqual(
            [(b.kind, b.level) for b in blocks],
            [(style.HEADING, 1), (style.HEADING, 3)],
        )

    def test_quote(self):
        blocks, _ = style.scan("> 引用一句\n> 再一句")
        self.assertTrue(all(b.kind == style.QUOTE for b in blocks))
        self.assertEqual(len(blocks), 2)

    def test_lists(self):
        blocks, _ = style.scan("- 一\n* 二\n1. 三\n2) 四")
        self.assertEqual([b.kind for b in blocks], [style.LIST] * 4)

    def test_code_fence_swallows_inner_markup(self):
        text = "```\n**这不是粗体**\n```\n普通"
        blocks, spans = style.scan(text)
        kinds = [b.kind for b in blocks]
        self.assertEqual(kinds.count(style.CODE_BLOCK), 3, "两个围栏 + 中间一行")
        self.assertFalse([s for s in spans if s.kind == style.BOLD], "代码块里的星号就是星号")

    def test_block_offsets_are_absolute(self):
        text = "第一行\n## 标题"
        blocks, _ = style.scan(text)
        self.assertEqual(blocks[0].start, 4)
        self.assertEqual(text[blocks[0].start : blocks[0].end], "## 标题")


class Inline(unittest.TestCase):
    def _kinds(self, text):
        _blocks, spans = style.scan(text)
        return [(text[s.start : s.end], s.kind) for s in spans]

    def test_bold(self):
        self.assertEqual(self._kinds("前 **粗体** 后"), [("粗体", style.BOLD)])

    def test_italic(self):
        self.assertEqual(self._kinds("前 *斜体* 后"), [("斜体", style.ITALIC)])

    def test_inline_code(self):
        self.assertEqual(self._kinds("前 `code` 后"), [("code", style.INLINE_CODE)])

    def test_link_text_and_url(self):
        got = self._kinds("见 [文档](https://example.com)")
        self.assertIn(("文档", style.LINK), got)
        self.assertIn(("https://example.com", style.LINK_URL), got)

    def test_inline_code_protects_stars(self):
        got = self._kinds("`**不粗**`")
        self.assertEqual(got, [("**不粗**", style.INLINE_CODE)])

    def test_mixed_bold_and_link(self):
        got = self._kinds("**看 [文档](u)**")
        kinds = [kind for _text, kind in got]
        self.assertIn(style.BOLD, kinds)
        self.assertIn(style.LINK, kinds)

    def test_underscore_inside_word_is_not_italic(self):
        self.assertEqual(self._kinds("foo_bar_baz"), [])

    def test_heading_can_hold_bold(self):
        _blocks, spans = style.scan("## 有 **粗体** 的标题")
        self.assertIn(style.BOLD, [s.kind for s in spans])


if __name__ == "__main__":
    unittest.main()
