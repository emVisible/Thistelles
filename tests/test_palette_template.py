"""模板模式：进入、骨架守卫、插值跳转、退出。

最硬的一条是「骨架不可删」——它必须拦在 shouldChangeTextInRange 一处，
否则退格、删除、剪切、拖拽各走各的路，一定会漏。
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
class TemplateMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        cls.app = NSApplication.sharedApplication()
        cls.app.setActivationPolicy_(1)

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        from thistelles import templates as tpl

        self.tpl = tpl
        tpl.seed_builtin()
        self.addCleanup(lambda: paths.set_root(None))

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def test_names_loaded_on_show(self):
        p = self._panel()
        self.assertEqual(p._template_names, ["会议纪要", "代码审查", "缺陷报告"])

    def test_cycle_moves_highlight(self):
        p = self._panel()
        self.assertIsNone(p._template_pick)
        p._cycle_template(1)
        self.assertEqual(p._template_pick, 0)
        p._cycle_template(1)
        self.assertEqual(p._template_pick, 1)
        p._cycle_template(-1)
        self.assertEqual(p._template_pick, 0)

    def test_cycle_wraps_around(self):
        p = self._panel()
        p._cycle_template(-1)          # 从 None 往左 → 最后一个
        self.assertEqual(p._template_pick, len(p._template_names) - 1)
        p._cycle_template(1)           # 再往右 → 回到第一个
        self.assertEqual(p._template_pick, 0)

    def test_enter_renders_skeleton(self):
        p = self._panel()
        self.assertTrue(p.enter_template("会议纪要"))
        self.assertEqual(p._template["name"], "会议纪要")
        # 渲染后的正文里没有插值占位符
        self.assertNotIn("{", p._plain())
        self.assertNotIn("|", p._plain())

    def test_all_rendered_chars_are_skeleton(self):
        """骨架 = 全部渲染出来的字。插值位不占字符，所以它们之间是空位。"""
        from thistelles.palette import SlipText

        p = self._panel()
        p.enter_template("会议纪要")
        st = p.slip.textStorage()
        n = int(st.length())
        self.assertGreater(n, 0)
        for i in range(n):
            v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_SKELETON, i, None)
            self.assertTrue(v, f"第 {i} 个字符不是骨架：{p._plain()!r}")

    def test_deleting_skeleton_is_blocked(self):
        p = self._panel()
        p.enter_template("会议纪要")
        now = p._plain()
        allowed = p.slip.shouldChangeTextInRange_replacementString_((0, len(now)), "")
        self.assertFalse(allowed, "全选删除必须被拦住")

    def test_deleting_partial_skeleton_is_blocked(self):
        p = self._panel()
        p.enter_template("会议纪要")
        self.assertFalse(p.slip.shouldChangeTextInRange_replacementString_((0, 2), ""))

    def test_typing_at_slot_is_allowed(self):
        """插值位是空位，往里插字必须放行。"""
        p = self._panel()
        p.enter_template("会议纪要")
        offset, _name = p._slots[0]
        # 纯插入（length 0）永远允许
        self.assertTrue(p.slip.shouldChangeTextInRange_replacementString_((offset, 0), "周会"))

    def test_next_slot_advances(self):
        p = self._panel()
        p.enter_template("会议纪要")
        self.assertEqual(p._slot_index, 0)
        p.next_slot()
        self.assertEqual(p._slot_index, 1)
        p.next_slot(backward=True)
        self.assertEqual(p._slot_index, 0)

    def test_exit_clears_skeleton_mark(self):
        from thistelles.palette import SlipText

        p = self._panel()
        p.enter_template("会议纪要")
        p.exit_template()
        self.assertIsNone(p._template)
        st = p.slip.textStorage()
        if st is not None and int(st.length()) > 0:
            v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_SKELETON, 0, None)
            self.assertIsNone(v, "退出后不该还带着骨架标记")

    def test_enter_unknown_template_returns_false(self):
        p = self._panel()
        self.assertFalse(p.enter_template("不存在的模板"))

    def test_builtin_bodies_use_real_newlines(self):
        """曾经的 bug：源码里写成 `\\\\n`，整段变成字面反斜杠+n，没有插值位。"""
        for name, body, _order in self.tpl.BUILTIN:
            self.assertNotIn("\\n", body, f"{name} 里是字面量反斜杠+n")
            self.assertIn("\n", body, f"{name} 没有真换行")


if __name__ == "__main__":
    unittest.main()
