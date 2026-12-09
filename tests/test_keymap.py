import unittest

from thistelles import keymap as km


class ModifiersTest(unittest.TestCase):
    def test_all_mods(self):
        flags = km.FLAG_SHIFT | km.FLAG_CTRL | km.FLAG_ALT | km.FLAG_CMD
        self.assertEqual(km.modifiers_from_flags(flags), ["shift", "ctrl", "alt", "cmd"])

    def test_single_cmd(self):
        self.assertEqual(km.modifiers_from_flags(km.FLAG_CMD), ["cmd"])

    def test_none(self):
        self.assertEqual(km.modifiers_from_flags(0), [])


class CancelKeyTest(unittest.TestCase):
    def test_esc_is_cancel(self):
        self.assertTrue(km.is_cancel_keycode(53))

    def test_other_not_cancel(self):
        self.assertFalse(km.is_cancel_keycode(0))


class CanonicalTest(unittest.TestCase):
    def test_orders_modifiers(self):
        # 输入乱序修饰键 → 按 cmd/ctrl/alt/shift 规范排序
        hk = km.canonical_hotkey(["shift", "cmd", "alt"], "'")
        self.assertEqual(hk, "cmd+alt+shift+'")

    def test_dedupes_mods(self):
        hk = km.canonical_hotkey(["cmd", "cmd"], "a")
        self.assertEqual(hk, "cmd+a")

    def test_multi_char_key_untouched(self):
        hk = km.canonical_hotkey(["cmd"], "f5")
        self.assertEqual(hk, "cmd+f5")


class SymbolTest(unittest.TestCase):
    def test_symbols_in_menu_order(self):
        self.assertEqual(km.symbol_for("cmd+shift+'"), "⇧⌘'")

    def test_plain_key_passthrough(self):
        self.assertEqual(km.symbol_for("a"), "A")

    def test_named_key_passthrough(self):
        self.assertEqual(km.symbol_for("ctrl+up"), "⌃up")


