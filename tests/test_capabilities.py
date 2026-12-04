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
