import os
import tempfile
import unittest

from thistelles import snippets


class SnippetStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.db = os.path.join(self._tmp, "snippets.db")
        self._orig_md = snippets.SNIPPETS_MD
        # 让迁移逻辑看到「没有旧 md」
        snippets.SNIPPETS_MD = os.path.join(self._tmp, "no-such-snippets.md")

    def tearDown(self):
        snippets.SNIPPETS_MD = self._orig_md

    def test_save_add_update_roundtrip(self):
        self.assertTrue(snippets.save_snippet(";addr", "北京", db_path=self.db))
        self.assertEqual(snippets.all_snippets(self.db)[";addr"], "北京")
        # 同名再存就是修改
        self.assertTrue(snippets.save_snippet(";addr", "上海", db_path=self.db))
        self.assertEqual(snippets.all_snippets(self.db), {";addr": "上海"})

    def test_bare_token_gets_semicolon(self):
        self.assertTrue(snippets.save_snippet("addr", "北京", db_path=self.db))
        self.assertIn(";addr", snippets.all_snippets(self.db))

    def test_already_prefixed_not_doubled(self):
        self.assertTrue(snippets.save_snippet(";addr", "北京", db_path=self.db))
        self.assertEqual(list(snippets.all_snippets(self.db)), [";addr"])

    def test_invalid_token_or_body_rejected(self):
        self.assertFalse(snippets.save_snippet("", "x", db_path=self.db))
        self.assertFalse(snippets.save_snippet(";addr", "", db_path=self.db))
        self.assertFalse(snippets.save_snippet(";addr", "   ", db_path=self.db))
        self.assertFalse(snippets.save_snippet(";has space", "x", db_path=self.db))
        self.assertFalse(snippets.save_snippet("好", "x", db_path=self.db))
        self.assertEqual(snippets.all_snippets(self.db), {})

    def test_delete(self):
        snippets.save_snippet(";addr", "北京", db_path=self.db)
        self.assertTrue(snippets.delete_snippet(";addr", db_path=self.db))
        self.assertFalse(snippets.delete_snippet(";addr", db_path=self.db))
        self.assertEqual(snippets.all_snippets(self.db), {})

    def test_body_keeps_real_newline(self):
        templates = {";multi": "第一行\n第二行"}
        self.assertTrue(snippets.save_snippet(";multi", "第一行\n第二行", db_path=self.db))
        table = snippets.all_snippets(self.db)
        self.assertEqual(table[";multi"], "第一行\n第二行")
        new_text, cursor = snippets.expand_at(";multi", 6, table)
        self.assertEqual(new_text, "第一行\n第二行")
        self.assertEqual(cursor, len(new_text))

    def test_load_does_not_create_md_when_missing(self):
        orig_db = snippets.SNIPPETS_DB
        snippets.SNIPPETS_DB = self.db
        try:
            self.assertFalse(os.path.exists(snippets.SNIPPETS_MD))
            self.assertEqual(snippets.load_snippets(), {})
            self.assertFalse(os.path.exists(snippets.SNIPPETS_MD))
        finally:
            snippets.SNIPPETS_DB = orig_db

    def test_load_migrates_md_once(self):
        md_path = os.path.join(self._tmp, "snippets.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("- ;addr → 北京\n- ;sig -> 此致\n")
        orig_db = snippets.SNIPPETS_DB
        orig_md = snippets.SNIPPETS_MD
        snippets.SNIPPETS_DB = self.db
        snippets.SNIPPETS_MD = md_path
        try:
            self.assertEqual(
                snippets.load_snippets(), {";addr": "北京", ";sig": "此致"}
            )
            # 迁完之后再改 md，不应再次导入
            with open(md_path, "w", encoding="utf-8") as f:
                f.write("- ;other → 别的\n")
            self.assertEqual(
                snippets.load_snippets(), {";addr": "北京", ";sig": "此致"}
            )
            # md 文件本身不删除、也不重写
            self.assertTrue(os.path.exists(md_path))
        finally:
            snippets.SNIPPETS_DB = orig_db
            snippets.SNIPPETS_MD = orig_md

    def test_imports_md_once_when_db_empty(self):
        md_path = os.path.join(self._tmp, "snippets.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("- ;addr → 北京\n- ;sig -> 此致\n")
        with open(md_path, encoding="utf-8") as f:
            self.assertEqual(snippets.import_md_entries(f.read(), db_path=self.db), 2)
        self.assertEqual(
            snippets.all_snippets(self.db), {";addr": "北京", ";sig": "此致"}
        )


class ParseSnippetsTest(unittest.TestCase):
    def test_unicode_and_ascii_arrow(self):
        md = "- ;addr → 北京\n- ;sig -> 此致\n"
        self.assertEqual(
            snippets.parse_snippets(md),
            {";addr": "北京", ";sig": "此致"},
        )

    def test_comments_blank_and_bad_shape_skipped(self):
        md = (
            "# 注释\n"
            "\n"
            "- ;ok → 正文\n"
            "- ;bad! → 不行\n"
            "- foo→没有记号\n"
            "- ;nobody →   \n"
            "- ;onlypipe → |\n"
        )
        self.assertEqual(snippets.parse_snippets(md), {";ok": "正文"})

    def test_token_length_bounds(self):
        ok = ";a" + "b" * 31  # 32 chars after ;
        too_long = ";" + "a" * 33
        md = f"- {ok} → 好\n- {too_long} → 坏\n"
        self.assertEqual(snippets.parse_snippets(md), {ok: "好"})

    def test_duplicate_token_keeps_first(self):
        md = "- ;x → 第一\n- ;x → 第二\n"
        self.assertEqual(snippets.parse_snippets(md), {";x": "第一"})

    def test_fullwidth_semicolon_rejected(self):
        self.assertEqual(snippets.parse_snippets("- ；addr → 正文\n"), {})


class ExpandAtTest(unittest.TestCase):
    def setUp(self):
        self.table = {
            ";addr": "北京市朝阳区|88号",
            ";nl": "第一行\\n第二行",
            ";bar": "a||b|c",
            ";bs": "C:\\\\path",
            ";plain": "末",
            ";nested": ";addr 前缀",
            ";empty": "|",
        }

    def test_cursor_at_marker(self):
        text = "你好 ;addr"
        new_text, cursor = snippets.expand_at(text, len(text), self.table)
        self.assertEqual(new_text, "你好 北京市朝阳区88号")
        self.assertEqual(cursor, len("你好 北京市朝阳区"))

    def test_cursor_at_end_when_no_marker(self):
        text = "x ;plain"
        new_text, cursor = snippets.expand_at(text, len(text), self.table)
        self.assertEqual(new_text, "x 末")
        self.assertEqual(cursor, len(new_text))

    def test_double_pipe_is_literal_and_newline(self):
        text = ";bar"
        new_text, cursor = snippets.expand_at(text, len(text), self.table)
        self.assertEqual(new_text, "a|bc")
        self.assertEqual(cursor, len("a|b"))

    def test_newline_escape(self):
        new_text, cursor = snippets.expand_at(";nl", 3, self.table)
        self.assertEqual(new_text, "第一行\n第二行")
        self.assertEqual(cursor, len(new_text))

    def test_double_backslash(self):
        new_text, _ = snippets.expand_at(";bs", 3, self.table)
        self.assertEqual(new_text, "C:\\path")

    def test_token_mid_text(self):
        text = "你好 ;addr 世界"
        cursor = len("你好 ;addr")
        new_text, new_cursor = snippets.expand_at(text, cursor, self.table)
        self.assertEqual(new_text, "你好 北京市朝阳区88号 世界")
        self.assertEqual(new_cursor, len("你好 北京市朝阳区"))

    def test_cursor_in_middle_of_token_is_none(self):
        self.assertIsNone(snippets.expand_at(";addr", 3, self.table))

    def test_token_continues_past_cursor_is_none(self):
        # 光标在 ;addr 之后但后面还接着记号的字符，形状已不是一个完整记号。
        self.assertIsNone(snippets.expand_at(";addrx", 5, self.table))

    def test_glued_to_word_is_none(self):
        self.assertIsNone(snippets.expand_at("foo;addr", 8, self.table))

    def test_unknown_token_is_none(self):
        self.assertIsNone(snippets.expand_at(";nope", 5, self.table))

    def test_case_sensitive(self):
        self.assertIsNone(snippets.expand_at(";Addr", 5, self.table))

    def test_fullwidth_is_none(self):
        self.assertIsNone(snippets.expand_at("；addr", 5, self.table))

    def test_no_recursion_into_replacement(self):
        new_text, _ = snippets.expand_at(";nested", 7, self.table)
        self.assertEqual(new_text, ";addr 前缀")

    def test_empty_template_is_none(self):
        self.assertIsNone(snippets.expand_at(";empty", 6, self.table))


if __name__ == "__main__":
    unittest.main()