class BaseCharFromVkTest(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(km.base_char_from_vk(0), "a")
        self.assertEqual(km.base_char_from_vk(40), "k")

    def test_digits_and_punct(self):
        self.assertEqual(km.base_char_from_vk(18), "1")
        self.assertEqual(km.base_char_from_vk(39), "'")
        self.assertEqual(km.base_char_from_vk(49), " ")

    def test_non_printable_none(self):
        # Esc=53 / F5=96 / 方向键=123 等无基础字符
        self.assertIsNone(km.base_char_from_vk(53))
        self.assertIsNone(km.base_char_from_vk(96))
        self.assertIsNone(km.base_char_from_vk(None))

    def test_covers_printable_fallback(self):
        for ch in km._PRINTABLE_FALLBACK:
            self.assertIn(ch, set(km.VK_TO_CHAR.values()), ch)


class ReturnKeyActionTest(unittest.TestCase):
    """回车该做什么：短按只 arm，长按才送。六种结果都锁住。"""

    def act(self, **over):
        args = dict(shift=False, cmd=False, marked=False, has_pick=False, repeat=False)
        args.update(over)
        return km.return_key_action(**args)

    def test_plain_return_arms_not_sends(self):
        # 普通回车不再立刻送：先架起计时
        self.assertEqual(self.act(), "arm")

    def test_shift_return_newline(self):
        self.assertEqual(self.act(shift=True), "newline")

    def test_cmd_return_sends(self):
        self.assertEqual(self.act(cmd=True), "send")

    def test_marked_text_is_ime(self):
        # 中文输入法未上屏的字母，回车先交给输入法确认
        self.assertEqual(self.act(marked=True), "ime")

    def test_repeat_ignored(self):
        # 按住连发不重复计时，也不连发多次送出
        self.assertEqual(self.act(repeat=True), "ignore")

    def test_pick_accepts_row(self):
        self.assertEqual(self.act(has_pick=True), "pick")

    def test_order_shift_before_cmd_and_ime(self):
        # shift 且无 cmd 一律换行，哪怕同时有未上屏文本或候选
        self.assertEqual(self.act(shift=True, marked=True), "newline")
        self.assertEqual(self.act(shift=True, has_pick=True), "newline")
        # ⌘ 压过 shift / ime / pick / repeat
        self.assertEqual(self.act(shift=True, cmd=True), "send")
        self.assertEqual(self.act(cmd=True, marked=True), "send")
        self.assertEqual(self.act(cmd=True, has_pick=True), "send")
        self.assertEqual(self.act(cmd=True, repeat=True), "send")

    def test_order_ime_before_repeat_and_pick(self):
        self.assertEqual(self.act(marked=True, repeat=True), "ime")
        self.assertEqual(self.act(marked=True, has_pick=True), "ime")

    def test_order_repeat_before_pick(self):
        self.assertEqual(self.act(repeat=True, has_pick=True), "ignore")

    def test_never_sends_on_short_tap(self):
        # 除 ⌘ 回车外，任何组合都不该立刻送出
        for kw in (
            {},
            {"shift": True},
            {"marked": True},
            {"repeat": True},
            {"has_pick": True},
        ):
            self.assertNotEqual(self.act(**kw), "send", kw)


class NavKeyActionTest(unittest.TestCase):
    """上下键在历史里的走向：不再看 40 字，只看光标是否在末尾和是否已进历史。"""

    def act(self, delta, at_end, n_rows, pick):
        return km.nav_key_action(delta, at_end, n_rows, pick)

    def test_down_at_end_with_rows_enters(self):
        # 光标在末尾、有候选：下键进入历史并选中第 0 条
        self.assertEqual(self.act(+1, True, 3, None), km.NAV_ENTER)

    def test_down_at_end_without_rows_passes(self):
        # 光标在末尾但没有候选：这一下仍交给正文
        self.assertEqual(self.act(+1, True, 0, None), km.NAV_PASS)

    def test_down_not_at_end_passes(self):
        # 光标不在末尾：下键交给 NSTextView 在正文里下移，有候选也一样
        self.assertEqual(self.act(+1, False, 3, None), km.NAV_PASS)
        self.assertEqual(self.act(+1, False, 0, None), km.NAV_PASS)

    def test_down_in_history_moves_next(self):
        self.assertEqual(self.act(+1, True, 3, 0), km.NAV_NEXT)
        self.assertEqual(self.act(+1, True, 3, 1), km.NAV_NEXT)

    def test_down_in_history_stops_at_last(self):
        # 最后一条再按下键停住，不环绕回第一条
        self.assertEqual(self.act(+1, True, 3, 2), km.NAV_STAY)

    def test_up_before_history_passes(self):
        # 还没进历史时上键交给正文，即使光标在末尾
        self.assertEqual(self.act(-1, True, 3, None), km.NAV_PASS)
        self.assertEqual(self.act(-1, False, 3, None), km.NAV_PASS)

    def test_up_on_first_row_exits(self):
        # 历史第 0 条按上键退出历史回到输入框，不跳到最后一条
        self.assertEqual(self.act(-1, True, 3, 0), km.NAV_EXIT)

    def test_up_below_first_moves_prev(self):
        self.assertEqual(self.act(-1, True, 3, 1), km.NAV_PREV)
        self.assertEqual(self.act(-1, True, 3, 2), km.NAV_PREV)

    def test_single_row(self):
        # 只有一条：进去后下键停住，上键退出
        self.assertEqual(self.act(+1, True, 1, 0), km.NAV_STAY)
        self.assertEqual(self.act(-1, True, 1, 0), km.NAV_EXIT)


class EditActionTest(unittest.TestCase):
    def test_cmd_letters(self):
        self.assertEqual(km.edit_action(km.vk_for_char("a")), "selectAll")
        self.assertEqual(km.edit_action(km.vk_for_char("c")), "copy")
        self.assertEqual(km.edit_action(km.vk_for_char("x")), "cut")
        self.assertEqual(km.edit_action(km.vk_for_char("v")), "paste")

    def test_z_undo_and_shift_z_redo(self):
        z = km.vk_for_char("z")
        self.assertEqual(km.edit_action(z), "undo")
        self.assertEqual(km.edit_action(z, shift=True), "redo")

    def test_shift_does_not_change_other_letters(self):
        self.assertEqual(km.edit_action(km.vk_for_char("c"), shift=True), "copy")

    def test_non_edit_keys_none(self):
        # 方向键 123/124/125/126、Esc=53、Tab=48、回车=36 都不归编辑动作管
        for code in (123, 124, 125, 126, 53, 48, 36, None):
            self.assertIsNone(km.edit_action(code), code)

    def test_plain_letters_none(self):
        self.assertIsNone(km.edit_action(km.vk_for_char("b")))


class SnippetSaveKeyTest(unittest.TestCase):
    """⌘S 在面板里存片段：只认 ⌘，不叠 ⇧/⌥/⌃。"""

    def test_cmd_s(self):
        s = km.vk_for_char("s")
        self.assertTrue(km.is_snippet_save_key(s, cmd=True))

    def test_other_modifiers_block(self):
        s = km.vk_for_char("s")
        self.assertFalse(km.is_snippet_save_key(s, cmd=True, shift=True))
        self.assertFalse(km.is_snippet_save_key(s, cmd=True, alt=True))
        self.assertFalse(km.is_snippet_save_key(s, cmd=True, ctrl=True))

    def test_without_cmd_or_other_key(self):
        s = km.vk_for_char("s")
        self.assertFalse(km.is_snippet_save_key(s))
        self.assertFalse(km.is_snippet_save_key(km.vk_for_char("c"), cmd=True))
        self.assertFalse(km.is_snippet_save_key(None, cmd=True))


class NavActionTest(unittest.TestCase):
    """⌘ + 方向键/删除键 → NSTextView 的标准动作名。

    菜单栏应用没有编辑菜单，这些组合键没人接；映射表是它们唯一的入口。
    """

    def test_cmd_arrows(self):
        self.assertEqual(km.nav_action(km.KEY_LEFT, cmd=True), "moveToBeginningOfLine")
        self.assertEqual(km.nav_action(km.KEY_RIGHT, cmd=True), "moveToEndOfLine")
        self.assertEqual(km.nav_action(km.KEY_UP, cmd=True), "moveToBeginningOfDocument")
        self.assertEqual(km.nav_action(km.KEY_DOWN, cmd=True), "moveToEndOfDocument")

    def test_cmd_shift_extends_selection(self):
        self.assertEqual(
            km.nav_action(km.KEY_LEFT, cmd=True, shift=True),
            "moveToBeginningOfLineAndModifySelection",
        )
        self.assertEqual(
            km.nav_action(km.KEY_RIGHT, cmd=True, shift=True),
            "moveToEndOfLineAndModifySelection",
        )

    def test_cmd_delete_keys(self):
        self.assertEqual(km.nav_action(km.KEY_BACKSPACE, cmd=True), "deleteToBeginningOfLine")
        self.assertEqual(
            km.nav_action(km.KEY_FORWARD_DELETE, cmd=True), "deleteToEndOfLine"
        )

    def test_does_not_steal_option_or_ctrl(self):
        """⌥ 的按词移动归系统 key binding，⌃ 与系统快捷键冲突。"""
        self.assertIsNone(km.nav_action(km.KEY_LEFT, cmd=True, alt=True))
        self.assertIsNone(km.nav_action(km.KEY_LEFT, cmd=True, ctrl=True))

    def test_requires_cmd(self):
        self.assertIsNone(km.nav_action(km.KEY_LEFT))
        self.assertIsNone(km.nav_action(km.KEY_BACKSPACE))

    def test_unknown_key(self):
        self.assertIsNone(km.nav_action(999, cmd=True))
        self.assertIsNone(km.nav_action(None, cmd=True))


if __name__ == "__main__":
    unittest.main()
