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
        self.sent_pngs = []
        self.sent_pid = None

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

    def commit_palette_rich(self, text, rtfd, target, pngs=None, pid=0):
        self.sent_rich = (text, rtfd)
        self.sent_pngs = list(pngs or [])
        self.sent_pid = pid


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class PaletteImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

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
        text, rtfd = host.sent_rich
        self.assertIn("说明", text)
        self.assertTrue(rtfd and len(rtfd) > 100, "必须导出富文本数据")

    def test_rich_send_carries_flat_rtfd_and_png(self):
        """导出的必须是扁平 RTFD，并带一份 PNG。

        `RTFDFromRange:` 对有附件的文本返回的是 RTFD 包（rtfd\\0...），
        早先被当成 `public.rtf` 写进剪贴板，图贴不出来。
        """
        p, host = self._panel()
        p._insert_image(_png())
        p._shut_down = lambda restore: None
        p.send()
        _text, rtfd = host.sent_rich
        self.assertTrue(rtfd.startswith(b"rtfd"), "必须是扁平 RTFD")
        self.assertTrue(host.sent_pngs, "必须同时写一份 public.png")
        self.assertTrue(host.sent_pngs[0].startswith(b"\x89PNG"))

    def test_send_passes_target_pid_not_bundle_id(self):
        """target 是 (bundle id, 名字)，pid 必须单独传。

        早先 `commit_palette_rich` 写 `int(target[0])`，bundle id 转整数
        抛 ValueError，粘贴整段被吞——「图片送不出去」就是这么来的。
        """
        p, host = self._panel()
        p._insert_image(_png())
        p._target_pid = 4321
        p._shut_down = lambda restore: None
        p.send()
        self.assertEqual(host.sent_pid, 4321)

    def test_image_only_send_has_no_placeholder_char(self):
        """纯文本那份不能带附件占位符 U+FFFC。"""
        p, host = self._panel()
        p._insert_image(_png())
        p._shut_down = lambda restore: None
        p.send()
        text, _rtfd = host.sent_rich
        self.assertNotIn("\ufffc", text)
        self.assertEqual(text, "")

    def test_export_drops_dark_theme_colors(self):
        """导出的富文本不能带着深色主题的浅色字。

        面板是深色底，正文是浅灰。原样导出再粘到白底应用里，
        字几乎看不见。导出副本要摘掉字体/颜色/底色，只留文字与图片。
        """
        p, host = self._panel()
        p._insert_image(_png())
        p._insert_text("说明")
        p._shut_down = lambda restore: None
        p.send()
        _text, rtfd = host.sent_rich
        self.assertNotIn(b"\\red237\\green237\\blue239", rtfd, "不应导出面板的浅色字")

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

    # ── 右键菜单与自动消失 ──────────────────────────────────

    def _sender(self, index):
        class Sender:
            def tag(self):
                return index

        return Sender()

    def test_image_menu_has_copy_and_delete(self):
        p, _ = self._panel()
        p._insert_image(_png())
        menu = p._build_image_menu(0)
        titles = [item.title() for item in menu.itemArray()]
        self.assertEqual(titles, ["palette_image_copy", "palette_image_delete"])
        actions = [str(item.action()) for item in menu.itemArray()]
        self.assertEqual(actions, ["copyImage:", "deleteImage:"])

    def test_copy_image_writes_png(self):
        from unittest import mock

        from thistelles import palette as palette_mod

        p, _ = self._panel()
        p._insert_image(_png())
        writes = []
        with mock.patch.object(
            palette_mod, "_write_image_png",
            side_effect=lambda data: writes.append(data) or True,
        ):
            p.copyImage_(self._sender(0))
        self.assertEqual(len(writes), 1)
        self.assertTrue(writes[0].startswith(b"\x89PNG"))
        self.assertEqual(p._hint, "palette_image_copied")

    def test_delete_image_removes_it(self):
        p, _ = self._panel()
        p._insert_image(_png())
        self.assertEqual(p.attachment_count(), 1)
        p.deleteImage_(self._sender(0))
        self.assertEqual(p.attachment_count(), 0)
        self.assertEqual(p._hint, "palette_image_deleted")

    def test_fresh_image_survives_expiry(self):
        p, _ = self._panel()
        p._insert_image(_png())
        self.assertEqual(p.expire_images(), 0)
        self.assertEqual(p.attachment_count(), 1)

    def test_old_image_disappears(self):
        p, _ = self._panel()
        p._insert_image(_png())
        p._images[-1]["added"] -= 61
        self.assertEqual(p.expire_images(), 1)
        self.assertEqual(p.attachment_count(), 0, "过期的图必须真的从正文里删掉")
        self.assertEqual(p._hint, "palette_image_expired")

    def test_ttl_zero_keeps_images(self):
        p, _ = self._panel()
        p._insert_image(_png())
        p._images[-1]["added"] -= 10000
        p.image_ttl_seconds = lambda: 0
        self.assertEqual(p.expire_images(), 0)
        self.assertEqual(p.attachment_count(), 1)

    def test_expiry_removes_only_the_old_image(self):
        p, _ = self._panel()
        p._insert_image(_png())
        p._insert_image(_png(color=(0.2, 0.7, 0.9)))
        p._images[0]["added"] -= 61
        self.assertEqual(p.expire_images(), 1)
        self.assertEqual(p.attachment_count(), 1)

    def test_right_click_finds_image_under_pointer(self):
        from AppKit import NSEvent, NSEventTypeRightMouseDown

        p, _ = self._panel()
        p._insert_image(_png())
        slip = p.slip
        layout = slip.layoutManager()
        container = slip.textContainer()
        origin = slip.textContainerOrigin()
        pad = float(container.lineFragmentPadding())
        glyph = layout.glyphIndexForCharacterAtIndex_(0)
        rect = layout.boundingRectForGlyphRange_inTextContainer_((glyph, 1), container)
        point = (
            origin.x + pad + rect.origin.x + 2,
            origin.y + rect.origin.y + rect.size.height / 2,
        )
        window_point = slip.convertPoint_toView_(point, None)
        event = NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
            NSEventTypeRightMouseDown,
            window_point,
            0,
            0,
            p.window.windowNumber(),
            None,
            1,
            1,
            1.0,
        )
        hit = slip._attachment_at_event(event)
        self.assertIsNotNone(hit, "右键点在图上必须认出这张图")
        self.assertIs(hit, p._images[0]["attachment"])
