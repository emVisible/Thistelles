"""片段的新触发与 tag 形态。

两个曾经的 bug，都用测试锁住：

1. **范围语义错配**：`_query_range` 曾返回 `(start, end)`，但 NSTextView 的
   API 要的是 `NSRange(location, length)`。`(4, 7)` 会被当成「从 4 起删 7 个」，
   于是插入片段时把后面的正文一起吃掉。两个都是整数，代码上看不出错。
2. **整段替换**：旧实现用 `rng = (0, n)` 清空全文再写，插入后原有内容全丢。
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
class SnippetTrigger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        cls.app = NSApplication.sharedApplication()
        cls.app.setActivationPolicy_(1)

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import snippets

        snippets.save_snippet(";addr", "北京市朝阳区")
        snippets.save_snippet(";sig", "此致")

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _type(self, p, text, cursor):
        """模拟人打字的结果：全文与光标位置都设好。"""
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((cursor, 0))

    def test_query_found_anywhere_not_just_at_end(self):
        p = self._panel()
        self._type(p, "前半段 ;ad 后半段", 7)
        got = p._snippet_query_range()
        self.assertIsNotNone(got)
        self.assertEqual(got[1], "ad")

    def test_query_range_is_location_length_not_start_end(self):
        """这条锁住那个整数错配：(4,3) 是「从 4 删 3 个」，不是「4 到 3」。"""
        p = self._panel()
        self._type(p, "前半段 ;ad 后半段", 7)
        span = p._query_range()
        self.assertEqual(span, (4, 3), "必须是 (location, length)")
        text = p._plain()
        self.assertEqual(text[span[0] : span[0] + span[1]], ";ad")

    def test_no_query_without_semicolon(self):
        p = self._panel()
        self._type(p, "普通文字", 4)
        self.assertIsNone(p._snippet_query_range())

    def test_no_query_across_whitespace(self):
        p = self._panel()
        self._type(p, ";ad 后面", 7)
        # 光标在「后面」之后，中间隔着空白，不该匹配到前面的 ;ad
        self.assertIsNone(p._snippet_query_range())

    def test_rows_only_show_when_query_present(self):
        p = self._panel()
        self._type(p, "随便打点字", 5)
        p._refresh_rows()
        snippets_rows = [r for r in p._rows if r.get("kind") == "snippet"]
        self.assertEqual(snippets_rows, [], "没有 ; 查询时不该弹片段")

    def test_rows_appear_with_query(self):
        p = self._panel()
        self._type(p, ";ad", 3)
        p._refresh_rows()
        snippets_rows = [r for r in p._rows if r.get("kind") == "snippet"]
        self.assertTrue(snippets_rows)
        self.assertEqual(snippets_rows[0]["token"], ";addr")


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SnippetAsTag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        cls.app = NSApplication.sharedApplication()
        cls.app.setActivationPolicy_(1)

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import snippets

        snippets.save_snippet(";addr", "北京市朝阳区")

    def _panel_with(self, text, cursor):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((cursor, 0))
        return p

    def test_insert_keeps_surrounding_text(self):
        """旧实现会清空全文；这条锁住「只替换查询词」。"""
        p = self._panel_with("前半段 ;ad 后半段", 7)
        p._refresh_rows()
        p._pick = 0
        p._take_pick()
        text = p._plain()
        self.assertIn("前半段", text)
        self.assertIn("后半段", text)
        self.assertIn("北京市朝阳区", text)
        self.assertNotIn(";ad", text)

    def test_inserted_text_has_tag_attribute(self):
        from thistelles.palette import SlipText

        p = self._panel_with(";ad", 3)
        p._refresh_rows()
        p._pick = 0
        p._take_pick()
        st = p.slip.textStorage()
        text = p._plain()
        start = text.index("北京市朝阳区")
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_TAG, start, None)
        self.assertTrue(v, "插入的片段必须带 tag 属性")

    def test_tag_records_token(self):
        from thistelles.palette import SlipText

        p = self._panel_with(";ad", 3)
        p._refresh_rows()
        p._pick = 0
        p._take_pick()
        st = p.slip.textStorage()
        start = p._plain().index("北京市朝阳区")
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_TAG_NAME, start, None)
        self.assertEqual(v, ";addr")

    def test_handwritten_text_has_no_tag(self):
        from thistelles.palette import SlipText

        p = self._panel_with("手写的字", 4)
        st = p.slip.textStorage()
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_TAG, 0, None)
        self.assertIsNone(v, "手写文字不该有 tag 属性")


if __name__ == "__main__":
    unittest.main()
