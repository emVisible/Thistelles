"""字段类型模型：迁移、默认值、往返、校验。

这里不测 UI；侧面板和行内渲染都依赖这份纯数据。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import template_schema as S  # noqa: E402


class Migrate(unittest.TestCase):
    def test_old_kind_becomes_type(self):
        fields = S.normalize([
            {"label": "账号", "kind": "text"},
            {"label": "密码", "kind": "secret", "ref": "x"},
        ])
        self.assertEqual([f["type"] for f in fields], ["text", "secret"])
        self.assertEqual(fields[1]["store"], "keychain")

    def test_select_gets_default_from_options(self):
        fields = S.normalize([
            {"label": "环境", "type": "select", "options": ["dev", "prod"]},
        ])
        self.assertEqual(fields[0]["default"], "dev")

    def test_checkbox_default_false(self):
        fields = S.normalize([{"label": "记住", "type": "checkbox"}])
        self.assertFalse(fields[0]["default"])


class RoundTrip(unittest.TestCase):
    def test_dump_and_load(self):
        fields = [
            {"key": "env", "label": "环境", "type": "select",
             "options": ["dev", "prod"], "default": "prod"},
            {"key": "pw", "label": "密码", "type": "secret",
             "store": "keychain", "ref": "form:x:pw"},
        ]
        text = S.dump(fields)
        self.assertIn('"version": 2', text)
        got = S.load(text)
        self.assertEqual([f["type"] for f in got], ["select", "secret"])
        self.assertEqual(got[0]["default"], "prod")


class Validate(unittest.TestCase):
    def test_duplicate_key_and_empty_select(self):
        problems = S.validate([
            {"key": "a", "label": "A", "type": "text"},
            {"key": "a", "label": "B", "type": "select", "options": []},
        ])
        self.assertTrue(any("重复" in p for p in problems))
        self.assertTrue(any("没有选项" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
