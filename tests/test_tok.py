"""按词/字边界删除与逐段接受补全。

为什么不用 BPE 分词器：中文无空格，BPE 会把一个词切成 1-3 个 token，
删一次留半截字；英文 BPE 会把 running 切成 run+ning，删一半得到 run。
判据是「删完剩下的是不是一个人会写出来的东西」。
"""

import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import tok  # noqa: E402


class DeleteSpan(unittest.TestCase):
    def assertDeletes(self, text, want_span, want_rest):
        got = tok.delete_span(text)
        self.assertEqual(got, want_span, f"{text!r} 应删 {want_span} 个字符")
        self.assertEqual(text[: len(text) - got], want_rest)

    def test_empty_and_blank(self):
        self.assertEqual(tok.delete_span(""), 0)
        self.assertDeletes("  ", 2, "")

    def test_cjk_deletes_one_char(self):
        # 中文按字：一次一个字，不留半个 token
        self.assertDeletes("你好世界", 1, "你好世")
        self.assertDeletes("日本語です", 1, "日本語で")
        self.assertDeletes("한글이", 1, "한글")

    def test_english_deletes_one_word(self):
        self.assertDeletes("hello world", 5, "hello ")
        self.assertDeletes("one two three", 5, "one two ")

    def test_trailing_space(self):
        self.assertDeletes("hello ", 1, "hello")
        self.assertDeletes("hello  ", 2, "hello")

    def test_identifier_is_one_unit(self):
        self.assertDeletes("foo_bar", 7, "")
        self.assertDeletes("my-var", 6, "")

    def test_operators_are_separate(self):
        self.assertDeletes("a+b", 1, "a+")
        self.assertDeletes("x = 1", 1, "x = ")

    def test_dotted_deletes_extension(self):
        # 点不是词字符，所以先删扩展名——这符合直觉
        self.assertDeletes("test.py", 2, "test.")

    def test_cursor_argument_limits_scope(self):
        # 只处理末尾；给 cursor 时按前缀算
        self.assertEqual(tok.delete_span("hello world", 5), 5)


class NextUnit(unittest.TestCase):
    def test_walks_one_unit_at_a_time(self):
        text = "hello world"
        self.assertEqual(tok.next_unit(text, 0), 5)
        self.assertEqual(tok.next_unit(text, 5), 6)
        self.assertEqual(tok.next_unit(text, 6), 11)

    def test_cjk_one_char(self):
        self.assertEqual(tok.next_unit("你好世界", 0), 1)
        self.assertEqual(tok.next_unit("你好世界", 1), 2)

    def test_at_end_returns_end(self):
        self.assertEqual(tok.next_unit("abc", 3), 3)
        self.assertEqual(tok.next_unit("", 0), 0)

    def test_leading_space_is_its_own_unit(self):
        self.assertEqual(tok.next_unit("  word", 0), 2)


class WiredIntoPalette(unittest.TestCase):
    """面板必须真的用上这两条；不接线等于没写。"""

    def setUp(self):
        self.src = (ROOT / "thistelles" / "palette.py").read_text(encoding="utf-8")

    def test_alt_delete_uses_delete_span(self):
        self.assertIn("tok.delete_span", self.src)
        self.assertIn("_DELETE", self.src)

    def test_tab_uses_next_unit(self):
        self.assertIn("tok.next_unit", self.src)

    def test_tab_actually_advances_one_unit(self):
        # 只检查 `tok.next_unit` 出现在源码里是不够的：把
        # `_set_text(full[:cut])` 换成 `_set_text(full)` 后那种断言照样绿。
        # 必须验证 next_unit 的返回值**被用于切片**。
        import ast

        tree = ast.parse(self.src)
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "handleKey_"
        )
        # 找形如 full[:cut] 的下标表达式
        slices = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Slice)
        ]
        self.assertTrue(slices, "Tab 必须用切片只接一段，而不是整段 set_text")
        # 且必须存在一个「只接受前 cut 个字符」的切片（上界是变量，下界为空）
        one_unit = [
            n for n in slices
            if n.slice.lower is None and n.slice.upper is not None
            and isinstance(n.slice.upper, ast.Name)
        ]
        self.assertTrue(
            one_unit,
            f"Tab 应只接一段（形如 full[:cut]），实际切片: "
            f"{[ast.unparse(n.slice) for n in slices]}",
        )

    def test_plain_backspace_is_not_intercepted(self):
        # 普通退格必须交回 NSTextView，否则光标位置/选区行为会坏
        body = self.src[self.src.index("if code in _DELETE and not cmd:"):]
        body = body[: body.index("return False  # 普通退格")]
        self.assertIn("if alt:", body)
        self.assertIn("return False", body)


if __name__ == "__main__":
    unittest.main()
