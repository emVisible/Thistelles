import os
import tempfile
import unittest
import zipfile

from thistelles import profile_pack as pack


class ProfilePackTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.src = os.path.join(self._tmp, "src")
        self.dst = os.path.join(self._tmp, "dst")
        os.makedirs(self.src)
        os.makedirs(self.dst)

    def _write(self, name, text):
        with open(os.path.join(self.src, name), "w", encoding="utf-8") as f:
            f.write(text)

    def _write_all(self):
        for i, name in enumerate(pack.ALLOWED_FILES):
            self._write(name, f"content-{i}-{name}")

    def test_roundtrip_all_six(self):
        self._write_all()
        zip_path = os.path.join(self._tmp, "backup.zip")
        exported = pack.export_zip(zip_path, data_dir=self.src)
        self.assertEqual(sorted(exported), sorted(pack.ALLOWED_FILES))

        imported = pack.import_zip(zip_path, data_dir=self.dst)
        self.assertEqual(sorted(imported), sorted(pack.ALLOWED_FILES))
        for name in pack.ALLOWED_FILES:
            with open(os.path.join(self.dst, name), encoding="utf-8") as f:
                self.assertEqual(
                    f.read(), f"content-{pack.ALLOWED_FILES.index(name)}-{name}"
                )

    def test_export_skips_non_allowed_files(self):
        self._write("config.json", "cfg")
        self._write("app.log", "noise")
        self._write("snippets.md", "snip")
        zip_path = os.path.join(self._tmp, "backup.zip")
        exported = pack.export_zip(zip_path, data_dir=self.src)
        self.assertEqual(sorted(exported), ["config.json", "snippets.md"])
        with zipfile.ZipFile(zip_path) as zf:
            self.assertEqual(sorted(zf.namelist()), ["config.json", "snippets.md"])

    def test_missing_files_are_not_deleted(self):
        self._write("config.json", "new-config")
        self._write("ledger.json", "new-ledger")
        zip_path = os.path.join(self._tmp, "backup.zip")
        pack.export_zip(zip_path, data_dir=self.src)

        # 本地有、zip 里没有的文件必须原样保留
        with open(os.path.join(self.dst, "history.json"), "w", encoding="utf-8") as f:
            f.write("local-history")
        with open(os.path.join(self.dst, "phrases.json"), "w", encoding="utf-8") as f:
            f.write("local-phrases")

        imported = pack.import_zip(zip_path, data_dir=self.dst)
        self.assertEqual(sorted(imported), ["config.json", "ledger.json"])
        with open(os.path.join(self.dst, "history.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "local-history")
        with open(os.path.join(self.dst, "phrases.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "local-phrases")

    def test_path_traversal_entries_are_dropped(self):
        zip_path = os.path.join(self._tmp, "evil.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("../escape.json", "bad")
            zf.writestr("nested/config.json", "bad")
            zf.writestr("..\\config.json", "bad")
            zf.writestr("config.json", "good")
            zf.writestr("app.log", "noise")

        imported = pack.import_zip(zip_path, data_dir=self.dst)
        self.assertEqual(imported, ["config.json"])
        # 目录外没有被写出任何东西
        self.assertFalse(os.path.exists(os.path.join(self._tmp, "escape.json")))
        with open(os.path.join(self.dst, "config.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "good")
        self.assertFalse(os.path.exists(os.path.join(self.dst, "app.log")))

    def test_empty_zip_fails_without_touching_dir(self):
        with open(os.path.join(self.dst, "config.json"), "w", encoding="utf-8") as f:
            f.write("untouched")
        before = sorted(os.listdir(self.dst))

        zip_path = os.path.join(self._tmp, "empty.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("app.log", "noise")
            zf.writestr("tmp/tmp.wav", "x")

        imported = pack.import_zip(zip_path, data_dir=self.dst)
        self.assertEqual(imported, [])
        self.assertEqual(sorted(os.listdir(self.dst)), before)
        with open(os.path.join(self.dst, "config.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "untouched")


class AppIconPathTest(unittest.TestCase):
    """两处提升都必须走同一个函数，且图标只来自包里的 AppIcon.icns。"""

    def test_palette_and_settings_share_helper(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "thistelles"
        for name in ("palette.py", "settings_window.py"):
            src = (root / name).read_text(encoding="utf-8")
            self.assertIn("app_icon.promote_to_regular()", src)
            self.assertNotIn("mic_idle.png", src)
            self.assertNotIn("applicationIconImage()", src)

    def test_helper_uses_bundle_appicon(self):
        import pathlib

        root = pathlib.Path(__file__).resolve().parent.parent / "thistelles"
        src = (root / "app_icon.py").read_text(encoding="utf-8")
        self.assertIn('pathForResource_ofType_(_ICON_NAME, _ICON_TYPE)', src)
        self.assertIn('_ICON_NAME = "AppIcon"', src)
        self.assertIn('_ICON_TYPE = "icns"', src)


if __name__ == "__main__":
    unittest.main()
