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

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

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

        def cleanup():
            # 面板关掉后 textStorage 的 delegate 仍指向这个实例，
            # 前一个测试的面板会继续响应后一个测试的编辑，互相污染。
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        return p

    def test_names_loaded_on_show(self):
        p = self._panel()
        self.assertEqual(
            p._template_names,
            ["会议纪要", "代码审查", "缺陷报告", "登录 · 账号密码"],
        )

    def test_login_form_is_a_form_template(self):
        data = self.tpl.get_template(self.tpl.FORM_LOGIN_NAME)
        self.assertIsNotNone(data)
        self.assertEqual([f["type"] for f in data["fields"]], ["text", "secret"])
        self.assertEqual(data["fields"][1]["store"], "keychain")

    def test_header_marks_forms(self):
        p = self._panel()
        p._refresh_rows()
        p._refresh_header()
        self.assertIn("[表单] 登录 · 账号密码", p.modeLabel.stringValue())

    def test_form_body_is_editable_with_cursor_after_label(self):
        p = self._panel()
        self.assertTrue(p.enter_template(self.tpl.FORM_LOGIN_NAME))
        self.assertIn("账号：", p._plain())
        self.assertIn("密码：••••••", p._plain())
        self.assertEqual(p.slip.selectedRange(), (3, 0))
        p.slip.insertText_replacementRange_("qa@example.com", p.slip.selectedRange())
        self.assertIn("账号：qa@example.com", p._plain())

    def test_send_form_uses_fields_not_one_block(self):
        from thistelles.palette import Palette

        seen = []

        class Host(_Host):
            def prepare_form(self, fields):
                return True

            def commit_form(self, fields, values, secret, target, pid):
                seen.append((values, secret))

        p = Palette.alloc().initWithApp_(Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        self.assertTrue(p.enter_template(self.tpl.FORM_LOGIN_NAME))
        p.slip.setString_("账号：qa@example.com\n密码：••••••")
        p.send()
        self.assertEqual(seen, [(["qa@example.com", ""], [False, True])])

    def test_editor_opens_and_saves_a_form(self):
        p = self._panel()
        before = p.window.frame().size.width
        p.toggle_editor()
        self.assertIsNotNone(p._editor, "⌘E 应该展开内嵌编辑视图")
        self.assertGreater(p.window.frame().size.width, before, "窗口应向右展开")
        p._editor.close()
        p._editor = None

        errors = p._save_editor(
            "侧面板表单",
            [
                {"key": "账号", "label": "账号", "type": "text"},
                {"key": "密码", "label": "密码", "type": "secret"},
            ],
        )
        self.assertEqual(errors, [])
        got = self.tpl.get_template("侧面板表单")
        self.assertEqual([f["type"] for f in got["fields"]], ["text", "secret"])
        self.assertIn("侧面板表单", p._template_names)

    def test_form_values_keep_secret_blank(self):
        p = self._panel()
        p._form = self.tpl.get_template(self.tpl.FORM_LOGIN_NAME)["fields"]
        values, secret = p._form_values("账号：qa@example.com\n密码：••••••")
        self.assertEqual(values, ["qa@example.com", ""])
        self.assertEqual(secret, [False, True])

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

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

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

        def cleanup():
            # 面板关掉后 textStorage 的 delegate 仍指向这个实例，
            # 前一个测试的面板会继续响应后一个测试的编辑，互相污染。
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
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

    def test_header_uses_full_width_for_template_list(self):
        """模板多时左半条放不下，最后几个会被裁掉。

        选模板时整条标题栏都给列表，提示行让位——先让人看见有哪些选项。
        """
        p = self._panel()
        p._refresh_rows()
        p._refresh_header()
        width = p.modeLabel.frame().size.width
        window_width = p.window.frame().size.width
        self.assertGreater(width, window_width * 0.85)
        self.assertTrue(p.hintLabel.isHidden())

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

    def test_arrow_switches_even_when_row_picked(self):
        """选中某一行时，左右键**仍然要**能切模板。

        这条断言以前是反的（「有选中行就不该切」），那个假设是错的，
        而且直接造成了「左右选择模板无效」：

        空面板本来就有补全历史，按一下 ↓ 进了候选之后 pick 不再为 None，
        从此左右键再也切不动模板。而人在往下翻候选的同时想换个模板，
        是完全正常的操作。

        横向切换与纵向选择是两回事。切模板不碰 pick，所以也不会踩掉选择。
        """
        p = self._panel()
        p._refresh_rows()
        p._pick = 0
        before = p._template_pick
        p.handleKey_(_arrow_event(124, p))
        self.assertNotEqual(p._template_pick, before, "有选中行时也要能切模板")
        self.assertEqual(p._pick, 0, "切模板不该踩掉候选选择")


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
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()

        def cleanup():
            # 面板关掉后 textStorage 的 delegate 仍指向这个实例，
            # 前一个测试的面板会继续响应后一个测试的编辑，互相污染。
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        return p

    def test_cmd_arrow_moves_caret_not_template(self):
        """⌘→ 是「行尾」，不再切模板。

        早先为了「正文里有字也能换模板」占用了 ⌘←/⌘→，但 Enter 进模板
        要求正文为空，占着也进不去；而 macOS 的移动快捷键是刚需。
        """
        p = self._panel()
        p.slip.setString_("正文里有字")
        st = p.slip.textStorage()
        st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((3, 0))
        self.assertFalse(p._board_is_blank())

        before = p._template_pick
        self.assertTrue(p.slip.performKeyEquivalent_(_cmd_arrow_event(124, p)))
        self.assertEqual(p._template_pick, before, "⌘→ 不该再切模板")
        self.assertEqual(p._plain(), "正文里有字", "切模板不该动正文")
        self.assertEqual(p.slip.selectedRange()[0], 5, "⌘→ 必须落到行尾")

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


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class NamedSlotSync(unittest.TestCase):
    """同名插值位联动：改一处，其余同名位置跟着变。

    这块实现踩过三个坑，都用测试锁住：
    1. 插值位是**零宽位置**，不是区间——不能靠「骨架之间有空隙」找它
    2. `NSTextStorageEditedCharacters` 是 2 不是 1（写死会让联动根本不触发）
    3. 编辑点恰好落在插值位上时，插值位**不该**往后挪（那是填进去的字）
    """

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

        tpl.save_template("同步测试", "开始：{who}\n中间：{who}\n结束：|")

    def _panel(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()

        def cleanup():
            # 必须解绑 storage delegate：面板关掉后它仍然活着，
            # 前一个测试的实例会继续响应后一个测试的编辑，互相污染。
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        # 清掉可能残留的历史行，避免 _refresh_rows 在编辑时插入额外内容
        p._rows = []
        p.enter_template("同步测试")
        return p

    def _type_at(self, p, pos, text):
        p.slip.setSelectedRange_((pos, 0))
        p.slip.insertText_replacementRange_(text, (pos, 0))

    def test_slot_offsets_initial(self):
        p = self._panel()
        self.assertEqual([o for o, _n in p._slots], [3, 7, 11])

    def test_typing_in_first_slot_fills_second(self):
        p = self._panel()
        self._type_at(p, p._slots[0][0], "张三")
        text = p._plain()
        self.assertEqual(text.count("张三"), 2, f"两处都该是张三：{text!r}")

    def test_offsets_stay_correct_after_sync(self):
        """同步写入后位置必须重算对，否则下一次编辑就越界。

        推演（正文 "开始：\n中间：\n结束："，初始 3/7/11）：
        - 在第一处（3）插入「张三」→ 它后面的全部 +2
        - 同步往第二处（原 7，现 9）写入「张三」→ 再 +2
        - 末位插值位落到 15，正好是正文长度
        """
        p = self._panel()
        self._type_at(p, p._slots[0][0], "张三")
        self.assertEqual([o for o, _n in p._slots], [3, 9, 15])
        self.assertEqual(len(p._plain()), 15, "末位插值位应当落在正文末尾")

    def test_slot_content_limit_never_crosses_skeleton(self):
        """插值位内容到骨架就停——这条错了会把骨架一起删掉。

        真出现过：同步删除时多算一个字符，把 "中间：" 的冒号删了。
        """
        p = self._panel()
        self._type_at(p, p._slots[0][0], "张三")
        text = p._plain()
        for index in range(len(p._slots)):
            limit = p._slot_content_limit(index, len(text))
            content = text[p._slots[index][0] : limit]
            self.assertNotIn("：", content, f"插值位 {index} 的内容吃到了骨架：{content!r}")

    def test_track_edit_keeps_offsets_in_step(self):
        """增量平移规则本身：三种情况各自算对。

        每条都从初始 3/7/11 起算，互不影响——track_edit 是增量的，
        连着调会叠加，所以每步重新进一次模板。
        """
        p = self._panel()
        self.assertEqual([o for o, _n in p._slots], [3, 7, 11])

        # 1) 在插值位上插入：它自己不动，后面的整体后移
        p.track_edit(3, 0, 2)
        self.assertEqual([o for o, _n in p._slots], [3, 9, 13])

        p = self._panel()
        # 2) 在第二处删 2 字：前一处不动，第三处 11→9
        p.track_edit(7, 2, 0)
        self.assertEqual([o for o, _n in p._slots], [3, 7, 9])

        p = self._panel()
        # 3) 在第一处之前插入：全部后移
        p.track_edit(0, 0, 1)
        self.assertEqual([o for o, _n in p._slots], [4, 8, 12])

    def test_anonymous_slots_do_not_sync(self):
        """无名插值位（|）各管各的，不联动。"""
        from thistelles import templates as tpl

        tpl.save_template("两个空位", "甲：|\n乙：|")
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()

        def cleanup():
            # 面板关掉后 textStorage 的 delegate 仍指向这个实例，
            # 前一个测试的面板会继续响应后一个测试的编辑，互相污染。
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        p.enter_template("两个空位")
        self._type_at(p, p._slots[0][0], "AAA")
        text = p._plain()
        self.assertEqual(text.count("AAA"), 1, f"无名位不该联动：{text!r}")

    def test_skeleton_never_gets_overwritten(self):
        """联动只该改插值位的内容，绝不许覆盖骨架文字。"""
        p = self._panel()
        self._type_at(p, p._slots[0][0], "张三")
        text = p._plain()
        for token in ("开始：", "中间：", "结束："):
            self.assertIn(token, text, f"骨架 {token} 被吃掉了：{text!r}")

    def test_edit_type_constant_is_two(self):
        """写死 1 会让字符编辑全被当成属性编辑跳过，联动永不触发。"""
        from AppKit import NSTextStorageEditedCharacters

        self.assertEqual(NSTextStorageEditedCharacters, 2)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SnippetsInsideTemplates(unittest.TestCase):
    """模板里也能用片段——组合式系统的基本要求。

    模板给结构，片段给内容，两者本来就该能嵌套。
    早先模板模式下直接把候选列表置空，理由是「列表会挡正文」，
    那是用「关掉功能」去解决一个布局问题。

    这里最要紧的一条是**片段插进模板后必须可删**：它不是骨架。
    如果它意外带上 TTSkeleton，用户就永远删不掉了。
    """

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
        from thistelles import snippets, templates as tpl

        tpl.save_template("测试", "地址：{addr}\n备注：|")
        snippets.save_snippet(";bj", "北京市朝阳区")

    def _in_template(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()

        def cleanup():
            try:
                if p.slip is not None and p.slip.textStorage() is not None:
                    p.slip.textStorage().setDelegate_(None)
            except Exception:
                pass
            if p.is_open():
                p.close()

        self.addCleanup(cleanup)
        p.enter_template("测试")
        return p

    def _type_into_first_slot(self, p, text):
        p.slip.setSelectedRange_((p._slots[0][0], 0))
        p.slip.insertText_(text)
        p._refresh_rows()

    def test_semicolon_in_template_shows_snippets(self):
        """模板里打 ; 必须浮出片段候选。"""
        p = self._in_template()
        self._type_into_first_slot(p, ";")
        tokens = [r.get("token") for r in p._rows if r.get("kind") == "snippet"]
        self.assertTrue(tokens, "模板里打 ; 应该能看到片段")

    def test_snippet_inserts_into_slot(self):
        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        self.assertEqual(p._plain(), "地址：北京市朝阳区\n备注：")

    def test_query_token_is_consumed(self):
        """插入后 ;bj 必须被吃掉，不能留着。"""
        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        self.assertNotIn(";bj", p._plain(), f"查询词没被替换：{p._plain()!r}")

    def test_inserted_snippet_is_not_skeleton(self):
        """片段是内容，不是骨架。带了 TTSkeleton 就永远删不掉了。"""
        from thistelles.palette import SlipText

        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        st = p.slip.textStorage()
        start = p._plain().index("北京市")
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_SKELETON, start, None)
        self.assertFalse(v, "片段文字不该带骨架标记")

    def test_inserted_snippet_can_be_deleted(self):
        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        start = p._plain().index("北京市")
        allowed = p.slip.shouldChangeTextInRange_replacementString_((start, 5), "")
        self.assertTrue(allowed, "片段必须能删")

    def test_snippet_keeps_tag(self):
        """在模板里插入，也该有 tag 底色。"""
        from thistelles.palette import SlipText

        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        st = p.slip.textStorage()
        start = p._plain().index("北京市")
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_TAG, start, None)
        self.assertTrue(v, "模板里的片段也该是 tag")

    def test_skeleton_still_undeletable_after_snippet(self):
        """插了片段之后，骨架仍然删不掉。"""
        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        self.assertFalse(
            p.slip.shouldChangeTextInRange_replacementString_((0, 3), "")
        )

    def test_tab_still_jumps_after_snippet(self):
        p = self._in_template()
        self._type_into_first_slot(p, ";bj")
        p._pick = 0
        p._take_pick()
        self.assertEqual(p._slot_index, 0)
        p.next_slot()
        self.assertEqual(p._slot_index, 1)
