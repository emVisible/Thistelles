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
    """面板必须真的用上 tok 的这两条能力。

    **这里测行为，不测源码文本。**

    原来这组测试是 `assertIn("tok.delete_span", src)` 这种写法，
    测的是「代码长得像什么」。重构把键位分发换成能力模型之后，
    功能原封不动地搬了过去，这几条却全挂了——因为字符串不在那了。
    反过来更危险：只要字符串还在，把逻辑改错也照样绿。

    现在两条都走真实面板：按 ⌥⌫ 看正文变没变，按 Tab 看接了几个字。
    """

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        cls.app = NSApplication.sharedApplication()
        cls.app.setActivationPolicy_(1)

    def _panel(self, text=""):
        import tempfile

        from thistelles import paths

        tmp = tempfile.mkdtemp()
        paths.set_root(tmp)
        self.addCleanup(lambda: paths.set_root(None))

        from thistelles.palette import Palette

        class _Host:
            _slip_open = False

            def config_get(self, key, default=None):
                from thistelles import config

                return config.DEFAULTS.get(key, default)

            def apply_config(self, *a, **k):
                pass

            def suspend_global_hotkeys(self):
                pass

            def resume_global_hotkeys(self):
                pass

            def version_string(self):
                return "test"

            def _tr(self, key):
                return str(key)

            def commit_palette(self, *a, **k):
                pass

            def commit_palette_rich(self, *a, **k):
                pass

        p = Palette.alloc().initWithApp_(_Host())
        p.show()

        def cleanup():
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        if text:
            p._set_text(text)
        return p

    def test_alt_backspace_deletes_a_segment(self):
        """⌥⌫ 按词/字删一段。"""
        from thistelles import tok

        p = self._panel("前一段")
        before = p._plain()
        want = tok.delete_span(before)
        self.assertGreater(want, 0, "测试前提：这段话应当能被删一段")
        p.handleKey_(_alt_backspace(p))
        self.assertEqual(p._plain(), before[: len(before) - want])

    def test_plain_backspace_is_not_intercepted(self):
        """普通退格必须交给 NSTextView，面板不能吃掉。

        否则光标位置与选区行为都会坏——这是实际踩过的坑。
        """
        p = self._panel("普通文字")
        handled = p.handleKey_(_plain_backspace(p))
        self.assertFalse(handled, "普通退格不该被面板拦下")
        self.assertEqual(p._plain(), "普通文字", "面板不该动正文")

    def test_tab_accepts_only_one_unit(self):
        """Tab 只接一段，不是整段。

        真出现过：把 `_set_text(full[:cut])` 写成 `_set_text(full)`，
        一次把整句补全全塞进去，Tab 就失去了「逐字接」的意义。
        """
        p = self._panel("明天")
        p._suffix = "下午三点开会"
        handled = p.handleKey_(_tab(p))
        self.assertTrue(handled)
        got = p._plain()
        self.assertTrue(got.startswith("明天"), f"原有正文被破坏：{got!r}")
        self.assertGreater(len(got), len("明天"), "Tab 应当接上一些内容")
        self.assertLess(
            len(got), len("明天") + len("下午三点开会"), f"Tab 接了整段而不是一段：{got!r}"
        )


def _event(panel, code, *, shift=False, alt=False, cmd=False):
    from AppKit import (
        NSEvent,
        NSEventModifierFlagOption,
        NSEventModifierFlagCommand,
        NSEventModifierFlagShift,
        NSEventTypeKeyDown,
        NSMakePoint,
    )

    flags = 0
    if shift:
        flags |= NSEventModifierFlagShift
    if alt:
        flags |= NSEventModifierFlagOption
    if cmd:
        flags |= NSEventModifierFlagCommand
    win = panel.window
    return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        NSEventTypeKeyDown,
        NSMakePoint(0, 0),
        flags,
        0,
        win.windowNumber() if win is not None else 0,
        None,
        "\x00",
        "\x00",
        False,
        code,
    )


def _alt_backspace(panel):
    return _event(panel, 51, alt=True)


def _plain_backspace(panel):
    return _event(panel, 51)


def _tab(panel):
    return _event(panel, 48)


if __name__ == "__main__":
    unittest.main()
