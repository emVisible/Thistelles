"""技能索引：两处来源合并、frontmatter 解析、候选匹配。

这个功能的数据源有两条路（挂载目录 + Axis 生成的索引），任何一条读不到
都必须安静地少给候选，不能弹错——新机器、没装 Axis 都是正常状态。
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import skills_index as si  # noqa: E402


def _write_skill(directory, dir_name, frontmatter):
    folder = Path(directory) / dir_name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        "---\n" + frontmatter + "\n---\n\n# Body\n", encoding="utf-8"
    )
    return str(folder / "SKILL.md")


class FrontmatterParsing(unittest.TestCase):
    def test_inline_keywords(self):
        lines = si._split_frontmatter(
            "---\nname: x\nkeywords: [根因, debug]\n---\nbody"
        )
        self.assertEqual(si._fields(lines), ("x", ["根因", "debug"], ""))

    def test_quoted_keywords(self):
        lines = si._split_frontmatter('---\nname: x\nkeywords: ["a b", \'c\']\n---')
        self.assertEqual(si._fields(lines)[1], ["a b", "c"])

    def test_block_description(self):
        text = (
            "---\nname: x\nkeywords: [a]\ndescription: |\n  第一行\n  第二行\n---\n"
        )
        _name, _kw, desc = si._fields(si._split_frontmatter(text))
        self.assertEqual(desc, "第一行 第二行")

    def test_no_frontmatter(self):
        self.assertEqual(si._split_frontmatter("# 正文\nname: x"), [])


class MergeSources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.skills = Path(self.tmp) / "skills"
        self.index = Path(self.tmp) / "skill-keywords.json"

    def _index(self, payload):
        self.index.write_text(json.dumps(payload), encoding="utf-8")

    def test_reads_mount_dir(self):
        path = _write_skill(self.skills, "alpha--axis", "name: alpha\nkeywords: [甲]")
        rows = si.load_skills(str(self.skills), str(self.index))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["path"], path)

    def test_index_provides_paths_when_mount_has_no_keywords(self):
        """上游快照技能不能加 keywords——它们的词只能来自索引。"""
        _write_skill(self.skills, "beta--axis", "name: beta\ndescription: b")
        self._index(
            {
                "version": 1,
                "skills": {
                    "beta": {
                        "keywords": ["乙", "beta"],
                        "description": "B",
                        "path": "/abs/beta/SKILL.md",
                    }
                },
            }
        )
        rows = si.load_skills(str(self.skills), str(self.index))
        self.assertEqual([r["name"] for r in rows], ["beta"])
        self.assertEqual(rows[0]["path"], "/abs/beta/SKILL.md")

    def test_mount_wins_over_index(self):
        """同一技能两边都有：挂载目录才是当前在用的版本。"""
        mounted = _write_skill(self.skills, "alpha--self", "name: alpha\nkeywords: [甲]")
        self._index(
            {
                "skills": {
                    "alpha": {
                        "keywords": ["alpha-index"],
                        "description": "index 版",
                        "path": "/abs/alpha/SKILL.md",
                    }
                }
            }
        )
        rows = si.load_skills(str(self.skills), str(self.index))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["path"], mounted)
        self.assertEqual(rows[0]["keywords"], ["甲"])

    def test_missing_index_is_fine(self):
        _write_skill(self.skills, "alpha--self", "name: alpha\nkeywords: [甲]")
        rows = si.load_skills(str(self.skills), str(self.index))
        self.assertEqual([r["name"] for r in rows], ["alpha"])

    def test_missing_mount_dir_is_fine(self):
        self._index(
            {"skills": {"gamma": {"keywords": ["丙"], "path": "/abs/g/SKILL.md"}}}
        )
        rows = si.load_skills(str(Path(self.tmp) / "nope"), str(self.index))
        self.assertEqual([r["name"] for r in rows], ["gamma"])

    def test_both_missing_returns_empty(self):
        rows = si.load_skills(
            str(Path(self.tmp) / "nope"), str(Path(self.tmp) / "missing.json")
        )
        self.assertEqual(rows, [])

    def test_relative_index_path_is_ignored(self):
        """Thistelles 可能在任意工作目录运行，相对路径插进去没用。"""
        self._index(
            {"skills": {"d": {"keywords": ["丁"], "path": "relative/SKILL.md"}}}
        )
        self.assertEqual(si.load_skills(str(self.skills), str(self.index)), [])

    def test_sorted_by_name(self):
        _write_skill(self.skills, "zed--self", "name: zed\nkeywords: [z]")
        _write_skill(self.skills, "abc--self", "name: abc\nkeywords: [a]")
        names = [r["name"] for r in si.load_skills(str(self.skills), str(self.index))]
        self.assertEqual(names, ["abc", "zed"])

    def test_skill_without_keywords_is_skipped(self):
        _write_skill(self.skills, "nokw--self", "name: nokw")
        self.assertEqual(si.load_skills(str(self.skills), str(self.index)), [])


class MatchRows(unittest.TestCase):
    TABLE = [
        {
            "name": "diagnosing-bugs",
            "keywords": ["根因", "调试", "debug"],
            "description": "诊断循环",
            "path": "/abs/skills/diagnosing-bugs/SKILL.md",
        },
        {
            "name": "bettergit",
            "keywords": ["提交拆分", "rebase"],
            "description": "git 实践",
            "path": "/abs/skills/bettergit/SKILL.md",
        },
    ]

    def test_empty_query_lists_all_sorted(self):
        rows = si.match_rows("", self.TABLE)
        self.assertEqual([r["name"] for r in rows], ["bettergit", "diagnosing-bugs"])

    def test_chinese_substring(self):
        rows = si.match_rows("根", self.TABLE)
        self.assertEqual([r["name"] for r in rows], ["diagnosing-bugs"])

    def test_english_substring(self):
        rows = si.match_rows("debug", self.TABLE)
        self.assertEqual([r["name"] for r in rows], ["diagnosing-bugs"])

    def test_no_match(self):
        self.assertEqual(si.match_rows("不存在的词", self.TABLE), [])

    def test_row_shape(self):
        row = si.match_rows("根", self.TABLE)[0]
        self.assertEqual(row["kind"], "skill")
        self.assertEqual(row["text"], row["path"])
        self.assertEqual(row["path"], "/abs/skills/diagnosing-bugs/SKILL.md")


class Truncation(unittest.TestCase):
    """空查询被截断时要把「还剩几个」交出来，否则人以为总共就这么多。"""

    TABLE = [
        {
            "name": f"skill-{i:02d}",
            "keywords": [f"词{i}"],
            "description": f"说明{i}",
            "path": f"/abs/skills/skill-{i:02d}/SKILL.md",
        }
        for i in range(14)
    ]

    def test_more_is_zero_when_nothing_cut(self):
        _rows, more = si.match_rows_with_more("", self.TABLE[:3], limit=7)
        self.assertEqual(more, 0)

    def test_more_counts_cut_rows(self):
        rows, more = si.match_rows_with_more("", self.TABLE, limit=7)
        self.assertEqual(len(rows), 7)
        self.assertEqual(more, 7)

    def test_query_usually_does_not_cut(self):
        """一打字就是筛，筛出来的通常不足 limit，也就不该有提示。"""
        rows, more = si.match_rows_with_more("词1", self.TABLE, limit=7)
        self.assertLess(len(rows), 7)
        self.assertEqual(more, 0)

    def test_match_rows_matches_with_more_rows(self):
        """两个入口必须给同样的行，不然提示与列表会对不上。"""
        self.assertEqual(
            si.match_rows("", self.TABLE), si.match_rows_with_more("", self.TABLE)[0]
        )

    def test_rows_stay_sorted_when_cut(self):
        rows, _more = si.match_rows_with_more("", self.TABLE, limit=3)
        self.assertEqual([r["name"] for r in rows], ["skill-00", "skill-01", "skill-02"])


class EnvOverrides(unittest.TestCase):
    def test_env_points_load_at_temp_dirs(self):
        tmp = tempfile.mkdtemp()
        skills = Path(tmp) / "skills"
        _write_skill(skills, "env--self", "name: env\nkeywords: [环境]")
        old = dict(os.environ)
        os.environ[si.ENV_SKILLS_DIR] = str(skills)
        os.environ[si.ENV_INDEX_FILE] = str(Path(tmp) / "none.json")
        try:
            self.assertEqual([r["name"] for r in si.load_skills()], ["env"])
        finally:
            os.environ.clear()
            os.environ.update(old)


if __name__ == "__main__":
    unittest.main()
