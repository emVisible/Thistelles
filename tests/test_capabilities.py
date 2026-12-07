"""能力模型：组合关系必须用纯逻辑钉死。

这套测试存在的理由是一次设计漏洞：模板里不能用片段。
根因不是某个 if 写错，而是「模式 + 排除」这个结构——
模板模式下把整段片段逻辑关掉了。

换成能力模型之后，「在模板里能不能用片段」变成一个可以直接断言的问题：
    snippet 能力在 when.in_template 为真时依然 available
只要它在，功能就在；不需要谁去「记得打开」。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import capabilities as cap  # noqa: E402
from thistelles import editor_capabilities as ec  # noqa: E402


def _names(when, registry=None):
    reg = registry or ec.build_default_registry()
    return [c.name for c in reg.active(when)]


class Composition(unittest.TestCase):
    """哪些能力能同时存在——这是整套设计的核心断言。"""

    def test_snippet_available_inside_template(self):
        """模板里必须能用片段。

        这是本轮修的那个漏洞。模板给结构，片段给内容，本来就该能嵌套。
        早先模板模式下 _rows 直接置空，等于把功能关掉了。
        """
        when = cap.When(in_template=True, slot_count=3, plain="地址：")
        self.assertIn("snippet", _names(when))

    def test_template_and_snippet_coexist(self):
        """两个能力同时在场，不是一个替换另一个。"""
        when = cap.When(in_template=True, slot_count=2, plain="地址：")
        active = _names(when)
        self.assertIn("template", active)
        self.assertIn("snippet", active)

    def test_completion_off_inside_template(self):
        """补全在模板里关掉——这是内容判断，不是模式排除。

        理由：补全基于整段历史句预测下一句，模板正文是半成品
        （地址：、备注：），匹配出来的东西与眼前字段无关。
        """
        when = cap.When(in_template=True, plain="地址：办", suffix="公室")
        self.assertNotIn("completion", _names(when))

    def test_completion_on_outside_template(self):
        when = cap.When(plain="明天", suffix="下午三点")
        self.assertIn("completion", _names(when))

    def test_completion_present_even_without_suffix(self):
        """「能力在不在场」和「能不能接后缀」是两件事。

        早先把 suffix 是否非空写进 available()，结果空输入框时整个补全
        能力都不在场，它贡献的历史建议行也跟着消失。而历史建议恰恰是
        空面板时最有用的东西。
        """
        when = cap.When(plain="", suffix="")
        self.assertIn("completion", _names(when), "没有后缀时补全仍该在场")

    def test_tab_without_suffix_passes(self):
        """但没有后缀时，Tab 不该被补全抢走。"""
        reg = ec.build_default_registry()
        name, result = reg.dispatch(cap.Key(ec.KEY_TAB), cap.When(plain="x", suffix=""))
        self.assertNotEqual(name, "completion")

    def test_send_always_available(self):
        """送出不该被任何状态关掉。"""
        for when in (
            cap.When(),
            cap.When(in_template=True),
            cap.When(snippet_edit=True),
            cap.When(plain="有字"),
        ):
            self.assertIn("send", _names(when), f"送出在 {when} 下不可用")

    def test_save_needs_text(self):
        self.assertNotIn("save_snippet", _names(cap.When()))
        self.assertIn("save_snippet", _names(cap.When(plain="有字")))


class KeyDispatch(unittest.TestCase):
    """键位归属：同一时刻只该有一个能力认领一个键。"""

    def setUp(self):
        self.reg = ec.build_default_registry()

    def _dispatch(self, key, when):
        return self.reg.dispatch(key, when)

    def test_tab_in_template_jumps_slot(self):
        """模板里 Tab 是跳插值位，不是接受补全。"""
        when = cap.When(in_template=True, slot_count=3)
        name, result = self._dispatch(cap.Key(ec.KEY_TAB), when)
        self.assertEqual(name, "template")
        self.assertEqual(result, ec.ACT_NEXT_SLOT)

    def test_shift_tab_in_template_goes_back(self):
        when = cap.When(in_template=True, slot_count=3)
        name, result = self._dispatch(cap.Key(ec.KEY_TAB, shift=True), when)
        self.assertEqual(result, ec.ACT_PREV_SLOT)

    def test_tab_in_template_goes_to_ime_when_marked(self):
        """输入法在拼写时，Tab 让给输入法，不能抢。"""
        when = cap.When(in_template=True, slot_count=3)
        name, result = self._dispatch(cap.Key(ec.KEY_TAB, marked=True), when)
        self.assertNotEqual(name, "template")

    def test_escape_in_template_exits_template(self):
        when = cap.When(in_template=True)
        name, result = self._dispatch(cap.Key(ec.KEY_ESCAPE), when)
        self.assertEqual(result, ec.ACT_EXIT_TEMPLATE)

    def test_tab_accepts_suffix_outside_template(self):
        when = cap.When(plain="明天", suffix="下午三点")
        name, result = self._dispatch(cap.Key(ec.KEY_TAB), when)
        self.assertEqual(name, "completion")
        self.assertEqual(result, ec.ACT_ACCEPT_NEXT_UNIT)

    def test_arrow_cycles_template_when_blank(self):
        when = cap.When(template_names=("A", "B"))
        name, result = self._dispatch(cap.Key(ec.KEY_RIGHT), when)
        self.assertEqual(name, "template_pick")
        self.assertEqual(result, ("cycle_template", 1))

    def test_arrow_does_not_cycle_when_text_present(self):
        """正文有字时方向键是挪光标，不该被抢。"""
        when = cap.When(template_names=("A", "B"), plain="写了点东西")
        name, _result = self._dispatch(cap.Key(ec.KEY_RIGHT), when)
        self.assertNotEqual(name, "template_pick")

    def test_cmd_arrow_cycles_even_with_text(self):
        """⌘←/⌘→ 任何时候都能切——人从模板退出来后正文里有字。"""
        when = cap.When(template_names=("A", "B"), plain="写了点东西")
        name, result = self._dispatch(cap.Key(ec.KEY_RIGHT, cmd=True), when)
        self.assertEqual(name, "template_pick")
        self.assertEqual(result, ("cycle_template", 1))

    def test_enter_sends(self):
        name, result = self._dispatch(cap.Key(ec.KEY_RETURN), cap.When(plain="x"))
        self.assertEqual(result, ec.ACT_SEND)

    def test_enter_takes_pick_when_rows_present(self):
        when = cap.When(plain=";ad", rows=(1, 2), pick=0)
        name, result = self._dispatch(cap.Key(ec.KEY_RETURN), when)
        self.assertEqual(result, ec.ACT_TAKE_PICK)

    def test_shift_enter_newline(self):
        name, result = self._dispatch(
            cap.Key(ec.KEY_RETURN, shift=True), cap.When(plain="x")
        )
        self.assertEqual(result, ec.ACT_NEWLINE)

    def test_enter_with_ime_marked_passes(self):
        """输入法有未上屏字母时，回车交给输入法确认，不能送出。"""
        name, result = self._dispatch(
            cap.Key(ec.KEY_RETURN, marked=True), cap.When(plain="x")
        )
        self.assertNotEqual(result, ec.ACT_SEND)

    def test_unknown_key_passes(self):
        name, result = self._dispatch(cap.Key(999), cap.When())
        self.assertIsNone(name)
        self.assertEqual(result, cap.PASS)


class SnippetRows(unittest.TestCase):
    """片段候选的产出：含模板内。"""

    def _registry(self, table):
        return ec.build_default_registry(lookup=lambda: table)

    def test_rows_inside_template(self):
        reg = self._registry({";bj": "北京市"})
        when = cap.When(in_template=True, plain="地址：;bj", cursor=6)
        rows = reg.collect_rows(when)
        self.assertTrue(rows, "模板里打 ; 必须有候选")
        self.assertEqual(rows[0]["token"], ";bj")

    def test_no_rows_without_semicolon(self):
        reg = self._registry({";bj": "北京市"})
        when = cap.When(plain="普通文字", cursor=4)
        self.assertEqual(reg.collect_rows(when), [])

    def test_no_rows_across_whitespace(self):
        reg = self._registry({";bj": "北京市"})
        when = cap.When(plain=";bj 后面", cursor=6)
        self.assertEqual(reg.collect_rows(when), [])


class QueryRange(unittest.TestCase):
    """`;查询词` 的识别规则。"""

    def test_found_at_end(self):
        self.assertEqual(ec.query_range("地址：;bj", 6), (3, "bj"))

    def test_found_in_middle(self):
        """光标紧跟在查询词后面（不越过空白）。"""
        self.assertEqual(ec.query_range("前 ;ab 后", 5), (2, "ab"))

    def test_none_without_semicolon(self):
        self.assertIsNone(ec.query_range("普通", 2))

    def test_none_across_whitespace(self):
        self.assertIsNone(ec.query_range(";ab def", 7))

    def test_none_at_start(self):
        self.assertIsNone(ec.query_range("abc", 0))

    def test_fullwidth_semicolon(self):
        self.assertEqual(ec.query_range("；bj", 3), (0, "bj"))


class SkillTrigger(unittest.TestCase):
    """`#查询词`：与 `;` 共用触发扫描，但一个串里只认离光标最近的那个。"""

    TABLE = [
        {
            "name": "diagnosing-bugs",
            "keywords": ["根因", "debug"],
            "description": "硬 bug 的诊断循环",
            "path": "/abs/skills/diagnosing-bugs/SKILL.md",
        },
        {
            "name": "bettergit",
            "keywords": ["提交拆分"],
            "description": "git 实践",
            "path": "/abs/skills/bettergit/SKILL.md",
        },
    ]

    def _registry(self):
        return ec.build_default_registry(
            lookup=lambda: {";ad": "地址"},
            skill_lookup=lambda: self.TABLE,
        )

    def test_hash_starts_skill_query(self):
        self.assertEqual(ec.trigger_range("#根", 2, ec.SKILL_TRIGGERS), (0, "根"))

    def test_semicolon_does_not_start_skill_query(self):
        self.assertIsNone(ec.trigger_range(";根", 2, ec.SKILL_TRIGGERS))

    def test_nearest_trigger_decides(self):
        """`;ad#根`：`#` 更近，片段让位。"""
        self.assertIsNone(ec.trigger_range(";ad#根", 5, ec.SNIPPET_TRIGGERS))
        self.assertEqual(ec.trigger_range(";ad#根", 5, ec.SKILL_TRIGGERS), (3, "根"))
        self.assertEqual(ec.trigger_range("#根;ad", 5, ec.SNIPPET_TRIGGERS), (2, "ad"))
        self.assertIsNone(ec.trigger_range("#根;ad", 5, ec.SKILL_TRIGGERS))

    def test_skill_unavailable_in_template(self):
        when = cap.When(in_template=True, plain="#根", cursor=2)
        self.assertNotIn("skill", _names(when))

    def test_skill_unavailable_without_hash(self):
        when = cap.When(plain="普通文字", cursor=4)
        self.assertNotIn("skill", _names(when))

    def test_skill_rows_listed(self):
        reg = self._registry()
        rows = reg.collect_rows(cap.When(plain="#", cursor=1))
        names = [r["name"] for r in rows if r.get("kind") == "skill"]
        self.assertEqual(names, ["bettergit", "diagnosing-bugs"])

    def test_skill_row_text_is_path(self):
        reg = self._registry()
        rows = reg.collect_rows(cap.When(plain="#根", cursor=2))
        skill = [r for r in rows if r.get("kind") == "skill"][0]
        self.assertEqual(skill["path"], "/abs/skills/diagnosing-bugs/SKILL.md")
        self.assertEqual(skill["text"], skill["path"])

    def test_nearest_trigger_hides_other_kind(self):
        """`;ad#根`：最近触发符是 `#`，列表里就只有技能行。"""
        reg = self._registry()
        rows = reg.collect_rows(cap.When(plain=";ad#根", cursor=5))
        self.assertTrue(rows)
        self.assertEqual({r["kind"] for r in rows}, {"skill"})

    def test_snippet_order_before_skill(self):
        """两个能力都可用时，片段先列——人主动打 `;` 的意图更明确。"""
        orders = {c.name: c.order for c in self._registry().items()}
        self.assertLess(orders["snippet"], orders["skill"])
        self.assertLess(orders["skill"], orders["pick"])


class Observability(unittest.TestCase):
    """能直接问「现在有什么可用」——这是旧结构给不出的能力。"""

    def test_describe_lists_active(self):
        reg = ec.build_default_registry()
        info = cap.describe(cap.When(in_template=True, plain="x"), reg)
        self.assertIn("template", info["active"])
        self.assertIn("snippet", info["active"])
        self.assertIn("completion", info["all"])

    def test_every_capability_has_unique_name(self):
        reg = ec.build_default_registry()
        names = [c.name for c in reg.items()]
        self.assertEqual(len(names), len(set(names)), f"能力名重复：{names}")


if __name__ == "__main__":
    unittest.main()


class ArrowNavWiredIntoPanel(unittest.TestCase):
    """↑↓ 必须真的能选候选——测到面板状态，不只测能力返回什么。

    **这是上一轮的盲区。** 能力层测试只断言「返回 ACT_NAV_ENTER」，
    而面板把这三个动作误放进了 tuple 分支（它们是字符串），
    于是永远执行不到。能力测试全绿，上下键整个失效。

    教训：测到返回值不够，要测到「按键之后面板长什么样」。
    """

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        import tempfile

        from thistelles import paths

        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import snippets

        for i in range(3):
            snippets.save_snippet(f";s{i}", f"片段{i}")

    def _panel_with_rows(self):
        from thistelles import config
        from thistelles.palette import Palette

        class _Host:
            _slip_open = False

            def config_get(self, key, default=None):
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

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.insertText_(";s")
        p._refresh_rows()
        return p

    def _key(self, p, code):
        from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown, NSMakePoint(0, 0), 0, 0,
            win.windowNumber() if win is not None else 0,
            None, "\x00", "\x00", False, code,
        )

    def test_down_enters_pick(self):
        """↓ 从无选中进入第一条。这条是入口——它坏了后面全失效。"""
        p = self._panel_with_rows()
        self.assertGreater(len(p._rows), 0, "测试前提：要有候选")
        self.assertIsNone(p._pick)
        self.assertTrue(p.handleKey_(self._key(p, 125)))
        self.assertEqual(p._pick, 0, "↓ 必须能进入候选选择")

    def test_down_advances(self):
        p = self._panel_with_rows()
        p.handleKey_(self._key(p, 125))
        p.handleKey_(self._key(p, 125))
        self.assertEqual(p._pick, 1)

    def test_down_stops_at_last(self):
        """到最后一条停住，不环绕。"""
        p = self._panel_with_rows()
        for _ in range(len(p._rows) + 5):
            p.handleKey_(self._key(p, 125))
        self.assertEqual(p._pick, len(p._rows) - 1)

    def test_up_goes_back(self):
        p = self._panel_with_rows()
        p.handleKey_(self._key(p, 125))
        p.handleKey_(self._key(p, 125))
        p.handleKey_(self._key(p, 126))
        self.assertEqual(p._pick, 0)

    def test_up_from_first_exits(self):
        """第 0 条再按 ↑ 回到输入框。"""
        p = self._panel_with_rows()
        p.handleKey_(self._key(p, 125))
        self.assertEqual(p._pick, 0)
        p.handleKey_(self._key(p, 126))
        self.assertIsNone(p._pick, "第 0 条按 ↑ 应退出选择")

    def test_up_without_pick_passes_through(self):
        """没进选择时 ↑ 归正文，面板不该吃掉。"""
        p = self._panel_with_rows()
        self.assertFalse(p.handleKey_(self._key(p, 126)))


class ArrowKeysDoNotBlockEachOther(unittest.TestCase):
    """横向切模板与纵向选候选必须能同时用。

    **这是「左右选择模板无效」的真正原因**，而且是我修 ↑↓ 时反而放大的：
    空面板本来就有补全历史（rows 非空），按一下 ↓ 进入候选后 pick 不再为
    None，而当时的判据写着「有选中行就让出方向键」，于是左右键从此再也
    切不动模板。

    纵向与横向是两回事，不该互相排斥。
    """

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        import tempfile

        from thistelles import paths

        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import paths as _paths
        from thistelles import snippets, templates as tpl

        tpl.seed_builtin()
        for i in range(3):
            snippets.save_snippet(f";s{i}", f"片段{i}")

        # 造几条历史，让空面板也有补全候选。
        # 这条 bug 的前提就是「空面板也有 rows」——不造的话测不出来。
        import json

        ledger = _paths.ledger_file()
        Path(ledger).parent.mkdir(parents=True, exist_ok=True)
        Path(ledger).write_text(
            json.dumps(
                [{"text": f"历史建议{i}", "app": "", "count": 3, "ts": 1700000000 + i}
                 for i in range(3)],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        from thistelles import pipe

        if hasattr(pipe, "_CACHE"):
            pipe._CACHE.clear()

    def _panel(self):
        from thistelles import config
        from thistelles.palette import Palette

        class _Host:
            _slip_open = False

            def config_get(self, key, default=None):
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

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _key(self, p, code):
        from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown, NSMakePoint(0, 0), 0, 0,
            win.windowNumber() if win is not None else 0,
            None, "\x00", "\x00", False, code,
        )

    def test_arrows_work_after_entering_pick(self):
        """进了候选选择之后，左右键仍然要能切模板。"""
        p = self._panel()
        self.assertGreater(len(p._rows), 0, "空面板应有补全历史")
        p.handleKey_(self._key(p, 125))          # ↓ 进候选
        self.assertIsNotNone(p._pick, "前提：已进入候选")

        before = p._template_pick
        self.assertTrue(p.handleKey_(self._key(p, 124)), "此时 → 必须仍被面板吃掉")
        self.assertNotEqual(p._template_pick, before, "模板高亮必须动")

    def test_pick_survives_template_switch(self):
        """切模板不该把候选选择弄丢。"""
        p = self._panel()
        p.handleKey_(self._key(p, 125))
        pick_before = p._pick
        p.handleKey_(self._key(p, 124))
        self.assertEqual(p._pick, pick_before, "切模板不该影响候选选择")

    def test_vertical_nav_still_works_after_horizontal(self):
        p = self._panel()
        p.handleKey_(self._key(p, 124))          # 先横切
        p.handleKey_(self._key(p, 125))          # 再纵向进入
        self.assertEqual(p._pick, 0)
        p.handleKey_(self._key(p, 125))
        self.assertEqual(p._pick, 1, "纵向仍能继续")

    def test_horizontal_passes_through_when_text_present(self):
        """有正文时左右键归光标，面板不能抢。"""
        p = self._panel()
        p._set_text("写了点东西")
        self.assertFalse(p.handleKey_(self._key(p, 124)))

    def test_board_blank_ignores_pick(self):
        """board_blank 只回答「正文空不空」，不因选择状态变假。"""
        from thistelles import capabilities as cap

        self.assertTrue(cap.When(plain="", pick=0).board_blank)
        self.assertFalse(cap.When(plain="有字", pick=None).board_blank)


class EnterEntersTemplate(unittest.TestCase):
    """选中模板后按回车必须能进去。

    **这是重构丢掉的一条**：ACT_ENTER_TEMPLATE 常量定义了，
    却没有任何能力返回它，于是「选中模板按回车没反应」。

    能力表里有个死常量是最糟的状态——它看起来像实现了，
    grep 也能搜到，所以很容易以为功能在。
    """

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        import tempfile

        from thistelles import paths

        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import templates as tpl

        tpl.seed_builtin()

    def _panel(self):
        from thistelles import config
        from thistelles.palette import Palette

        class _Host:
            _slip_open = False

            def config_get(self, key, default=None):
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

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _key(self, p, code, shift=False, cmd=False):
        from AppKit import (
            NSEvent,
            NSEventModifierFlagCommand,
            NSEventModifierFlagShift,
            NSEventTypeKeyDown,
            NSMakePoint,
        )

        flags = 0
        if shift:
            flags |= NSEventModifierFlagShift
        if cmd:
            flags |= NSEventModifierFlagCommand
        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown, NSMakePoint(0, 0), flags, 0,
            win.windowNumber() if win is not None else 0,
            None, "\x00", "\x00", False, code,
        )

    def test_enter_enters_highlighted_template(self):
        p = self._panel()
        self.assertIsNone(p._template)
        p.handleKey_(self._key(p, 124))          # → 选第一个
        self.assertEqual(p._template_pick, 0)
        self.assertTrue(p.handleKey_(self._key(p, 36)), "Enter 必须被面板吃掉")
        self.assertIsNotNone(p._template, "必须进入模板")
        self.assertEqual(p._template["name"], p._template_names[0])

    def test_enter_without_highlight_does_not_enter(self):
        """没选模板时回车不该进模板（那是送出）。"""
        p = self._panel()
        self.assertIsNone(p._template_pick)
        p.handleKey_(self._key(p, 36))
        self.assertIsNone(p._template)

    def test_enter_does_not_enter_when_text_present(self):
        """有正文时回车是送出，不是进模板。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        self.assertEqual(p._template_pick, 0)
        p._set_text("写了点东西")
        p.handleKey_(self._key(p, 36))
        self.assertIsNone(p._template, "有正文时不该进模板")

    def test_shift_enter_does_not_enter_template(self):
        """⇧↩ 仍是换行。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        self.assertFalse(p.handleKey_(self._key(p, 36, shift=True)))
        self.assertIsNone(p._template)

    def test_enter_inside_template_is_not_enter_template(self):
        """已经在模板里时，回车不该再进一次。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        p.handleKey_(self._key(p, 36))
        first = p._template["name"]
        p.handleKey_(self._key(p, 36))
        self.assertEqual(p._template["name"], first)


