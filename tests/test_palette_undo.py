"""聚合 input 的撤销重做。

三条要锁住的行为：

1. **⌘Z / ⇧⌘Z 真的走到 NSTextView 的撤销栈**。根因是
   `shouldChangeTextInRange_replacementString_` 只做骨架守卫、
   没有调 super，而撤销正是在那里登记的——所以以前按了没反应。
2. **按词分组**：连续输入不并成一步，空格之后断开。
3. **程序化编辑各成一步**：片段展开、插图、替换全文都不能和前面的
   键入粘成同一笔，否则 ⌘Z 会一口气退太远。
"""

import tempfile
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


def _png(w=40, h=30):
    import Quartz
    from Foundation import NSMutableData

    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, space, 2)
    Quartz.CGContextSetRGBFillColor(ctx, 0.9, 0.3, 0.2, 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
    img = Quartz.CGBitmapContextCreateImage(ctx)
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, img, None)
    Quartz.CGImageDestinationFinalize(dest)
    return bytes(data)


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


def _settle(seconds=0.02):
    """把 run loop 转一小会儿。

    撤销分组是「按事件分组」的：同一轮 run loop 里的操作会并进一组。
    测试里不转 run loop 的话，程序化编辑永远和前面的键入合成一笔，
    测出来的不是真实使用时的分组。
    """
    from Foundation import NSDate, NSRunLoop

    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class UndoRedo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _key(self, p, code, flags=0):
        from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown,
            NSMakePoint(0, 0),
            flags,
            0,
            win.windowNumber() if win is not None else 0,
            None,
            "z",
            "z",
            False,
            code,
        )

    def _cmd_z(self, p, shift=False):
        from AppKit import NSEventModifierFlagCommand, NSEventModifierFlagShift
        from thistelles.keymap import CHAR_TO_VK

        flags = NSEventModifierFlagCommand
        if shift:
            flags |= NSEventModifierFlagShift
        event = self._key(p, CHAR_TO_VK["z"], flags)
        return bool(p.slip.performKeyEquivalent_(event))

    def _type(self, p, text):
        for ch in text:
            p.slip.insertText_(ch)
            _settle()
        _settle(0.1)

    def test_cmd_z_undoes_typing(self):
        p = self._panel()
        self._type(p, "你好世界")
        self.assertEqual(p._plain(), "你好世界")
        self.assertTrue(self._cmd_z(p), "⌘Z 必须被面板认领")
        self.assertEqual(p._plain(), "")
        self.assertTrue(self._cmd_z(p, shift=True), "⇧⌘Z 必须被面板认领")
        self.assertEqual(p._plain(), "你好世界")

    def test_undo_breaks_at_word_boundary(self):
        """一段连续输入不并成一笔：空格之后分成新的撤销步。"""
        p = self._panel()
        self._type(p, "hello world")
        self._cmd_z(p)
        self.assertEqual(p._plain(), "hello ", "退一步只该退一个词")
        self._cmd_z(p)
        self.assertEqual(p._plain(), "")

    def test_programmatic_replacement_is_its_own_step(self):
        p = self._panel()
        self._type(p, "abc")
        p._set_text("xyz")
        _settle()
        self._cmd_z(p)
        self.assertEqual(p._plain(), "abc", "替换全文不该和键入粘成一步")

    def test_inserted_image_can_be_undone(self):
        p = self._panel()
        self.assertTrue(p._insert_image(_png()))
        _settle()
        self.assertEqual(p.attachment_count(), 1)
        self._cmd_z(p)
        self.assertEqual(p.attachment_count(), 0, "⌘Z 要能撤掉刚插进去的图")

    def test_snippet_expansion_can_be_undone(self):
        from thistelles import snippets

        snippets.save_snippet(";addr", "北京市朝阳区")
        p = self._panel()
        self._type(p, ";ad")
        p._refresh_rows()
        self.assertTrue(p._rows, "打出 ; 后必须有片段候选")
        p._pick = 0
        p._take_pick()
        _settle()
        self.assertIn("北京市朝阳区", p._plain())
        self._cmd_z(p)
        self.assertEqual(p._plain(), ";ad", "⌘Z 要把查询词还回来")

    def test_send_drops_the_undo_stack(self):
        """送出后重开，⌘Z 不能把刚送出去的话倒回输入框。"""
        p = self._panel()
        p._shut_down = lambda restore: None
        self._type(p, "发出去的话")
        p.send()
        _settle()
        self.assertEqual(p._plain(), "")
        self._cmd_z(p)
        self.assertEqual(p._plain(), "", "送出后的撤销栈必须清空")

    def test_manually_deleted_image_can_be_undone(self):
        class Sender:
            def tag(self):
                return 0

        p = self._panel()
        p._insert_image(_png())
        _settle()
        p.deleteImage_(Sender())
        _settle()
        self.assertEqual(p.attachment_count(), 0)
        p.slip.undoManager().undo()
        _settle()
        self.assertEqual(p.attachment_count(), 1, "右键删除是人的动作，必须能撤销")

    def test_auto_expiry_can_be_undone(self):
        """超时清理走的是普通可撤销编辑。

        不能绕过撤销登记：撤销栈里已有按旧位置记账的记录，
        绕过之后下一次 ⌘Z 会改到已经变短的正文上（实测抛 NSRangeException）。
        拿回来的图算重新计时。
        """
        p = self._panel()
        p._insert_image(_png())
        _settle()
        p._images[-1]["added"] -= 61
        self.assertEqual(p.expire_images(), 1)
        _settle()
        p.slip.undoManager().undo()
        _settle()
        self.assertEqual(p.attachment_count(), 1, "⌘Z 要能把刚过期的图拿回来")


if __name__ == "__main__":
    unittest.main()
