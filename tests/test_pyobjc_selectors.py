"""门禁：PyObjC 子类里不能有「会被误当成 selector」的私有方法。

事故（2026-12-03）：给 `SettingsPanel` 加了一个辅助方法

    def _showNotice(self, text): ...

导入 settings_window 时直接抛：

    objc.BadPrototypeError: '_showNotice' expects 0 arguments,
    <function SettingsPanel._showNotice ...> has 1 positional arguments

整个设置面板因此打不开，而 `main.py` 的导入冒烟测试**抓不到**——那是运行时
才触发的类体处理。

规则：PyObjC 处理类体时，把「带尾随下划线」的名字当 selector。`_foo` 这种
以下划线开头、又不以 `_` 结尾的方法也会被推断，而且推断成 **0 参数**；
一旦它有参数，类体处理就失败。

所以：NSObject 子类里，以下划线开头且不以 `_` 结尾的方法，必须 0 参数
（只有 self）。要带参数就提到模块级，或改名为 `foo_` 明确当 selector。
"""

import ast
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "thistelles"


def _pyobjc_classes(path: Path):
    """产出 (类名, 基类名列表, 类节点)。只看继承链里带 NSObject/Object 的。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        bases = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                bases.append(base.id)
            elif isinstance(base, ast.Attribute):
                bases.append(base.attr)
        yield node.name, bases, node


def _is_objc_class(bases: list[str]) -> bool:
    return any("NSObject" in b or b == "Object" for b in bases)


def _risky_methods(cls: ast.ClassDef):
    """会被 PyObjC 当成 0 参数 selector 的方法。

    规则来自 PyObjC 源码 `objc/_transform.py` 的 `default_selector()`：

        if name.startswith("__") and name.endswith("__"):
            return None                      # dunder 不是 selector
        if "_" in name[1:] and not name.endswith("_"):
            return None                      # 除首字母外还有下划线 → 不是 selector
        value = name.replace("_", ":")       # 否则当成 selector

    所以危险的是：`_camelCase` 这种「首下划线 + 驼峰」的名字——它首字母之外
    没有下划线，于是被当成 selector，且按 0 参数推断；一旦有参数，类体处理就抛
    BadPrototypeError。

    `_snake_case` 安全（含下划线），`foo_` 安全（明确 selector，PyObjC 按签名推断）。
    """
    for item in cls.body:
        if not isinstance(item, ast.FunctionDef):
            continue
        name = item.name
        if name.startswith("__") and name.endswith("__"):
            continue
        if name.startswith("_") and "_" not in name[1:] and not name.endswith("_"):
            positional = len(item.args.posonlyargs) + len(item.args.args)
            if positional > 1:  # self + 至少一个
                yield item.lineno, name, positional


class NoAccidentalSelectors(unittest.TestCase):
    def test_no_single_underscore_method_with_args(self):
        offenders = []
        for path in sorted(PACKAGE.glob("*.py")):
            for cls_name, bases, cls in _pyobjc_classes(path):
                if not _is_objc_class(bases):
                    continue
                for lineno, name, argc in _risky_methods(cls):
                    offenders.append(
                        f"{path.name}:{lineno} {cls_name}.{name}(self + {argc - 1} args)"
                    )
        self.assertEqual(
            offenders,
            [],
            "以下方法会被 PyObjC 当成 0 参数 selector，导入类时直接抛 "
            "BadPrototypeError（设置面板会打不开）。请提到模块级，或改名成 foo_：\n  "
            + "\n  ".join(offenders),
        )

    def test_settings_window_actually_imports(self):
        """比静态检查更直接：真的导入一次。

        这条是事故的原始现场——`import main` 能过，`import settings_window` 挂。
        """
        import importlib
        import sys

        sys.path.insert(0, str(REPO))
        for name in ("thistelles.settings_window", "thistelles.palette"):
            importlib.import_module(name)

    def test_settings_panel_can_close(self):
        """无边框窗口没有 closable mask，performClose_ 关不掉；必须直接 close。"""
        import sys

        sys.path.insert(0, str(REPO))
        from thistelles.testing import init_test_app
        app = init_test_app()
        from thistelles import config
        from thistelles.settings_window import SettingsPanel

        class _H:
            def config_get(self, key, default=None):
                return config.DEFAULTS.get(key, default)

            def apply_config(self, *a, **k):
                pass

            def suspend_global_hotkeys(self):
                pass

            def resume_global_hotkeys(self):
                pass

            def version_string(self):
                return "test"

        panel = SettingsPanel.alloc().initWithApp_(_H())
        panel.show()
        self.assertIsNotNone(panel.window)
        panel.closePressed_(None)
        # 窗口留着复用，但必须真的下屏，并且能再打开。
        self.assertFalse(panel.window.isVisible())
        panel.show()
        self.assertTrue(panel.window.isVisible())

    def test_settings_panel_actually_builds(self):
        """导入还不够——必须真的建一次窗口。

        事故有两层：第一层是 import 挂（BadPrototypeError），修完之后还有第二层
        ——`_build_window` 里用了一个没导入的常量 `NSTextAlignmentCenter`，
        要到用户点开设置才炸。**只测 import 会漏掉第二层。**

        这条测试真的把面板建出来，并断言权限行与 Map 快捷键行都在。
        """
        import sys

        sys.path.insert(0, str(REPO))
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        app = init_test_app()  # accessory：不进 Dock，也不需要前台

        from thistelles import config
        from thistelles.settings_window import SettingsPanel

        class _FakeHost:
            def config_get(self, key, default=None):
                return config.DEFAULTS.get(key, default)

            def apply_config(self, *a, **k):
                pass

            def suspend_global_hotkeys(self):
                pass

            def resume_global_hotkeys(self):
                pass

            def version_string(self):
                return "test"

        panel = SettingsPanel.alloc().initWithApp_(_FakeHost())
        panel.show()
        try:
            self.assertIsNotNone(panel.window)
            panel._show_section("权限")
            # 两行权限必须都在：辅助功能与屏幕录制是两种不同的权限
            self.assertIn("辅助功能", panel.axStatus.stringValue())
            self.assertIn("屏幕录制", panel.screenStatus.stringValue())
            # Map 快捷键行必须建出来
            self.assertTrue(panel.mapField.stringValue())
        finally:
            panel.window.close()


if __name__ == "__main__":
    unittest.main()
