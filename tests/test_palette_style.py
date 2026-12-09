"""聚合 input 的排版：Markdown 层级、图片尺寸、三类标记的视觉区分、主题覆盖。

这里测的是「属性真的落到文字上」：字体、颜色、段落、底色。
扫描逻辑本身在 test_style.py 里用纯字符串测。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import config as cfg  # noqa: E402


def _have_appkit() -> bool:
    try:
        import AppKit  # noqa: F401
        return True
    except ImportError:
        return False


def _png(w=1000, h=200):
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

    def __init__(self, style_override=None):
        self._style_override = style_override

    def config_get(self, key, default=None):
        if key == "palette_style" and self._style_override is not None:
            return self._style_override
        return cfg.DEFAULTS.get(key, default)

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
class PaletteStyle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def _panel(self, host=None):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(host or _Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _put(self, p, text):
        p._mute = True
        try:
            p.slip.setString_(text)
        finally:
            p._mute = False
        p._restyle()
        return p.slip.textStorage()

    def _attrs(self, storage, index):
        attrs, _ = storage.attributesAtIndex_effectiveRange_(index, None)
        return attrs

    def test_plain_text_uses_theme_font_size(self):
        p = self._panel()
        storage = self._put(p, "普通一句话")
        font = self._attrs(storage, 0)["NSFont"]
        self.assertAlmostEqual(font.pointSize(), p._theme["font_size"], delta=0.5)

    def test_heading_is_bigger_and_bold(self):
        from AppKit import NSBoldFontMask

        p = self._panel()
        storage = self._put(p, "# 标题")
        attrs = self._attrs(storage, 2)
        font = attrs["NSFont"]
        self.assertGreater(font.pointSize(), p._theme["font_size"])
        self.assertTrue(font.fontDescriptor().symbolicTraits() & NSBoldFontMask)
        style = attrs["NSParagraphStyle"]
        self.assertGreater(style.paragraphSpacing(), 0, "标题后面要有段间距")

    def test_bold_span_is_bold(self):
        from AppKit import NSBoldFontMask

        p = self._panel()
        storage = self._put(p, "前 **粗体** 后")
        font = self._attrs(storage, 4)["NSFont"]
        self.assertTrue(font.fontDescriptor().symbolicTraits() & NSBoldFontMask)

    def test_inline_code_has_background(self):
        p = self._panel()
        storage = self._put(p, "看 `code` 这段")
        attrs = self._attrs(storage, 3)
        self.assertIsNotNone(attrs.get("NSBackgroundColor"))
        self.assertTrue(attrs["NSFont"].isFixedPitch())

    def test_italic_uses_obliqueness(self):
        """中文没有斜体字形，靠 NSObliqueness 合成倾斜。"""
        p = self._panel()
        storage = self._put(p, "前 *斜体* 后")
        attrs = self._attrs(storage, 3)
        self.assertGreater(float(attrs.get("NSObliqueness", 0)), 0)

    def test_code_fence_is_monospace(self):
        p = self._panel()
        storage = self._put(p, "```\nx = 1\n```")
        font = self._attrs(storage, 5)["NSFont"]
        self.assertTrue(font.isFixedPitch())

    def test_link_uses_accent_color(self):
        p = self._panel()
        storage = self._put(p, "见 [文档](https://x)")
        color = self._attrs(storage, 3)["NSColor"]
        self.assertTrue(color.isEqual_(p._accent))

    def test_quote_and_list_are_indented(self):
        p = self._panel()
        storage = self._put(p, "> 引用\n- 列表")
        quote = self._attrs(storage, 2)["NSParagraphStyle"]
        item = self._attrs(storage, 7)["NSParagraphStyle"]
        self.assertGreater(quote.headIndent(), 0)
        self.assertGreater(item.headIndent(), 0)
        self.assertTrue(self._attrs(storage, 2)["NSColor"].isEqual_(p._quote_color))

    def test_image_is_capped_by_theme(self):
        p = self._panel()
        p._insert_image(_png())
        image = p._images[0]["attachment"].image()
        size = image.size()
        self.assertLessEqual(size.width, p._theme["image_max_width"] + 0.5)
        self.assertLessEqual(size.height, p._theme["image_max_height"] + 0.5)
        self.assertGreater(size.width, 100, "不该缩成看不见的小点")

    def test_tag_and_skeleton_have_their_own_colors(self):
        from thistelles.palette import SlipText

        p = self._panel()
        p._mute = True
        try:
            p.slip.setString_("片段模板")
        finally:
            p._mute = False
        storage = p.slip.textStorage()
        storage.addAttribute_value_range_(SlipText.TT_TAG, True, (0, 1))
        storage.addAttribute_value_range_(SlipText.TT_SKELETON, True, (2, 2))
        p._restyle()
        tag_color = self._attrs(storage, 0)["NSColor"]
        skeleton_color = self._attrs(storage, 2)["NSColor"]
        self.assertTrue(tag_color.isEqual_(p._tag_text_color))
        self.assertTrue(skeleton_color.isEqual_(p._skeleton_color))
        self.assertFalse(tag_color.isEqual_(p._ink))
        self.assertFalse(skeleton_color.isEqual_(p._ink))

    def test_theme_override_changes_metrics(self):
        p = self._panel(_Host({"font_size": 21, "paragraph_gap": 14}))
        self.assertAlmostEqual(p._typing["NSFont"].pointSize(), 21, delta=0.5)
        storage = self._put(p, "# 标题")
        style = self._attrs(storage, 2)["NSParagraphStyle"]
        self.assertGreater(style.paragraphSpacing(), 4)

    def test_broken_style_config_does_not_break_panel(self):
        from thistelles import style as style_mod

        p = self._panel(_Host({"font_size": "huge", "nope": 1}))
        self.assertAlmostEqual(
            p._typing["NSFont"].pointSize(),
            style_mod.DEFAULT_THEME["font_size"],
            delta=0.5,
        )


if __name__ == "__main__":
    unittest.main()
