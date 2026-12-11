"""模板：解析、渲染、存储。

解析器有两条容易错的规则，都用测试锁住：
- `{{` 必须还原成字面 `{`，不能当成插值
- 插值位不占字符，所以骨架偏移就是前面字面段的长度和
"""

import tempfile
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import templates as T  # noqa: E402


class Parsing(unittest.TestCase):
    def test_plain_text_has_no_slots(self):
        segs = T.parse("就是一段话")
        self.assertEqual([s.kind for s in segs], ["text"])
        self.assertEqual(T.slot_positions(segs), [])

    def test_named_slot(self):
        segs = T.parse("时间：{time}")
        self.assertEqual(
            [(s.kind, s.value) for s in segs],
            [("text", "时间："), ("slot", "time")],
        )

    def test_anonymous_pipe(self):
        segs = T.parse("正文：|")
        self.assertEqual([(s.kind, s.value) for s in segs], [("text", "正文："), ("slot", "")])

    def test_escaped_braces_are_literal(self):
        """`{{不是插值}}` 必须还原成 `{不是插值}`，不能变成插值位。"""
        segs = T.parse("标题：{{不是插值}}")
        self.assertEqual([(s.kind, s.value) for s in segs], [("text", "标题：{不是插值}")])

    def test_escaped_pipe_is_literal(self):
        segs = T.parse(r"a \| b")
        self.assertEqual(T.segments_to_text(segs), "a | b")
        self.assertEqual(T.slot_positions(segs), [])

    def test_multiple_named_slots(self):
        segs = T.parse("{a} 和 {b}")
        slots = [s.value for s in segs if s.is_slot]
        self.assertEqual(slots, ["a", "b"])

    def test_duplicate_names_kept_separate(self):
        """同名两处是**两个**插值位，但编辑时联动——解析层不合并。"""
        segs = T.parse("{x}-{x}")
        self.assertEqual([s.value for s in segs if s.is_slot], ["x", "x"])


class Layout(unittest.TestCase):
    def test_slots_do_not_take_space(self):
        segs = T.parse("A{x}B")
        self.assertEqual(T.segments_to_text(segs), "AB")
        self.assertEqual(T.slot_positions(segs), [(1, "x")])

    def test_skeleton_spans_cover_literal_parts(self):
        segs = T.parse("时间：{t}结束")
        # "时间：" 占 0..3，"结束" 从 3 开始（插值位不占位）
        self.assertEqual(T.skeleton_spans(segs), [(0, 3), (3, 5)])

    def test_anonymous_slot_position(self):
        segs = T.parse("abc|def")
        self.assertEqual(T.slot_positions(segs), [(3, "")])


class FormBody(unittest.TestCase):
    def test_secret_token_makes_a_form(self):
        fields = T.form_fields_from_body(
            "测试表单", "姓名：{姓名}\n密码：{{secret}}\n备注：{备注}"
        )
        self.assertEqual([f["type"] for f in fields], ["text", "secret", "text"])
        self.assertEqual(fields[1]["ref"], "form:测试表单:密码")

    def test_plain_body_stays_text(self):
        self.assertIsNone(T.form_fields_from_body("文本", "只是文字：{值}"))

    def test_save_derives_fields(self):
        import tempfile

        db = str(Path(tempfile.mkdtemp()) / "t.db")
        T.save_template("测试表单", "账号：{账号}\n密码：{{secret}}", db)
        got = T.get_template("测试表单", db)
        self.assertEqual([f["type"] for f in got["fields"]], ["text", "secret"])
        self.assertEqual(got["fields"][1]["ref"], "form:测试表单:密码")

    def test_render_masks_secret(self):
        self.assertEqual(T.render_body("密码：{{secret}}"), "密码：••••••")


class Storage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.db = str(Path(self._tmp) / "t.db")

    def test_seed_writes_builtins(self):
        T.seed_builtin(self.db)
        names = [t["name"] for t in T.all_templates(self.db)]
        self.assertIn("会议纪要", names)
        self.assertEqual(len(names), len(T.BUILTIN) + 1)  # + 登录表单
        self.assertIn(T.FORM_LOGIN_NAME, names)

    def test_delete_form_clears_keychain(self):
        from thistelles import keychain

        T.save_template("待删表单", "账号：{账号}\n密码：{{secret}}", self.db)
        ref = "form:待删表单:密码"
        self.assertTrue(keychain.set(ref, "s3cret"))
        self.assertTrue(T.delete_template("待删表单", self.db))
        self.assertIsNone(keychain.get(ref))

    def test_seed_does_not_overwrite_existing(self):
        T.seed_builtin(self.db)
        T.save_template("会议纪要", "我改过的", self.db)
        T.seed_builtin(self.db)
        got = T.get_template("会议纪要", self.db)
        self.assertEqual(got["body"], "我改过的")

    def test_save_and_get(self):
        self.assertTrue(T.save_template("我的模板", "内容：|", self.db))
        got = T.get_template("我的模板", self.db)
        self.assertEqual(got["body"], "内容：|")

    def test_empty_name_rejected(self):
        self.assertFalse(T.save_template("", "x", self.db))
        self.assertFalse(T.save_template("   ", "x", self.db))

    def test_empty_body_rejected(self):
        self.assertFalse(T.save_template("名字", "", self.db))
        self.assertFalse(T.save_template("名字", "   ", self.db))

    def test_save_updates_same_name(self):
        T.save_template("x", "第一版", self.db)
        T.save_template("x", "第二版", self.db)
        self.assertEqual(T.get_template("x", self.db)["body"], "第二版")

    def test_delete(self):
        T.save_template("x", "y", self.db)
        self.assertTrue(T.delete_template("x", self.db))
        self.assertIsNone(T.get_template("x", self.db))

    def test_delete_missing_returns_false(self):
        self.assertFalse(T.delete_template("不存在", self.db))


if __name__ == "__main__":
    unittest.main()
