"""投递路由（ADR 020）与焦点恢复。

两条都属于「错了会出事」而不是「错了只是不够快」：
- 路由猜错会把话粘进密码框；
- 焦点恢复到错的实例，用户看到的是「投递没了」。
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _cfg():
    import sys

    sys.path.insert(0, str(ROOT))
    from thistelles import config

    return config


class RouteFor(unittest.TestCase):
    def setUp(self):
        self.config = _cfg()

    def test_known_bundle_uses_its_route(self):
        cfg = {"output_mode": "paste", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.apple.Terminal"), "clipboard")

    def test_unknown_bundle_falls_back_to_global(self):
        cfg = {"output_mode": "both", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.example.unknown"), "both")

    def test_empty_bundle_falls_back(self):
        cfg = {"output_mode": "paste", "app_routes": {"a": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, ""), "paste")

    def test_invalid_route_value_falls_back(self):
        # 手改 config.json 写了个错值，不能让它把投递搞坏
        cfg = {"output_mode": "paste", "app_routes": {"a": "not-a-mode"}}
        self.assertEqual(self.config.route_for(cfg, "a"), "paste")

    def test_missing_routes_table_is_tolerated(self):
        self.assertEqual(self.config.route_for({"output_mode": "both"}, "a"), "both")
        self.assertEqual(self.config.route_for({"output_mode": "both", "app_routes": None}, "a"), "both")

    def test_no_fuzzy_matching(self):
        # bundle id 精确匹配：前缀/子串都不能命中，猜错的代价太大
        cfg = {"output_mode": "paste", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.apple"), "paste")
        self.assertEqual(self.config.route_for(cfg, "com.apple.Terminal.helper"), "paste")

    def test_defaults_ship_safe_routes(self):
        routes = self.config.DEFAULTS["app_routes"]
        # 终端只复制不粘贴：粘完自动执行有风险
        self.assertEqual(routes.get("com.apple.Terminal"), "clipboard")
        self.assertEqual(routes.get("com.googlecode.iterm2"), "clipboard")

    def test_defaults_routes_are_literal(self):
        # tests/test_wiring.py 用 ast.literal_eval 解析 DEFAULTS；
        # 换成 dict(...) 或变量引用会让那个守卫 KeyError
        tree = ast.parse((ROOT / "thistelles" / "config.py").read_text(encoding="utf-8"))
        found = False
        for node in tree.body:
            if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)):
                continue
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "DEFAULTS":
                    parsed = ast.literal_eval(node.value)
                    self.assertIsInstance(parsed["app_routes"], dict)
                    found = True
        self.assertTrue(found, "DEFAULTS 必须是模块级字面量字典")


class FocusRestore(unittest.TestCase):
    """焦点恢复必须优先用 pid，bundle 只是降级。"""

    def setUp(self):
        self.src = (ROOT / "thistelles" / "palette.py").read_text(encoding="utf-8")

    def test_captures_pid(self):
        self.assertIn("_target_pid", self.src)
        self.assertIn("front_app_pid", self.src)

    def test_pid_is_checked_before_bundle(self):
        # 只按 bundle 找会激活同应用的另一实例；顺序错了这个 bug 就回来了。
        # 用 AST 而不是 grep：`if False and pid:` 这类短路能让文本匹配照样通过。
        tree = ast.parse(self.src)
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_activate_target"
        )
        # 找所有 if 测试里出现的 processIdentifier 与 bundleIdentifier
        pid_guards, bundle_guards = [], []
        for node in ast.walk(fn):
            if not isinstance(node, ast.If):
                continue
            names = {n.attr for n in ast.walk(node.test) if isinstance(n, ast.Attribute)}
            if "processIdentifier" in names:
                pid_guards.append(node.lineno)
            if "bundleIdentifier" in names:
                bundle_guards.append(node.lineno)
        self.assertTrue(pid_guards, "必须在 if 条件里真的比对 pid")
        self.assertTrue(bundle_guards, "必须有 bundle 降级分支")
        self.assertLess(min(pid_guards), min(bundle_guards), "pid 分支必须先于 bundle 分支")

    def test_pid_branch_is_not_short_circuited(self):
        # 防 `if False and pid:` 这类短路。
        # 判据：函数里不能出现「布尔常量直接参与 and/or」。
        # 注意排除 `x is False` 这种正常比较——那是 Compare，不是 BoolOp。
        tree = ast.parse(self.src)
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_activate_target"
        )
        for node in ast.walk(fn):
            if not isinstance(node, ast.BoolOp):
                continue
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, bool):
                    self.fail(
                        f"第 {node.lineno} 行有布尔常量直接参与 and/or，"
                        "pid 分支可能被短路"
                    )

    def test_pid_variable_is_read_in_a_condition(self):
        tree = ast.parse(self.src)
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_activate_target"
        )
        # `if pid:` 必须真的存在——否则 pid 只被赋值不判空，0 会走进匹配循环
        guards = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.If)
            and isinstance(n.test, ast.Name)
            and n.test.id == "pid"
        ]
        self.assertTrue(guards, "必须有 `if pid:` 判空守卫")


if __name__ == "__main__":
    unittest.main()
