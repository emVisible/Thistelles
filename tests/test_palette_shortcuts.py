"""聚合 input 的通用文本快捷键。

菜单栏应用没有「编辑」菜单，⌘← 这类组合键在普通应用里由菜单项接住；
这里必须自己派发。测试盯的是**光标真的动了**，不是「映射表里有这一项」。

⌥←/⌥→ 不走这里：它们在 StandardKeyBinding.dict 里，经
interpretKeyEvents 到 NSTextView。一并测掉，防止哪天被某条能力吞了。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _have_appkit() -> bool:
    try:
        import AppKit  # noqa: F401
        return True
    except ImportError:
        return False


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


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class InputShortcuts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _event(self, p, code, flags=0, chars="\uf702"):
        from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown,
            NSMakePoint(0, 0),
            flags,
            0,
            win.windowNumber() if win is not None else 0,
            None,
            chars,
            chars,
            False,
            code,
        )

    def _type(self, p, text):
        p.slip.setString_(text)
        storage = p.slip.textStorage()
        storage.setAttributes_range_(p._typing, (0, int(storage.length())))
        p.slip.setSelectedRange_((len(text), 0))

    def _press(self, p, code, flags=0, chars="\uf702"):
        from thistelles.keymap import KEY_BACKSPACE, KEY_FORWARD_DELETE

        if code in (KEY_BACKSPACE, KEY_FORWARD_DELETE):
            chars = "\x7f" if code == KEY_BACKSPACE else "\x08"
        return bool(p.slip.performKeyEquivalent_(self._event(p, code, flags, chars)))

    def test_cmd_left_goes_to_line_start(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import KEY_LEFT

        p = self._panel()
        self._type(p, "第一行\n第二行")
        p.slip.setSelectedRange_((6, 0))
        self.assertTrue(self._press(p, KEY_LEFT, NSEventModifierFlagCommand))
        self.assertEqual(p.slip.selectedRange()[0], 4)

    def test_cmd_right_goes_to_line_end(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import KEY_RIGHT

        p = self._panel()
        self._type(p, "第一行\n第二行")
        p.slip.setSelectedRange_((4, 0))
        self.assertTrue(self._press(p, KEY_RIGHT, NSEventModifierFlagCommand))
        self.assertEqual(p.slip.selectedRange()[0], len("第一行\n第二行"))

    def test_cmd_up_down_go_to_document_edges(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import KEY_DOWN, KEY_UP

        p = self._panel()
        self._type(p, "第一行\n第二行")
        p.slip.setSelectedRange_((5, 0))
        self.assertTrue(self._press(p, KEY_UP, NSEventModifierFlagCommand))
        self.assertEqual(p.slip.selectedRange()[0], 0)
        self.assertTrue(self._press(p, KEY_DOWN, NSEventModifierFlagCommand))
        self.assertEqual(p.slip.selectedRange()[0], len("第一行\n第二行"))

    def test_cmd_shift_left_selects_to_line_start(self):
        from AppKit import NSEventModifierFlagCommand, NSEventModifierFlagShift
        from thistelles.keymap import KEY_LEFT

        p = self._panel()
        self._type(p, "第一行\n第二行")
        p.slip.setSelectedRange_((6, 0))
        flags = NSEventModifierFlagCommand | NSEventModifierFlagShift
        self.assertTrue(self._press(p, KEY_LEFT, flags))
        span = p.slip.selectedRange()
        self.assertEqual((span[0], span[1]), (4, 2))

    def test_cmd_backspace_deletes_to_line_start(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import KEY_BACKSPACE

        p = self._panel()
        self._type(p, "第一行\n第二行")
        self.assertTrue(self._press(p, KEY_BACKSPACE, NSEventModifierFlagCommand))
        self.assertEqual(p._plain(), "第一行\n")

    def test_cmd_forward_delete_deletes_to_line_end(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import KEY_FORWARD_DELETE

        p = self._panel()
        self._type(p, "第一行\n第二行")
        p.slip.setSelectedRange_((4, 0))
        self.assertTrue(self._press(p, KEY_FORWARD_DELETE, NSEventModifierFlagCommand))
        self.assertEqual(p._plain(), "第一行\n")

    def test_option_left_moves_by_word(self):
        from AppKit import NSEventModifierFlagOption
        from thistelles.keymap import KEY_LEFT

        p = self._panel()
        self._type(p, "hello big world")
        p.slip.setSelectedRange_((16, 0))
        p.slip.keyDown_(self._event(p, KEY_LEFT, NSEventModifierFlagOption))
        self.assertEqual(p.slip.selectedRange()[0], 10, "⌥← 走的是系统的按词移动")
        p.slip.keyDown_(self._event(p, KEY_LEFT, NSEventModifierFlagOption))
        self.assertEqual(p.slip.selectedRange()[0], 6)

    def test_option_backspace_deletes_word_at_cursor(self):
        """⌥⌫ 在正文中间也要删**光标前**那个词，不是文末那一截。"""
        from AppKit import NSEventModifierFlagOption
        from thistelles.keymap import KEY_BACKSPACE

        p = self._panel()
        self._type(p, "hello big world")
        p.slip.setSelectedRange_((9, 0))
        p.slip.keyDown_(self._event(p, KEY_BACKSPACE, NSEventModifierFlagOption))
        self.assertEqual(p._plain(), "hello  world", "删掉的必须是光标前的 big")

    def test_option_backspace_at_end_still_works(self):
        from AppKit import NSEventModifierFlagOption
        from thistelles.keymap import KEY_BACKSPACE

        p = self._panel()
        self._type(p, "hello big")
        p.slip.keyDown_(self._event(p, KEY_BACKSPACE, NSEventModifierFlagOption))
        self.assertEqual(p._plain(), "hello ")

    def test_cmd_a_selects_all(self):
        from AppKit import NSEventModifierFlagCommand
        from thistelles.keymap import CHAR_TO_VK

        p = self._panel()
        self._type(p, "全选我")
        p.slip.setSelectedRange_((1, 0))
        self.assertTrue(self._press(p, CHAR_TO_VK["a"], NSEventModifierFlagCommand, "a"))
        span = p.slip.selectedRange()
        self.assertEqual((span[0], span[1]), (0, 3))


if __name__ == "__main__":
    unittest.main()
