"""面板里的 `#查询词`：候选、插入路径、与 `;` 互不干扰。

验收要点（都在这里钉住）：
- 打 `#` 列出全部有词技能，`#根` / `#debug` 命中同一个技能
- Enter 把 `#查询词` 换成**绝对路径**，后面留一个空格
- 插入不带 tag 底色（tag 是片段专用）
- `;` 片段完全不受影响
- 挂载目录 / 索引文件缺失时不报错、不显示候选
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ui_strings(locale="zh-CN"):
    """从 main.py 静态取出 UI_STRINGS，不 import 它。

    `main.py` 顶层 import rumps / pyperclip，测试环境里没有。test_wiring.py
    用的是同一套 AST 做法——这样测到的是**真实文案表**，不是测试里另抄一份。
    """
    import ast

    tree = ast.parse((ROOT / "thistelles" / "main.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "UI_STRINGS":
                    return ast.literal_eval(node.value)[locale]
    raise AssertionError("main.py 里没找到 UI_STRINGS")


def _have_appkit() -> bool:
    try:
        import AppKit  # noqa: F401
        return True
    except ImportError:
        return False


class _Host:
    _slip_open = False
    # 界面语言。默认中文——提示文案的断言要断言到真的中文串。
    locale = "zh-CN"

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
        return _ui_strings(self.locale).get(key, key)

    def commit_palette(self, *a, **k):
        pass

    def commit_palette_rich(self, *a, **k):
        pass


def _write_skill(directory, dir_name, name, keywords, description="一句话说明"):
    folder = Path(directory) / dir_name
    folder.mkdir(parents=True, exist_ok=True)
    skill_md = folder / "SKILL.md"
    skill_md.write_text(
        "---\n"
        f"name: {name}\n"
        f"keywords: [{', '.join(keywords)}]\n"
        f"description: {description}\n"
        "---\n\n# Body\n",
        encoding="utf-8",
    )
    return str(skill_md)


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SkillCandidates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))

        self.skills_dir = str(Path(self._tmp) / "skills")
        self.index_file = str(Path(self._tmp) / "skill-keywords.json")
        self.bug_path = _write_skill(
            self.skills_dir, "diagnosing-bugs--axis", "diagnosing-bugs",
            ["根因", "调试", "debug"], "Diagnosis loop for hard bugs",
        )
        _write_skill(
            self.skills_dir, "bettergit--self", "bettergit",
            ["提交拆分", "rebase"], "git practice",
        )
        self._env_old = dict(os.environ)
        os.environ["THISTELLES_SKILLS_DIR"] = self.skills_dir
        os.environ["THISTELLES_SKILL_INDEX"] = self.index_file

        def restore_env():
            os.environ.clear()
            os.environ.update(self._env_old)

        self.addCleanup(restore_env)

    def _panel(self, text="", cursor=None):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((len(text) if cursor is None else cursor, 0))
        p._refresh_rows()
        return p

    def _skill_rows(self, p):
        return [r for r in p._rows if r.get("kind") == "skill"]

    def test_hash_lists_all_skills(self):
        p = self._panel("#", 1)
        names = [r["name"] for r in self._skill_rows(p)]
        self.assertEqual(names, ["bettergit", "diagnosing-bugs"])

    def test_chinese_query_narrows(self):
        p = self._panel("#根", 2)
        names = [r["name"] for r in self._skill_rows(p)]
        self.assertEqual(names, ["diagnosing-bugs"])

    def test_english_query_hits(self):
        p = self._panel("#debug", 6)
        names = [r["name"] for r in self._skill_rows(p)]
        self.assertEqual(names, ["diagnosing-bugs"])

    def test_skill_row_shows_name_and_description(self):
        """每行是 `技能名  一句话说明`，没有额外的前缀标记。"""
        from thistelles.palette import _row_title

        p = self._panel("#根", 2)
        row = self._skill_rows(p)[0]
        self.assertEqual(row["name"], "diagnosing-bugs")
        title = _row_title(row, p._ink, p._dim, p._accent, 900)
        self.assertTrue(str(title.string()).startswith("diagnosing-bugs  Diagnosis loop"))


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SkillTruncationNote(unittest.TestCase):
    """`#` 空查询只显示 7 个，必须告诉人还剩几个。

    这条修的是一个「看起来正常」的缺陷：索引里有 14 个有词技能，打 `#`
    只看到 7 行，界面没有任何地方说还有别的。人不会想到继续打字缩小范围，
    只会以为技能就这么几个。

    提示走标题栏而不是列表末尾——列表高度固定 4 行，第 5 行起根本不画。
    """

    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))

        self.skills_dir = str(Path(self._tmp) / "skills")
        for i in range(14):
            _write_skill(
                self.skills_dir, f"skill-{i:02d}--self", f"skill-{i:02d}",
                [f"词{i}"], f"说明{i}",
            )
        self._env_old = dict(os.environ)
        os.environ["THISTELLES_SKILLS_DIR"] = self.skills_dir
        os.environ["THISTELLES_SKILL_INDEX"] = str(Path(self._tmp) / "none.json")

        def restore_env():
            os.environ.clear()
            os.environ.update(self._env_old)

        self.addCleanup(restore_env)

    def _panel(self, text, cursor=None):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((len(text) if cursor is None else cursor, 0))
        p._refresh_rows()
        return p

    def _hint(self, p):
        return str(p.hintLabel.stringValue())

    def test_hash_shows_remaining_count(self):
        p = self._panel("#", 1)
        self.assertEqual(len([r for r in p._rows if r.get("kind") == "skill"]), 7)
        self.assertIn("还有 7 个", self._hint(p))

    def test_note_is_translated_not_hardcoded(self):
        """提示必须走 _tr：英文界面下不能冒出中文。

        这里把 _Host 的 locale 切到 en-US，断言的也是 main.py 里那份
        英文文案——硬编码中文时这条会红。
        """
        host = _Host()
        host.locale = "en-US"
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(host)
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_("#")
        st = p.slip.textStorage()
        st.setAttributes_range_(p._typing, (0, 1))
        p.slip.setSelectedRange_((1, 0))
        p._refresh_rows()
        hint = self._hint(p)
        self.assertIn("7 more skills", hint)
        self.assertNotIn("还有", hint, f"英文界面漏出了中文：{hint!r}")

    def test_typing_hides_note(self):
        """一打字就是筛，通常不足 7 条，提示该消失。"""
        p = self._panel("#词1", 3)
        self.assertNotIn("还有", self._hint(p))

    def test_no_note_when_nothing_cut(self):
        p = self._panel("#", 1)
        # 只留 3 个技能时不该提示
        for i in range(3, 14):
            import shutil

            shutil.rmtree(Path(self.skills_dir) / f"skill-{i:02d}--self")
        p._refresh_rows()
        self.assertNotIn("还有", self._hint(p))

    def test_note_is_not_a_candidate_row(self):
        """提示不能变成一条可选行——否则 ↓ 会停在一句不可选的话上。"""
        p = self._panel("#", 1)
        self.assertTrue(all(r.get("kind") == "skill" for r in p._rows))


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SkillInsert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))

        self.skills_dir = str(Path(self._tmp) / "skills")
        self.index_file = str(Path(self._tmp) / "skill-keywords.json")
        self.bug_path = _write_skill(
            self.skills_dir, "diagnosing-bugs--axis", "diagnosing-bugs",
            ["根因", "debug"], "Diagnosis loop for hard bugs",
        )
        self._env_old = dict(os.environ)
        os.environ["THISTELLES_SKILLS_DIR"] = self.skills_dir
        os.environ["THISTELLES_SKILL_INDEX"] = self.index_file

        def restore_env():
            os.environ.clear()
            os.environ.update(self._env_old)

        self.addCleanup(restore_env)

    def _panel_with(self, text, cursor):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((cursor, 0))
        p._refresh_rows()
        return p

    def test_enter_replaces_query_with_absolute_path(self):
        p = self._panel_with("帮我看下 #根因 这个 bug", 8)
        self.assertGreater(len([r for r in p._rows if r.get("kind") == "skill"]), 0)
        p._pick = 0
        p._take_pick()
        self.assertEqual(
            p._plain(), f"帮我看下 {self.bug_path}  这个 bug"
        )

    def test_path_is_followed_by_one_space(self):
        p = self._panel_with("#debug", 6)
        p._pick = 0
        p._take_pick()
        text = p._plain()
        self.assertTrue(text.startswith(self.bug_path + " "), repr(text))
        self.assertNotIn("#debug", text)

    def test_inserted_path_has_no_tag_attribute(self):
        """技能路径不打 tag 底色——tag 是片段专用。"""
        from thistelles.palette import SlipText

        p = self._panel_with("#根因", 3)
        p._pick = 0
        p._take_pick()
        st = p.slip.textStorage()
        start = p._plain().index(self.bug_path)
        value, _ = st.attribute_atIndex_effectiveRange_(SlipText.TT_TAG, start, None)
        self.assertIsNone(value, "技能路径不该带 tag")

    def test_query_mid_text_is_replaced(self):
        p = self._panel_with("A #根问题 B", 4)
        p._pick = 0
        p._take_pick()
        self.assertIn(self.bug_path, p._plain())
        self.assertNotIn("#根", p._plain())
        self.assertIn("问题 B", p._plain())


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SkillAndSnippetCoexist(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths, snippets

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        snippets.save_snippet(";addr", "北京市朝阳区")

        self.skills_dir = str(Path(self._tmp) / "skills")
        _write_skill(
            self.skills_dir, "diagnosing-bugs--axis", "diagnosing-bugs", ["根因"]
        )
        self._env_old = dict(os.environ)
        os.environ["THISTELLES_SKILLS_DIR"] = self.skills_dir
        os.environ["THISTELLES_SKILL_INDEX"] = str(Path(self._tmp) / "none.json")

        def restore_env():
            os.environ.clear()
            os.environ.update(self._env_old)

        self.addCleanup(restore_env)

    def _panel(self, text, cursor=None):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_(text)
        st = p.slip.textStorage()
        if int(st.length()) > 0:
            st.setAttributes_range_(p._typing, (0, int(st.length())))
        p.slip.setSelectedRange_((len(text) if cursor is None else cursor, 0))
        p._refresh_rows()
        return p

    def test_semicolon_still_lists_snippets(self):
        p = self._panel(";ad", 3)
        kinds = [r.get("kind") for r in p._rows]
        self.assertIn("snippet", kinds)
        self.assertNotIn("skill", kinds)

    def test_snippet_insert_still_works(self):
        p = self._panel(";ad", 3)
        p._pick = 0
        p._take_pick()
        self.assertEqual(p._plain(), "北京市朝阳区")

    def test_nearest_trigger_wins_skill(self):
        """`;ad#根` 里 `#` 更近：只出技能，不出片段。"""
        p = self._panel(";ad#根", 5)
        kinds = [r.get("kind") for r in p._rows]
        self.assertIn("skill", kinds)
        self.assertNotIn("snippet", kinds)

    def test_nearest_trigger_wins_snippet(self):
        """`#根;ad` 里 `;` 更近：只出片段。"""
        p = self._panel("#根;ad", 5)
        kinds = [r.get("kind") for r in p._rows]
        self.assertIn("snippet", kinds)
        self.assertNotIn("skill", kinds)

    def test_rows_carry_distinct_kinds(self):
        """技能与片段共用同一个列表，靠 kind 区分。"""
        p = self._panel(";ad#根", 5)
        self.assertTrue(all(r.get("kind") in ("snippet", "skill", "thorn", "recent")
                            for r in p._rows))


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class MissingSkillSources(unittest.TestCase):
    """挂载目录或索引文件读不到：静默没有候选，不弹错。"""

    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app

        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths

        paths.set_root(self._tmp)
        self.addCleanup(lambda: paths.set_root(None))
        self._env_old = dict(os.environ)
        os.environ["THISTELLES_SKILLS_DIR"] = str(Path(self._tmp) / "no-skills")
        os.environ["THISTELLES_SKILL_INDEX"] = str(Path(self._tmp) / "no-index.json")

        def restore_env():
            os.environ.clear()
            os.environ.update(self._env_old)

        self.addCleanup(restore_env)

    def test_no_candidates_without_sources(self):
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_("#根")
        p.slip.setSelectedRange_((2, 0))
        p._refresh_rows()
        self.assertEqual([r for r in p._rows if r.get("kind") == "skill"], [])

    def test_index_only_skills_still_show(self):
        """只有索引、没有挂载目录时仍然可用。"""
        index = Path(self._tmp) / "only.json"
        index.write_text(
            json.dumps(
                {
                    "version": 1,
                    "skills": {
                        "diagnosing-bugs": {
                            "keywords": ["根因"],
                            "description": "d",
                            "path": "/abs/skills/diagnosing-bugs/SKILL.md",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        os.environ["THISTELLES_SKILL_INDEX"] = str(index)
        from thistelles.palette import Palette

        p = Palette.alloc().initWithApp_(_Host())
        p.show()
        self.addCleanup(lambda: p.close() if p.is_open() else None)
        p.slip.setString_("#根")
        p.slip.setSelectedRange_((2, 0))
        p._refresh_rows()
        rows = [r for r in p._rows if r.get("kind") == "skill"]
        self.assertEqual([r["name"] for r in rows], ["diagnosing-bugs"])


if __name__ == "__main__":
    unittest.main()
