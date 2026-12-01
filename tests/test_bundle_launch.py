import importlib.util
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "packaging" / "sitecustomize.py"
_spec = importlib.util.spec_from_file_location("bundle_launch", _PATH)
bundle_launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bundle_launch)

BIN = "/Applications/Thistelles.app/Contents/MacOS/PythonRuntime"
VENV = "/Users/young/.local/share/uv/tools/thistelles/bin/python3"


class BundleLaunchTest(unittest.TestCase):
    def test_launch_services_starts_the_app(self):
        self.assertTrue(bundle_launch.should_launch([BIN], BIN, None))

    def test_borrowed_interpreter_does_not_start_the_app(self):
        self.assertFalse(bundle_launch.should_launch([BIN, "-c", "print(1)"], BIN, None))
        self.assertFalse(bundle_launch.should_launch([BIN, "-"], BIN, None))
        self.assertFalse(bundle_launch.should_launch([BIN, "script.py"], BIN, None))

    def test_child_and_cli_do_not_start_the_app(self):
        self.assertFalse(bundle_launch.should_launch([BIN], BIN, "1"))
        self.assertFalse(bundle_launch.should_launch([VENV, "-c", "x"], VENV, None))
        self.assertFalse(bundle_launch.should_launch([VENV], VENV, None))


if __name__ == "__main__":
    unittest.main()
