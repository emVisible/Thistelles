"""文本模板/片段详情：名字 + 正文，保存与删除。"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _have_appkit():
    try:
        import AppKit  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class TextItem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths
        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        self.calls = []

    def test_snippet_save_and_delete(self):
        from thistelles import snippets
        from thistelles.item_editor import TextItemView

        snippets.save_snippet(";old", "old body")
        v = TextItemView("snippet", lambda: None,
                         lambda: self.calls.append("saved"),
                         lambda: self.calls.append("deleted"))
        v.build(";old", 380, 600)
        v._name.setStringValue_(";new")
        v._body.setString_("new body")
        v.savePressed_(None)
        self.assertIn("saved", self.calls)
        self.assertNotIn(";old", snippets.all_snippets())
        self.assertEqual(snippets.all_snippets()[";new"], "new body")
        v._key = ";new"
        v.deletePressed_(None)
        self.assertIn("deleted", self.calls)
        self.assertNotIn(";new", snippets.all_snippets())

    def test_text_template_save(self):
        from thistelles import templates as tpl
        from thistelles.item_editor import TextItemView

        v = TextItemView("template", lambda: None, lambda: None, lambda: None)
        v.build(None, 380, 600)
        v._name.setStringValue_("测试文本模板")
        v._body.setString_("正文：{值}")
        v.savePressed_(None)
        got = tpl.get_template("测试文本模板")
        self.assertEqual(got["body"], "正文：{值}")
        self.assertIsNone(got["fields"])


if __name__ == "__main__":
    unittest.main()
