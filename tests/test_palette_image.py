"""聚合 input 里的图片：插入、保留、送出。

三个曾经踩过的坑：
1. `_set_text` 用 `setString_` 整体重写，会把附件压成占位符 → 图没了。
2. `send()` 只取纯文本 → 带图送出会丢图。
3. `attachment_count` 把 PyObjC 的 (value, range) 元组当成单值 → 永远数不到。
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


def _png(w=40, h=30, color=(0.9, 0.3, 0.2)):
    import Quartz
    from Foundation import NSMutableData

    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, space, 2)
    Quartz.CGContextSetRGBFillColor(ctx, color[0], color[1], color[2], 1)
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
    img = Quartz.CGBitmapContextCreateImage(ctx)
    data = NSMutableData.data()
    dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, img, None)
    Quartz.CGImageDestinationFinalize(dest)
    return bytes(data)


class _Host:
    def __init__(self):
        self.sent_plain = None
        self.sent_rich = None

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

    _slip_open = False

    def commit_palette(self, text, target):
        self.sent_plain = text

    def commit_palette_rich(self, text, rtf, target):
        self.sent_rich = (text, rtf)


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class PaletteImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        cls.app = NSApplication.sharedApplication()
        cls.app.setActivationPolicy_(1)

    def _panel(self):
        from thistelles.palette import Palette

        host = _Host()
        p = Palette.alloc().initWithApp_(host)
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p, host

    def test_insert_one_image(self):
        p, _ = self._panel()
        self.assertEqual(p.attachment_count(), 0)
        self.assertTrue(p._insert_image(_png()))
        self.assertEqual(p.attachment_count(), 1)

    def test_insert_two_images(self):
        p, _ = self._panel()
        p._insert_image(_png())
        p._insert_image(_png(color=(0.2, 0.7, 0.9)))
        self.assertEqual(p.attachment_count(), 2)

    def test_text_after_image_keeps_image(self):
        """这是真实 bug：_set_text 整体重写会把图冲掉。"""
        p, _ = self._panel()
        p._insert_image(_png())
        p._insert_text("补充说明")
        self.assertEqual(p.attachment_count(), 1, "插图后再打字，图不能丢")
        self.assertIn("补充说明", p._plain())

    def test_plain_text_still_works(self):
        p, _ = self._panel()
        p._insert_text("只有文字")
        self.assertEqual(p.attachment_count(), 0)
        self.assertIn("只有文字", p._plain())

    def test_send_with_image_goes_rich_path(self):
        p, host = self._panel()
        p._insert_image(_png())
        p._insert_text("说明")
        # 送出会关窗口，这里拦住，只看走了哪条路
        p._shut_down = lambda restore: None
        p.send()
        self.assertIsNone(host.sent_plain, "有图时必须走富文本路径")
        self.assertIsNotNone(host.sent_rich)
        text, rtf = host.sent_rich
        self.assertIn("说明", text)
        self.assertTrue(rtf and len(rtf) > 100)

    def test_send_text_only_stays_plain(self):
        p, host = self._panel()
        p._insert_text("纯文字")
        p._shut_down = lambda restore: None
        p.send()
        self.assertEqual(host.sent_plain, "纯文字")
        self.assertIsNone(host.sent_rich)

    def test_image_only_can_be_sent(self):
        """一张截图本身就是内容，不该因为没有文字就送不出去。"""
        p, host = self._panel()
        p._insert_image(_png())
        p._shut_down = lambda restore: None
        p.send()
        self.assertIsNotNone(host.sent_rich, "只有图也必须能送出")

    def test_hide_for_capture_does_not_close(self):
        """截图时藏面板，但不能真的关掉——关掉会把焦点还给别的应用，
        截图就没处可放了。"""
        p, _ = self._panel()
        self.assertTrue(p.is_open())
        self.assertTrue(p.window.isVisible())

        p.hide_for_capture()
        self.assertTrue(p.is_open(), "临时藏不等于关闭")
        self.assertFalse(p.window.isVisible(), "藏起来时不该还看得见")

        p.restore_after_capture()
        self.assertTrue(p.window.isVisible(), "框选完必须回来")

    def test_restore_when_never_opened_is_noop(self):
        p, _ = self._panel()
        p.hide_for_capture()
        p.restore_after_capture()
        # 状态自洽即可，不崩就是对的
        self.assertTrue(p.is_open())