class EscapeExitsProperly(unittest.TestCase):
    """Esc 的两级语义。

    1. 有局部状态（预览浮层 / 模板）时，先退出那一层，面板留着
    2. 都没有时，关面板

    **这也是重构丢掉的一条**：`ACT_CLOSE` 常量定义了、palette 里却
    没有处理分支，没有任何能力返回它，于是「Esc 关不了面板」。

    和 ACT_ENTER_TEMPLATE 同一类问题：常量搬了过来，逻辑没搬。
    """

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        import tempfile

        from thistelles import paths

        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        from thistelles import templates as tpl

        tpl.seed_builtin()

    def _panel(self):
        from thistelles import config
        from thistelles.palette import Palette

        class _Host:
            _slip_open = False

            def config_get(self, key, default=None):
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

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        return p

    def _key(self, p, code):
        from AppKit import NSEvent, NSEventTypeKeyDown, NSMakePoint

        win = p.window
        return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown, NSMakePoint(0, 0), 0, 0,
            win.windowNumber() if win is not None else 0,
            None, "\x00", "\x00", False, code,
        )

    def test_escape_closes_panel_when_plain(self):
        """什么都没有时，Esc 关面板。"""
        p = self._panel()
        self.assertTrue(p.is_open())
        self.assertTrue(p.handleKey_(self._key(p, 53)))
        self.assertFalse(p.is_open(), "Esc 必须能关面板")

    def test_escape_in_template_clears_and_keeps_panel(self):
        """在模板里按 Esc：清空正文、回到空草稿、面板留着。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        p.handleKey_(self._key(p, 36))
        self.assertIsNotNone(p._template, "前提：已进模板")

        p.slip.setSelectedRange_((p._slots[0][0], 0))
        p.slip.insertText_("填了点东西")
        self.assertTrue(p._plain())

        p.handleKey_(self._key(p, 53))
        self.assertIsNone(p._template, "应退出模板")
        self.assertEqual(p._plain(), "", "应清空正文回到空草稿")
        self.assertTrue(p.is_open(), "面板不该被一起关掉")

    def test_escape_in_template_clears_skeleton_marks(self):
        """清空要连骨架标记一起去掉，否则新打的字也删不掉。"""
        from thistelles.palette import SlipText

        p = self._panel()
        p.handleKey_(self._key(p, 124))
        p.handleKey_(self._key(p, 36))
        p.handleKey_(self._key(p, 53))

        p.slip.insertText_("普通文字")
        st = p.slip.textStorage()
        v, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_SKELETON, 0, None)
        self.assertFalse(v, "退出后打的新字不该带骨架标记")
        self.assertTrue(
            p.slip.shouldChangeTextInRange_replacementString_((0, 4), ""),
            "新打的字必须能删",
        )

    def test_second_escape_closes_panel(self):
        """退出模板后再按 Esc，才关面板。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        p.handleKey_(self._key(p, 36))
        p.handleKey_(self._key(p, 53))     # 退模板
        self.assertTrue(p.is_open())
        p.handleKey_(self._key(p, 53))     # 再 Esc 关面板
        self.assertFalse(p.is_open())

    def test_escape_after_template_leaves_blank_draft(self):
        """退出后是空草稿：模板菜单在、正文空。"""
        p = self._panel()
        p.handleKey_(self._key(p, 124))
        p.handleKey_(self._key(p, 36))
        p.handleKey_(self._key(p, 53))
        self.assertEqual(p._plain(), "")
        self.assertTrue(p._template_names, "模板菜单仍该在")
