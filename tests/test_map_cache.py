"""截图缓存：落盘、可列出、按总大小清理、索引原子更新。

每条测试对应一个具体风险：
- 索引损坏 → Map 不能因此瘫痪
- 写一半崩 → 不能留下半个 index.json
- 清理按条数 → 体积不可预测（改按总大小）
- 文件名含中文 → 不能变成乱码或空串
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import paths  # noqa: E402
from thistelles.map import cache  # noqa: E402


class CacheTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)

    def tearDown(self):
        paths.set_root(None)

    def _record(self, name, size=100, when=None):
        return cache.record(
            b"x" * size,
            app="Xcode",
            window_title=name,
            width=100,
            height=50,
            regions=4,
            text_rows=17,
            when=when,
        )


class Filenames(CacheTest):
    def test_has_timestamp_and_app(self):
        name = cache.make_filename("Xcode", "Podfile", datetime(2026, 12, 3, 21, 42, 11))
        self.assertTrue(name.startswith("2026-12-03T21-42-11_"))
        self.assertIn("Xcode", name)
        self.assertTrue(name.endswith(".png"))

    def test_chinese_title_is_kept(self):
        # 用拼音 slug 会让中文窗口名变成无意义字符串，所以保留中文。
        name = cache.make_filename("Warp", "终端 — 豹豹")
        self.assertIn("终端", name)

    def test_path_separators_are_stripped(self):
        name = cache.make_filename("A/B", "C:D\\E")
        self.assertNotIn("/", name.split("_", 1)[1].replace(".png", ""))
        self.assertNotIn("\\", name)
        self.assertNotIn(":", name)

    def test_empty_names_fall_back(self):
        name = cache.make_filename("", "")
        self.assertIn("unknown", name)


class Recording(CacheTest):
    def test_record_writes_file_and_index(self):
        entry = self._record("w1")
        self.assertIsNotNone(entry)
        self.assertTrue(entry.path().is_file())
        self.assertEqual(entry.path().stat().st_size, 100)
        self.assertEqual(entry.text_rows, 17)
        self.assertEqual(entry.regions, 4)

    def test_index_roundtrip(self):
        self._record("a")
        self._record("b")
        entries = cache.load_index()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].app, "Xcode")

    def test_record_failure_returns_none_not_raise(self):
        # 把 map 目录变成「父级是文件」，写入必失败
        paths.map_dir().parent.mkdir(parents=True, exist_ok=True)
        blocker = paths.map_dir()
        with open(blocker, "w") as f:
            f.write("not a dir")
        entry = self._record("x")
        self.assertIsNone(entry)  # 关键：不能抛，Map 还应继续出 DSL


class CorruptIndex(CacheTest):
    def test_bad_json_gives_empty(self):
        os.makedirs(paths.map_dir(), exist_ok=True)
        with open(paths.map_index(), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(cache.load_index(), [])

    def test_non_list_gives_empty(self):
        os.makedirs(paths.map_dir(), exist_ok=True)
        with open(paths.map_index(), "w", encoding="utf-8") as f:
            json.dump({"oops": 1}, f)
        self.assertEqual(cache.load_index(), [])

    def test_entry_missing_fields_is_skipped(self):
        os.makedirs(paths.map_dir(), exist_ok=True)
        with open(paths.map_index(), "w", encoding="utf-8") as f:
            json.dump([{"filename": "only-this.png"}], f)
        self.assertEqual(cache.load_index(), [])

    def test_recording_still_works_after_corruption(self):
        os.makedirs(paths.map_dir(), exist_ok=True)
        with open(paths.map_index(), "w", encoding="utf-8") as f:
            f.write("garbage")
        entry = self._record("after-corrupt")
        self.assertIsNotNone(entry)
        self.assertEqual(len(cache.load_index()), 1)


class Listing(CacheTest):
    def test_recent_is_newest_first(self):
        base = datetime(2026, 12, 3, 10, 0, 0)
        for i in range(3):
            self._record(f"w{i}", when=base + timedelta(minutes=i))
        got = cache.recent(limit=10)
        self.assertEqual([e.window_title for e in got], ["w2", "w1", "w0"])

    def test_recent_honours_limit(self):
        for i in range(5):
            self._record(f"w{i}")
        self.assertEqual(len(cache.recent(limit=2)), 2)


class Pruning(CacheTest):
    def test_prune_by_total_size_deletes_oldest(self):
        base = datetime(2026, 12, 3, 10, 0, 0)
        for i in range(4):
            self._record(f"w{i}", size=1000, when=base + timedelta(minutes=i))
        self.assertEqual(cache.total_bytes(), 4000)
        removed = cache.prune(max_bytes=2500)
        self.assertEqual(removed, 2)
        left = [e.window_title for e in cache.load_index()]
        self.assertEqual(left, ["w2", "w3"])

    def test_prune_noop_when_under_limit(self):
        self._record("a", size=100)
        self.assertEqual(cache.prune(max_bytes=10_000), 0)
        self.assertEqual(len(cache.load_index()), 1)

    def test_prune_ignores_missing_files(self):
        self._record("gone", size=100)
        os.unlink(paths.map_dir() / cache.load_index()[0].filename)
        self.assertEqual(cache.prune(max_bytes=0), 0)

    def test_total_bytes_reads_disk_not_index(self):
        self._record("a", size=500)
        # 盘上真实大小以文件为准
        self.assertEqual(cache.total_bytes(), 500)


class Clearing(CacheTest):
    def test_clear_removes_files_and_empties_index(self):
        self._record("a")
        self._record("b")
        removed = cache.clear()
        self.assertEqual(removed, 2)
        self.assertEqual(cache.load_index(), [])
        self.assertEqual(list(paths.map_dir().glob("*.png")), [])


class ConfigurableLocation(CacheTest):
    """主人要求：缓存位置可指定，方便用户管理。"""

    def test_moves_with_data_dir(self):
        self._record("a")
        self.assertTrue(str(paths.map_dir()).startswith(self._tmp))

        other = tempfile.mkdtemp()
        paths.set_root(other)
        self._record("b")
        self.assertTrue(str(paths.map_dir()).startswith(other))
        # 旧目录里的还在，新目录里的是新的
        self.assertEqual(len(cache.load_index()), 1)
        self.assertTrue(list(Path(self._tmp, "map").glob("*.png")))


class IndexFollowsDisk(CacheTest):
    """索引以磁盘为准：用户删图、放图，列表都要跟上。

    `map/` 是用户会随手清理的目录。索引若不同步，删完图列表里还挂着一堆
    打不开的条目，「方便管理」就是假的。
    """

    def test_deleted_file_disappears_from_index(self):
        self._record("a")
        self._record("b")
        self.assertEqual(len(cache.load_index()), 2)

        victim = cache.load_index()[0]
        os.unlink(paths.map_dir() / victim.filename)

        left = cache.load_index()
        self.assertEqual(len(left), 1)
        self.assertNotEqual(left[0].filename, victim.filename)

    def test_user_dropped_file_is_adopted(self):
        # 用户自己往 map/ 里放一张图（比如从别处拖来），列表里应该出现
        paths.ensure()
        os.makedirs(paths.map_dir(), exist_ok=True)
        stray = paths.map_dir() / "2026-01-01T00-00-00_Other_app.png"
        stray.write_bytes(b"x" * 50)

        names = [e.filename for e in cache.load_index()]
        self.assertIn(stray.name, names)

    def test_adopted_entry_has_reasonable_fields(self):
        os.makedirs(paths.map_dir(), exist_ok=True)
        stray = paths.map_dir() / "2026-01-01T00-00-00_App_Title.png"
        stray.write_bytes(b"x" * 123)
        entry = next(e for e in cache.load_index() if e.filename == stray.name)
        self.assertEqual(entry.app, "App")
        self.assertEqual(entry.bytes, 123)
        self.assertEqual(entry.source, "adopted")

    def test_index_lives_outside_map_dir(self):
        # 账本不该和货物堆在一起：用户清空 map/ 时不该连索引一起删
        self.assertNotEqual(paths.map_index().parent, paths.map_dir())
        self.assertTrue(str(paths.map_index()).startswith(self._tmp))


class SameNameNoDuplicates(CacheTest):
    def test_recording_same_name_twice_keeps_one_entry(self):
        when = datetime(2026, 12, 3, 10, 0, 0)
        self._record("same", when=when)
        self._record("same", when=when)
        self.assertEqual(len(cache.load_index()), 1)


if __name__ == "__main__":
    unittest.main()
