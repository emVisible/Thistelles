"""投递路由（ADR 020）与焦点恢复。

两条都属于「错了会出事」而不是「错了只是不够快」：
- 路由猜错会把话粘进密码框；
- 焦点恢复到错的实例，用户看到的是「投递没了」。
"""

import ast
import textwrap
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


class TargetMode(unittest.TestCase):
    """bundle id + config → 本次投递方式（面板标题与「再次插入」共用 route_for）。"""

    def setUp(self):
        self.config = _cfg()

    def test_terminal_route_is_clipboard(self):
        # 预置路由里 Terminal 是 clipboard：标题与投递都据此，绝不粘进终端。
        cfg = {"output_mode": "paste", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.apple.Terminal"), "clipboard")

    def test_terminal_uses_shipped_default_routes(self):
        # 真实出厂配置下，Terminal 也必须落在「仅复制」。
        cfg = {
            "output_mode": self.config.DEFAULTS["output_mode"],
            "app_routes": self.config.DEFAULTS["app_routes"],
        }
        self.assertEqual(self.config.route_for(cfg, "com.apple.Terminal"), "clipboard")

    def test_unknown_bundle_falls_back_to_global(self):
        cfg = {"output_mode": "both", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.example.unknown"), "both")

    def test_empty_bundle_falls_back_to_global(self):
        cfg = {"output_mode": "clipboard", "app_routes": {"com.apple.Terminal": "paste"}}
        self.assertEqual(self.config.route_for(cfg, ""), "clipboard")

    def test_still_no_fuzzy_match(self):
        cfg = {"output_mode": "paste", "app_routes": {"com.apple.Terminal": "clipboard"}}
        self.assertEqual(self.config.route_for(cfg, "com.apple.Terminal.helper"), "paste")
        self.assertEqual(self.config.route_for(cfg, "com.apple"), "paste")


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


class HeaderAndReinsertWiring(unittest.TestCase):
    """面板标题要读本次目标的路由，「再次插入」也要真的接上。

    两条都是「说了/点了却没关系」的静默错误，只靠文本匹配容易漏，
    所以用 AST 看调用与参数，而不是看哪个词出现过。
    """

    def setUp(self):
        self.main_src = (ROOT / "thistelles" / "main.py").read_text(encoding="utf-8")
        self.palette_src = (ROOT / "thistelles" / "palette.py").read_text(encoding="utf-8")

    def _fn(self, src, name):
        tree = ast.parse(src)
        return next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == name
        )

    def test_mode_text_routes_by_target_bundle(self):
        # 标题不能再只读全局 output_mode：必须把本次目标的 bundle 交给 route_for。
        fn = self._fn(self.palette_src, "_mode_text")
        calls = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "route_for"
        ]
        self.assertTrue(calls, "_mode_text 必须调用 config.route_for 查本次目标的路由")
        self.assertGreaterEqual(len(calls[0].args), 2, "route_for 必须同时收到配置与 bundle")

        # 第二个实参应源自 self._target：允许直接写，也允许先落到局部变量。
        bundle_arg = ast.unparse(calls[0].args[1])
        from_target = {name for name, _ in self._assignments_from_target(fn)}
        self.assertTrue(
            "_target" in bundle_arg or bundle_arg in from_target,
            f"第二个参数应源自 self._target，实际: {bundle_arg}",
        )

    @staticmethod
    def _assignments_from_target(fn):
        """列出 `x = <含 self._target 的表达式>` 这类赋值：(目标名, 源文本)。"""
        out = []
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and "self._target" in ast.unparse(node.value):
                for t in node.targets:
                    out.append((ast.unparse(t), ast.unparse(node.value)))
        return out

    def test_reinsert_uses_route_for_and_bypasses_ledgers(self):
        # 重投按后台应用路由，且不能再写历史/记账（否则点两下就多两条）。
        fn = self._fn(self.main_src, "_on_history_reinsert")
        attr_calls = {
            n.func.attr for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        }
        self.assertIn("route_for", attr_calls, "重投必须走 config.route_for")
        self.assertIn("deliver", attr_calls, "重投必须调用 inserter.deliver")
        self.assertNotIn("add", attr_calls, "重投不得写历史")
        self.assertNotIn("record", attr_calls, "重投不得记账")
        # deliver 的模式参数必须来自 route_for 的结果，而不是再来一遍全局读
        deliver = next(
            n for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "deliver"
        )
        self.assertGreaterEqual(len(deliver.args), 2)
        self.assertEqual(ast.unparse(deliver.args[1]), "mode")

    def test_reinsert_item_is_disabled_without_last_text(self):
        # 没有上一段文字时必须置灰：set_callback(None) 才会禁用。
        fn = self._fn(self.main_src, "_rebuild_history")
        reinsert_calls = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "set_callback"
            and isinstance(n.func.value, ast.Attribute)
            and n.func.value.attr == "_history_reinsert_item"
        ]
        self.assertTrue(reinsert_calls, "历史菜单必须挂上再次插入项的回调")
        test = ast.unparse(reinsert_calls[0].args[0])
        self.assertIn("_last_text", test, f"回调应随 _last_text 有无切换，实际: {test}")


class HonestNotifications(unittest.TestCase):
    """投递失败不能再说「未识别到语音」。"""

    def setUp(self):
        self.src = (ROOT / "thistelles" / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(self.src)
        output = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "_output_text"
        )
        # _output_text 里唯一的 worker；重新解析代码段，单独取它的 AST
        worker_src = next(
            ast.get_source_segment(self.src, n)
            for n in output.body
            if isinstance(n, ast.FunctionDef) and n.name == "worker"
        )
        self.worker = ast.parse(textwrap.dedent(worker_src)).body[0]

    def test_deliver_worker_never_queues_notify_fail(self):
        # notify_fail 只留给「没识别到语音」；线程异常/粘贴失败另走一条。
        for node in ast.walk(self.worker):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr == "put" and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Tuple) and arg.elts:
                    first = arg.elts[0]
                    if isinstance(first, ast.Constant):
                        self.assertNotEqual(
                            first.value, "notify_fail",
                            "投递线程不得再发 notify_fail（那是听写未识别的文案）",
                        )

    def test_deliver_worker_queues_insert_failed(self):
        queued = set()
        for node in ast.walk(self.worker):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "put" and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Tuple) and arg.elts and isinstance(arg.elts[0], ast.Constant):
                    queued.add(arg.elts[0].value)
        self.assertIn("notify_insert_failed", queued)

    def test_insert_failed_strings_exist_in_both_locales(self):
        tree = ast.parse(self.src)
        strings = None
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id == "UI_STRINGS":
                        strings = ast.literal_eval(node.value)
        self.assertIsNotNone(strings)
        for loc in ("zh-CN", "en-US"):
            self.assertIn("notify_insert_failed", strings[loc])


if __name__ == "__main__":
    unittest.main()
