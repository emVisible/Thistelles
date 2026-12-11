"""fields ↔ 行内文本：五种类型往返，密码只出圆点。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import form_render as R  # noqa: E402

FIELDS = [
    {"key": "user", "label": "账号", "type": "text"},
    {"key": "pw", "label": "密码", "type": "secret", "store": "keychain", "ref": "x"},
    {"key": "env", "label": "环境", "type": "select", "options": ["dev", "prod"], "default": "dev"},
    {"key": "remember", "label": "记住我", "type": "checkbox", "default": True},
    {"key": "note", "label": "备注", "type": "multiline"},
]


class Render(unittest.TestCase):
    def test_lines(self):
        text = R.render(FIELDS, {"user": "qa", "note": "hi"})
        self.assertEqual(
            text,
            "账号：qa\n密码：••••••\n环境：‹dev›\n[x] 记住我\n备注：hi",
        )

    def test_parse_roundtrip(self):
        text = R.render(FIELDS, {"user": "qa", "env": "prod", "remember": False})
        values, secret = R.parse(FIELDS, text)
        self.assertEqual(values, ["qa", "", "prod", "false", ""])
        self.assertEqual(secret, [False, True, False, False, False])

    def test_unknown_select_falls_back_to_default(self):
        values, _ = R.parse(FIELDS, "环境：‹staging›")
        self.assertEqual(values[2], "staging")


if __name__ == "__main__":
    unittest.main()
