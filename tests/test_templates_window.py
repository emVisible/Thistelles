"""模板编辑窗口：复用片段窗口的骨架，只换数据源。

关键回归：窗口必须能真的建起来并列出模板。
上次设置面板就是「导入能过、建窗口才炸」——所以这条要真建。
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


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class TemplatesWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import templates as tpl

        tpl.seed_builtin()

    def _panel(self):
        from thistelles import templates_window

        p = templates_window.show_templates(_Host())
        self.addCleanup(lambda: p.window.close() if p.window else None)
        return p

    def test_builds_and_lists_templates(self):
        p = self._panel()
        self.assertIsNotNone(p.window, "窗口必须真的建起来")
        self.assertEqual(
            p._tokens, ["会议纪要", "代码审查", "缺陷报告", "登录 · 账号密码"]
        )

    def test_save_adds_template(self):
        from thistelles import templates as tpl

        p = self._panel()
        p.tokenField.setStringValue_("我的模板")
        p.bodyView.setString_("内容：|")
        p.savePressed_(None)
        self.assertIsNotNone(tpl.get_template("我的模板"))

    def test_empty_name_rejected(self):
        from thistelles import templates as tpl

        p = self._panel()
        p.tokenField.setStringValue_("   ")
        p.bodyView.setString_("有正文")
        before = len(tpl.all_templates())
        p.savePressed_(None)
        self.assertEqual(len(tpl.all_templates()), before)

    def test_empty_body_rejected(self):
        from thistelles import templates as tpl

        p = self._panel()
        p.tokenField.setStringValue_("只有名字")
        p.bodyView.setString_("  ")
        p.savePressed_(None)
        self.assertIsNone(tpl.get_template("只有名字"))

    def test_delete_removes(self):
        from thistelles import templates as tpl

        p = self._panel()
        tpl.save_template("临时", "x|")
        p._reload_rows()
        p._select_token("临时")
        p.deletePressed_(None)
        self.assertIsNone(tpl.get_template("临时"))

    def test_select_loads_body(self):
        p = self._panel()
        p._select_token("会议纪要")
        # 表格选中会触发 tableViewSelectionDidChange_
        p.tableViewSelectionDidChange_(None)
        self.assertIn("会议", p.bodyView.string())


if __name__ == "__main__":
    unittest.main()
