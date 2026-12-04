"""数据目录：单一来源 + 运行时解析 + 配置锚点。

三条不变式，每条都对应一次真实风险：
1. 改配置后立刻生效（不能 import 时定死）。
2. config.json 永远在默认目录（否则循环依赖，且用户找不到配置）。
3. 所有派生路径都跟着根目录走，不一散各的。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles import paths  # noqa: E402


class RootResolution(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        paths.set_root(None)  # 先确保干净

    def tearDown(self):
        paths.set_root(None)
        os.environ.pop(paths._ENV_OVERRIDE, None)

    def test_default_is_home_voice_input(self):
        self.assertEqual(paths.root(), Path.home() / ".voice-input")

    def test_set_root_pins(self):
        paths.set_root(self._tmp)
        self.assertEqual(paths.root(), Path(self._tmp))

    def test_env_override_beats_default_but_loses_to_pin(self):
        os.environ[paths._ENV_OVERRIDE] = self._tmp
        self.assertEqual(paths.root(), Path(self._tmp))
        other = tempfile.mkdtemp()
        paths.set_root(other)
        self.assertEqual(paths.root(), Path(other))

    def test_config_data_dir_is_used_when_no_pin(self):
        os.environ.pop(paths._ENV_OVERRIDE, None)
        target = tempfile.mkdtemp()
        with open(paths.config_path(), "w", encoding="utf-8") as f:
            json.dump({"data_dir": target}, f)
        try:
            self.assertEqual(paths.root(), Path(target))
        finally:
            os.unlink(paths.config_path())

    def test_blank_data_dir_means_default(self):
        os.environ.pop(paths._ENV_OVERRIDE, None)
        with open(paths.config_path(), "w", encoding="utf-8") as f:
            json.dump({"data_dir": "   "}, f)
        try:
            self.assertEqual(paths.root(), Path.home() / ".voice-input")
        finally:
            os.unlink(paths.config_path())

    def test_tilde_is_expanded(self):
        os.environ.pop(paths._ENV_OVERRIDE, None)
        with open(paths.config_path(), "w", encoding="utf-8") as f:
            json.dump({"data_dir": "~/some-direction"}, f)
        try:
            self.assertEqual(paths.root(), Path.home() / "some-direction")
        finally:
            os.unlink(paths.config_path())


class ConfigAnchor(unittest.TestCase):
    """config.json 不能被 data_dir 拖走——它是发现配置的锚点。"""

    def tearDown(self):
        paths.set_root(None)

    def test_config_path_ignores_root(self):
        other = tempfile.mkdtemp()
        paths.set_root(other)
        self.assertEqual(paths.config_path(), paths.DEFAULT_ROOT / paths.CONFIG_NAME)
        self.assertNotIn(other, str(paths.config_path()))

    def test_test_hook_can_move_config_anchor(self):
        # 只有测试会用它，避免写用户真实 config
        target = tempfile.mkdtemp()
        paths.set_root(target, config_dir=target)
        self.assertEqual(paths.config_path(), Path(target) / paths.CONFIG_NAME)


class DerivedPaths(unittest.TestCase):
    """所有派生路径必须跟着根目录走，不能各算各的（这就是那 11 处硬编码的病）。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        paths.set_root(self._tmp)

    def tearDown(self):
        paths.set_root(None)

    def test_every_named_path_lives_under_root(self):
        base = Path(self._tmp)
        named = {
            "history": paths.history_file(),
            "ledger": paths.ledger_file(),
            "phrases": paths.phrases_file(),
            "log": paths.log_file(),
            "corrections": paths.corrections_md(),
            "snippets": paths.snippets_db(),
            "lock": paths.lock_file(),
            "sounds": paths.sounds_dir(),
            "temp": paths.temp_dir(),
            "map": paths.map_dir(),
        }
        for name, p in named.items():
            self.assertTrue(
                str(p).startswith(str(base)), f"{name} 不在根目录下: {p}"
            )

    def test_following_root_change(self):
        first = Path(self._tmp)
        self.assertTrue(str(paths.history_file()).startswith(str(first)))
        other = tempfile.mkdtemp()
        paths.set_root(other)
        self.assertTrue(str(paths.history_file()).startswith(other))
        self.assertFalse(str(paths.history_file()).startswith(str(first)))

    def test_ensure_creates_dir(self):
        created = paths.ensure()
        self.assertTrue(created.is_dir())

    def test_path_does_not_create_dir(self):
        # 只算路径不该有副作用
        nested = paths.path("a", "b", "c.txt")
        self.assertFalse(nested.parent.exists())

    def test_map_index_is_outside_map_dir(self):
        # 账本不与货物同处：用户清空 map/ 时不该连索引一起删，
        # 也不该把索引误当成一张图。
        self.assertNotEqual(paths.map_index().parent, paths.map_dir())
        self.assertEqual(paths.map_index().parent, paths.root())


if __name__ == "__main__":
    unittest.main()
