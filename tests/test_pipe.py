import os
import tempfile
import unittest

from thistelles import pipe


class PipeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._orig = (pipe.DATA_DIR, pipe.LEDGER_FILE, pipe.PHRASES_FILE, pipe.LEDGER_LIMIT)
        pipe.DATA_DIR = self._tmp
        pipe.LEDGER_FILE = os.path.join(self._tmp, "ledger.json")
        pipe.PHRASES_FILE = os.path.join(self._tmp, "phrases.json")

    def tearDown(self):
        pipe.DATA_DIR, pipe.LEDGER_FILE, pipe.PHRASES_FILE, pipe.LEDGER_LIMIT = self._orig

    def test_normalize_folds_space_and_case(self):
        self.assertEqual(pipe.normalize("  Ｈｅｌｌｏ \n World "), "hello world")

    def test_record_skips_blank_and_trims(self):
        pipe.record("   ", "voice")
        pipe.record("  hello there  ", "voice")
        self.assertEqual([e["text"] for e in pipe.load_ledger()], ["hello there"])

    def test_ledger_keeps_newest_and_caps(self):
        pipe.LEDGER_LIMIT = 2
        for text in ("a phrase long enough", "b phrase long enough", "c phrase long enough"):
            pipe.record(text, "voice")
        self.assertEqual(
            [e["text"] for e in pipe.load_ledger()],
            ["c phrase long enough", "b phrase long enough"],
        )

    def test_corrupt_files_are_empty(self):
        with open(pipe.LEDGER_FILE, "w", encoding="utf-8") as f:
            f.write("{")
        with open(pipe.PHRASES_FILE, "w", encoding="utf-8") as f:
            f.write('"nope"')
        self.assertEqual(pipe.load_ledger(), [])
        self.assertEqual(pipe.load_phrases(), [])

    def test_exact_repetition_ripens_at_three(self):
        text = "帮我把这段话改短一点"
        entries = [{"text": text}, {"text": text}]
        self.assertFalse(pipe.can_ripen(text, entries, []))
        entries.append({"text": text})
        self.assertTrue(pipe.can_ripen(text, entries, []))
        self.assertFalse(pipe.can_ripen("短", entries, []))

    def test_near_duplicate_counts_only_after_two_exact(self):
        exact = "please rewrite this function carefully"
        near = "please rewrite this function carefuly"
        self.assertEqual(pipe.repetition([{"text": exact}, {"text": near}], exact), 1)
        self.assertGreaterEqual(
            pipe.repetition([{"text": exact}, {"text": exact}, {"text": near}], exact),
            3,
        )

    def test_ripen_is_confirmed_and_case_insensitive(self):
        text = "please rewrite this function carefully"
        for _ in range(3):
            pipe.record(text, "voice")
        self.assertEqual(pipe.load_phrases(), [])
        self.assertTrue(pipe.can_ripen(text))
        self.assertTrue(pipe.ripen(text, "Cursor"))
        self.assertFalse(pipe.ripen(text, "Cursor"))
        pipe.record("Please rewrite this function carefully", "slip", "id", "Mail")
        phrase = pipe.load_phrases()[0]
        self.assertEqual(phrase["uses"], 1)
        # 最近使用的应用排在前面，结刺时记下的 Cursor 仍保留。
        self.assertEqual(phrase["apps"], ["Mail", "Cursor"])

    def test_bias_keeps_short_thorns_only(self):
        self.assertTrue(pipe.ripen("Thistelles"))
        self.assertTrue(pipe.ripen("x" * 40))
        self.assertTrue(pipe.ripen("第一行\n第二行"))
        terms = pipe.bias_terms()
        self.assertEqual(terms, ["Thistelles"])

    def test_suggest_prefers_current_app_and_does_not_filter_writing(self):
        phrases = [
            {"text": "alpha phrase here", "uses": 9, "apps": ["Mail"]},
            {"text": "beta phrase here", "uses": 1, "apps": ["Cursor"]},
        ]
        ranked = pipe.suggest("", "Cursor", [], phrases)
        self.assertEqual(ranked[0]["text"], "beta phrase here")

        writing = "beta\n继续写一整段，不要把它当成搜索"
        again = pipe.suggest(writing, "", [], phrases)
        self.assertEqual(
            [row["text"] for row in again if row["kind"] == "thorn"],
            ["alpha phrase here", "beta phrase here"],
        )

        found = pipe.suggest("beta", "", [], phrases)
        self.assertEqual([row["text"] for row in found], ["beta phrase here"])

    def test_suggest_offers_a_repeated_draft_once(self):
        text = "say this again please"
        entries = [{"text": text}] * 3
        rows = pipe.suggest(text, "", entries, [])
        self.assertEqual(rows[0]["kind"], "offer")
        self.assertTrue(rows[0]["ripe"])
        kept = pipe.suggest(text, "", entries, [{"text": text, "uses": 0, "apps": []}])
        self.assertTrue(all(row["kind"] != "offer" for row in kept))

    def test_suggest_caps_rows(self):
        phrases = [
            {"text": f"phrase number {i} ready", "uses": i, "apps": []}
            for i in range(10)
        ]
        rows = pipe.suggest("", "", [], phrases)
        self.assertLessEqual(len(rows), pipe.ROW_CAP)
        self.assertLessEqual(sum(row["kind"] == "thorn" for row in rows), pipe.THORN_CAP)

    def test_complete_appends_a_sent_prefix(self):
        self.assertEqual(pipe.complete(""), "")
        self.assertEqual(pipe.complete("  "), "")
        entries = [{"text": "帮我把这段话改短一点"}, {"text": "帮我换个说法"}]
        phrases = [{"text": "帮我把这段话改短一点，再列三点", "uses": 2}]
        self.assertEqual(
            pipe.complete("帮我把这段", entries, phrases),
            "话改短一点，再列三点",
        )
        self.assertEqual(pipe.complete("帮我把这段话改短一点，再列三点", entries, phrases), "")
        self.assertEqual(pipe.complete("hello", [{"text": "Hello there"}], []), " there")

    def test_export_includes_uses(self):
        self.assertEqual(pipe.export_text(), "")
        pipe.ripen("Thistelles", "Cursor")
        text = pipe.export_text("Thorns")
        self.assertIn("Thorns", text)
        self.assertIn("Thistelles", text)
        self.assertIn("×0", text)


if __name__ == "__main__":
    unittest.main()
