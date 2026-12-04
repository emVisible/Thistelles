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


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class ArrowSwitchesTemplates(unittest.TestCase):
    """左右键切模板。

    这条测试存在的理由是一个真实 bug：早先判据是「候选列表为空」，
    而补全会基于历史在空面板时也给出几行，于是左右键永远等不到。
    测试必须**造出有历史的环境**才测得到——空库测不出来。
    """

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
        from thistelles import templates as tpl

        tpl.seed_builtin()
        # 写一些历史，让补全在空面板时也能给出建议
        from thistelles import pipe, paths as _paths

        _paths.ensure()
        import json

        ledger = _paths.ledger_file()
        Path(ledger).parent.mkdir(parents=True, exist_ok=True)
        Path(ledger).write_text(
            json.dumps(
                [
                    {"text": f"历史句子 {i}", "app": "", "count": 3, "ts": 1700000000 + i}
                    for i in range(6)
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        pipe._CACHE.clear() if hasattr(pipe, "_CACHE") else None

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def test_completion_does_return_rows_when_blank(self):
        """前提成立：空输入框时补全确实给出行。否则这条 bug 根本不会出现。"""
        from thistelles import pipe

        rows = pipe.suggest("", "")
        self.assertTrue(rows, "空面板时补全应当有历史建议（这条 bug 的前提）")

    def test_arrow_works_even_when_list_is_not_empty(self):
        """核心回归：列表非空时左右键仍必须切模板。"""
        p = self._panel()
        p._refresh_rows()
        self.assertTrue(p._rows, "此刻列表应当非空，否则测不到这个 bug")
        self.assertTrue(p._board_is_blank(), "面板本身是空的")

        before = p._template_pick
        handled = p.handleKey_(_arrow_event(124, p))
        self.assertTrue(handled, "右方向键必须被面板吃掉")
        self.assertNotEqual(p._template_pick, before, "高亮必须动")

    def test_left_and_right_move_opposite_ways(self):
        p = self._panel()
        p._cycle_template(1)          # 落到 0
        p._cycle_template(1)          # 1
        start = p._template_pick
        p.handleKey_(_arrow_event(124, p))
        right = p._template_pick
        p.handleKey_(_arrow_event(123, p))
        self.assertEqual(right, (start + 1) % 3)
        self.assertEqual(p._template_pick, start)

    def test_header_shows_highlight(self):
        """标题要能看出高亮在哪——早先被无条件改写，看不到变化。"""
        p = self._panel()
        p._refresh_rows()
        p._cycle_template(1)
        text = p.modeLabel.stringValue()
        idx = p._template_pick
        self.assertIn(f"[{p._template_names[idx]}]", text, f"标题里没有高亮标记：{text!r}")

    def test_arrow_does_not_switch_when_text_present(self):
        """正文有字时左右键是在正文里挪光标，不许切模板。"""
        p = self._panel()
        p.slip.setString_("写了点东西")
        st = p.slip.textStorage()
        st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((5, 0))
        self.assertFalse(p._board_is_blank())
        before = p._template_pick
        p.handleKey_(_arrow_event(124, p))
        self.assertEqual(p._template_pick, before)

    def test_arrow_does_not_switch_when_row_picked(self):
        """已经用上下键选中某一行时，左右键不该切模板（会踩掉那个选择）。"""
        p = self._panel()
        p._refresh_rows()
        p._pick = 0
        self.assertFalse(p._board_is_blank())
        before = p._template_pick
        p.handleKey_(_arrow_event(124, p))
        self.assertEqual(p._template_pick, before)


def _arrow_event(code, panel):
    from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

    win = panel.window
    return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        NSEventTypeKeyDown,
        NSMakePoint(0, 0),
        0,
        0,
        win.windowNumber() if win is not None else 0,
        None,
        "\uf702",
        "\uf702",
        False,
        code,
    )


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class CommandArrowAlwaysSwitches(unittest.TestCase):
    """⌘←/⌘→ 任何时候都能切模板。

    存在的理由：正文有字时普通左右键是挪光标（正确），但人刚从模板
    Esc 出来想换一个时正文里有字，左右键不响应，看起来就像又坏了。
    """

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
        from thistelles import templates as tpl

        tpl.seed_builtin()

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def test_cmd_arrow_switches_with_text_present(self):
        p = self._panel()
        p.slip.setString_("正文里有字")
        st = p.slip.textStorage()
        st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((3, 0))
        self.assertFalse(p._board_is_blank())

        before = p._template_pick
        self.assertTrue(p.handleKey_(_cmd_arrow_event(124, p)))
        self.assertNotEqual(p._template_pick, before, "⌘→ 必须能切模板")
        self.assertEqual(p._plain(), "正文里有字", "切模板不该动正文")

    def test_cmd_arrow_does_not_delete_text(self):
        p = self._panel()
        p.slip.setString_("不该被删")
        st = p.slip.textStorage()
        st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.handleKey_(_cmd_arrow_event(124, p))
        p.handleKey_(_cmd_arrow_event(123, p))
        self.assertEqual(p._plain(), "不该被删")


def _cmd_arrow_event(code, panel):
    from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint
    from AppKit import NSEventModifierFlagCommand

    win = panel.window
    return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        NSEventTypeKeyDown,
        NSMakePoint(0, 0),
        NSEventModifierFlagCommand,
        0,
        win.windowNumber() if win is not None else 0,
        None,
        "\uf702",
        "\uf702",
        False,
        code,
    )
