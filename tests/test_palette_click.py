"""鼠标点击定位。

真实事故：`_tag_at_event` 把
`characterIndexForPoint...` 的返回值当整数用，而 PyObjC 返回的是
`(index, fraction)` 元组。比较语句每次都抛 TypeError，异常穿过
mouseDown_ 之后整次点击被丢弃——点哪里光标都不动。

两条纪律：
1. 位置换算必须解包元组。
2. tag 命中检测失败时也要退回 super，不能连累最基本的点选。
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
class ClickPositions(unittest.TestCase):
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
        from Foundation import NSDate, NSRunLoop

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        # 等出现动画落定：窗口在动画中会移动，鼠标坐标是按最终位置算的。
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.3))
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _type(self, p, text):
        p.slip.setString_(text)
        storage = p.slip.textStorage()
        storage.setAttributes_range_(p._typing, (0, int(storage.length())))

    def _event_at_char(self, p, index, kind="down"):
        """在某个字符靠左处按下/抬起左键。"""
        from AppKit import NSEvent, NSEventTypeLeftMouseDown, NSEventTypeLeftMouseUp

        slip = p.slip
        layout = slip.layoutManager()
        container = slip.textContainer()
        origin = slip.textContainerOrigin()
        pad = float(container.lineFragmentPadding())
        glyph = layout.glyphIndexForCharacterAtIndex_(index)
        rect = layout.boundingRectForGlyphRange_inTextContainer_((glyph, 1), container)
        point = (
            origin.x + pad + rect.origin.x + 1,
            origin.y + rect.origin.y + rect.size.height / 2,
        )
        window_point = slip.convertPoint_toView_(point, None)
        type_ = NSEventTypeLeftMouseDown if kind == "down" else NSEventTypeLeftMouseUp
        return NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
            type_,
            window_point,
            0,
            0,
            p.window.windowNumber(),
            None,
            1,
            1,
            1.0 if kind == "down" else 0.0,
        )

    def _click(self, p, index):
        """完整的一次点击：先往队列里放抬起事件。

        NSTextView 的 mouseDown_ 会进入鼠标跟踪循环等抬起事件；
        测试里没有真实鼠标，不放一个进队列会永远等下去。
        """
        from AppKit import NSApplication

        NSApplication.sharedApplication().postEvent_atStart_(
            self._event_at_char(p, index, "up"), False
        )
        p.slip.mouseDown_(self._event_at_char(p, index, "down"))

    def test_click_moves_caret(self):
        p = self._panel()
        self._type(p, "hello world")
        p.slip.setSelectedRange_((0, 0))
        self._click(p, 5)
        span = p.slip.selectedRange()
        self.assertEqual(span[1], 0, "单击不该留下选区")
        self.assertIn(span[0], (5, 6), "点哪里光标就该到哪")

    def test_click_on_second_line_positions_caret(self):
        p = self._panel()
        self._type(p, "first line\nsecond line")
        p.slip.setSelectedRange_((0, 0))
        index = len("first line\n") + 3
        self._click(p, index)
        span = p.slip.selectedRange()
        self.assertEqual(span[1], 0)
        self.assertIn(span[0], (index, index + 1))

    def test_click_on_tag_opens_preview(self):
        """tag 上的点击仍是预览，不能因为修定位把它弄丢。"""
        from thistelles import snippets
        from thistelles.palette import SlipText

        snippets.save_snippet(";addr", "北京市朝阳区")
        p = self._panel()
        self._type(p, "地址 addr")
        storage = p.slip.textStorage()
        storage.addAttribute_value_range_(SlipText.TT_TAG, True, (3, 4))
        storage.addAttribute_value_range_(SlipText.TT_TAG_NAME, ";addr", (3, 4))
        p.slip.mouseDown_(self._event_at_char(p, 4))
        self.assertIsNotNone(p._tag_preview, "点 tag 必须弹出片段原文")
        p.close_tag_preview()

    def test_tag_lookup_failure_still_moves_caret(self):
        """命中检测炸了也必须退回 super：定位比预览重要。"""
        p = self._panel()
        self._type(p, "hello world")

        def boom(_event):
            raise RuntimeError("boom")

        p.slip._tag_at_event = boom
        p.slip.setSelectedRange_((0, 0))
        self._click(p, 5)
        span = p.slip.selectedRange()
        self.assertEqual(span[1], 0)
        self.assertIn(span[0], (5, 6), "预览失败不能连累光标定位")


if __name__ == "__main__":
    unittest.main()
