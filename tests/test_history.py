import os
import tempfile
import unittest

from thistelles import history as hist
from thistelles import paths


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)

    def tearDown(self):
        paths.set_root(None)

    def test_add_orders_newest_first(self):
        hist.add("first", 10)
        hist.add("second", 10)
        texts = [e["text"] for e in hist.load()]
        self.assertEqual(texts, ["second", "first"])

    def test_limit_trims_oldest(self):
        for i in range(5):
            hist.add(f"m{i}", 3)
        self.assertEqual(len(hist.load()), 3)

    def test_toggle_pin_roundtrip(self):
        hist.add("target", 10)
        state = hist.toggle_pin("target")
        self.assertTrue(state)
        entries = hist.load()
        self.assertTrue(entries[0]["pinned"])
        state = hist.toggle_pin("target")
        self.assertFalse(state)
        self.assertNotIn("pinned", hist.load()[0])

    def test_toggle_pin_unknown_text(self):
        self.assertIsNone(hist.toggle_pin("ghost"))

    def test_pinned_survive_limit_trim(self):
        hist.add("keep-me", 2)
        hist.toggle_pin("keep-me")
        for i in range(5):
            hist.add(f"filler-{i}", 2)
        texts = [e["text"] for e in hist.load()]
        self.assertIn("keep-me", texts)
        self.assertEqual(len(texts), 2)

    def test_ordered_puts_pinned_first(self):
        hist.add("a", 10)
        hist.add("b", 10)
        hist.toggle_pin("a")
        ordered_texts = [e["text"] for e in hist.ordered()]
        self.assertEqual(ordered_texts, ["a", "b"])

    def test_rich_send_records_its_text(self):
        """带图的送出也要进历史。

        `commit_palette_rich` 绕过 `_output_text`，所以图片 + 文字一起送时
        文字部分原来根本不记——看起来就像「有图片时 history 失效」。
        """
        from types import SimpleNamespace

        from thistelles.main import VoiceInputApp

        fake = SimpleNamespace(_config={"history_limit": 10}, _last_text="")
        VoiceInputApp._note_history(fake, "带图的说明文字")
        self.assertEqual(hist.load()[0]["text"], "带图的说明文字")
        self.assertEqual(fake._last_text, "带图的说明文字")

        VoiceInputApp._note_history(fake, "")
        self.assertEqual(len(hist.load()), 1, "空文本不该占一条历史")

    def test_export_writes_all_entries(self):
        hist.add("one", 10)
        hist.add("two", 10)
        hist.toggle_pin("two")
        path = os.path.join(self._tmp, "export.txt")
        count = hist.export_to(path)
        self.assertEqual(count, 2)
        content = open(path, encoding="utf-8").read()
        # 第一个块是置顶条目（带 📌），且整体顺序置顶优先
        first_block = content.split("\n\n")[0]
        self.assertIn("two", first_block)
        self.assertIn("📌", first_block.splitlines()[0])
        self.assertIn("one", content)
        self.assertLess(content.index("two"), content.index("one"))

    def test_corrupt_file_returns_empty(self):
        with open(paths.history_file(), "w") as f:
            f.write("not json")
        self.assertEqual(hist.load(), [])


    def test_zero_limit_keeps_everything(self):
        """0 = 不限制。开发/测试期历史被静默裁掉比文件变大糟糕得多。"""
        for i in range(150):
            hist.add(f"第{i}条", 0)
        self.assertEqual(len(hist.load()), 150)

    def test_limit_still_works_when_set(self):
        for i in range(120):
            hist.add(f"第{i}条", 100)
        self.assertEqual(len(hist.load()), 100)

    def test_pinned_never_dropped_even_at_limit(self):
        hist.add("置顶的", 100)
        hist.pin(0) if hasattr(hist, "pin") else None
        # 直接改 pinned 标记，绕开可能的 API 差异
        entries = hist.load()
        entries[0]["pinned"] = True
        hist._save(entries)
        for i in range(105):
            hist.add(f"第{i}条", 100)
        kept = hist.load()
        self.assertTrue(any(e.get("pinned") for e in kept), "置顶项不该被裁掉")


if __name__ == "__main__":
    unittest.main()
