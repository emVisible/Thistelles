"""表单投递：顺序、密码不走剪贴板、失败即停。

这是账号密码功能最容易被改坏的一条链路：少一个 Tab 就串位，
密码误走剪贴板就泄露。用替身把顺序钉死，不依赖真实键盘。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import inserter  # noqa: E402


class FillOrder(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self._orig = {
            "set_clipboard": inserter.set_clipboard,
            "get_clipboard": inserter.get_clipboard,
            "paste_at_cursor": inserter.paste_at_cursor,
            "type_text": inserter.type_text,
            "_post_key": inserter._post_key,
        }
        self._orig_sleep = inserter.time.sleep
        inserter.get_clipboard = lambda: "ORIGINAL"
        inserter.set_clipboard = lambda v: self.calls.append(("clip", v)) or True
        inserter.paste_at_cursor = lambda pid: self.calls.append(("paste", pid)) or True
        inserter.type_text = lambda v, pid: self.calls.append(("type", v, pid)) or True
        inserter._post_key = lambda code, pid: self.calls.append(("key", code)) or True
        inserter.time.sleep = lambda _s: None

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(inserter, k, v)
        inserter.time.sleep = self._orig_sleep

    def test_text_uses_clipboard_and_password_is_typed(self):
        ok, why = inserter.fill_fields(
            ["acct", "p@ss", "note"], secret=[False, True, False], pid=42, delay_ms=0
        )
        self.assertTrue(ok, why)
        self.assertEqual(
            self.calls,
            [
                ("clip", "acct"),
                ("paste", 42),
                ("key", inserter._VK_TAB),
                ("type", "p@ss", 42),
                ("key", inserter._VK_TAB),
                ("clip", "note"),
                ("paste", 42),
                # 最后恢复原剪贴板
                ("clip", "ORIGINAL"),
            ],
        )

    def test_stops_when_target_changes(self):
        seen = []
        ok, why = inserter.fill_fields(
            ["a", "b"], secret=[False, False], pid=42, delay_ms=0,
            should_continue=lambda: seen.append(1) or len(seen) < 1,
        )
        self.assertFalse(ok)
        self.assertEqual(why, "stopped")
        self.assertEqual([c for c in self.calls if c[0] == "paste"], [])

    def test_failure_stops_before_next_field(self):
        inserter.paste_at_cursor = lambda pid: False
        ok, why = inserter.fill_fields(
            ["a", "b"], secret=[False, False], pid=42, delay_ms=0
        )
        self.assertFalse(ok)
        self.assertEqual(why, "failed:0")
        self.assertEqual(
            [c for c in self.calls if c[0] == "clip"],
            [("clip", "a"), ("clip", "ORIGINAL")],
        )


if __name__ == "__main__":
    unittest.main()


class ResetSecret(unittest.TestCase):
    def test_reset_asks_for_the_secret_field(self):
        from types import SimpleNamespace

        from thistelles import main

        seen = []
        app = SimpleNamespace(_ask_secret=lambda label, ref: seen.append((label, ref)) or True)
        fields = [
            {"label": "账号", "kind": "text"},
            {"label": "密码", "kind": "secret", "ref": "form:x:密码"},
        ]
        self.assertTrue(main.VoiceInputApp.reset_form_secret(app, fields))
        self.assertEqual(seen, [("密码", "form:x:密码")])


class CommitForm(unittest.TestCase):
    """commit_form 只做两件事：把密码换成 Keychain 里的值，然后交给 fill_fields。"""

    def test_secret_comes_from_keychain(self):
        from types import SimpleNamespace

        from thistelles import main

        calls = {}
        orig_fill = main.ins.fill_fields
        main.ins.fill_fields = lambda values, **kw: (
            calls.update(values=values, secret=kw.get("secret")) or (True, "ok")
        )
        self.addCleanup(lambda: setattr(main.ins, "fill_fields", orig_fill))

        import thistelles.keychain as kc

        orig_kc = kc.get
        kc.get = lambda ref: "p@ss" if ref == "login" else None
        self.addCleanup(lambda: setattr(kc, "get", orig_kc))

        app = SimpleNamespace(
            _config={"paste_delay_ms": 0},
            _front_app_pid=lambda: 42,
            _queue=SimpleNamespace(put=lambda *_: None),
        )
        fields = [
            {"label": "账号", "kind": "text"},
            {"label": "密码", "kind": "secret", "ref": "login"},
        ]
        main.VoiceInputApp.commit_form(app, fields, ["acct", ""], [False, True], None, 42)
        self.assertEqual(calls["values"], ["acct", "p@ss"])
        self.assertEqual(calls["secret"], [False, True])


if __name__ == "__main__":
    unittest.main()
