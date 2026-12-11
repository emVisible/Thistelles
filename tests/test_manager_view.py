"""管理列表：模板/片段切换、行打开、删除回调。"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _have_appkit():
    try:
        import AppKit  # noqa: F401
        return True
    except ImportError:
        return False


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class ManagerList(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        from thistelles import paths
        paths.set_root(self._tmp)
        from thistelles import templates as tpl
        tpl.seed_builtin()
        self.addCleanup(lambda: paths.set_root(None))

    def test_list_and_open(self):
        from thistelles.manager_view import ManagerView

        seen = []
        m = ManagerView(
            lambda kind, key: seen.append((kind, key)),
            lambda kind, subtype=None: None,
            lambda kind, key: None,
            lambda: None,
        )
        m.build(380, 600)
        self.assertGreaterEqual(len(m._rows), 4)  # 3 文本 + 1 表单
        m.rowPressed_(m._rows[0])
        self.assertEqual(seen[0][0], "template")

        m.kind = "snippet"
        m.refresh()
        self.assertEqual(m._rows, [])  # 测试库没有片段


if __name__ == "__main__":
    unittest.main()
