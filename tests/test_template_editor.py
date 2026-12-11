"""侧面板：打开、行数据、保存回调。

只测视图与数据之间的契约；窗口视觉由人看。
"""

import sys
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
class EditorPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def test_rows_and_collect(self):
        from thistelles.template_editor import TemplateEditorPanel

        got = {}
        panel = TemplateEditorPanel(
            lambda name, fields: got.update(name=name, fields=fields) or [],
            None,
            lambda: None,
        )
        panel.open(
            {
                "name": "测试",
                "fields": [
                    {"label": "账号", "type": "text"},
                    {"label": "环境", "type": "select", "options": ["dev", "prod"]},
                ],
            },
            (100, 100, 760, 600),
        )
        self.addCleanup(panel.close)
        self.assertEqual(len(panel._rows), 2)
        fields = panel._collect()
        self.assertEqual([f["type"] for f in fields], ["text", "select"])
        self.assertEqual(fields[1]["options"], ["dev", "prod"])

        panel._name_field.setStringValue_("保存的表单")
        panel.savePressed_(None)
        self.assertEqual(got["name"], "保存的表单")
        self.assertEqual([f["label"] for f in got["fields"]], ["账号", "环境"])


if __name__ == "__main__":
    unittest.main()
