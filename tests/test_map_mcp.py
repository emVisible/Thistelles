"""MCP 协议：三个方法、两类错误、NOTHING 到 stdout 以外。

最关键的一条：**工具失败是正常结果（isError），不是协议错误**。
混了它们会让模型看不到失败原因，只收到一个 JSON-RPC 异常。
"""

import io
import json
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map import mcp_server as mcp  # noqa: E402


def call(method, params=None, req_id=1):
    msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return mcp.handle(msg)


class Handshake(unittest.TestCase):
    def test_initialize_returns_protocol_and_capabilities(self):
        r = call("initialize", {"protocolVersion": "2024-11-05"})
        self.assertEqual(r["result"]["protocolVersion"], mcp.PROTOCOL_VERSION)
        self.assertIn("tools", r["result"]["capabilities"])
        self.assertEqual(r["result"]["serverInfo"]["name"], mcp.SERVER_NAME)

    def test_initialized_notification_gets_no_reply(self):
        # 回它会让客户端困惑——这是教程里点名的经典 bug
        r = mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(r)

    def test_ping(self):
        self.assertEqual(call("ping")["result"], {})


class ToolListing(unittest.TestCase):
    def test_lists_three_tools(self):
        r = call("tools/list")
        names = [t["name"] for t in r["result"]["tools"]]
        self.assertEqual(names, ["map_screen", "map_capture", "map_recent"])

    def test_each_tool_has_schema_and_description(self):
        for tool in call("tools/list")["result"]["tools"]:
            self.assertIn("description", tool)
            self.assertTrue(tool["description"], f"{tool['name']} 缺描述")
            self.assertEqual(tool["inputSchema"]["type"], "object")


class ToolErrors(unittest.TestCase):
    def test_unknown_tool_is_protocol_error(self):
        r = call("tools/call", {"name": "nope"})
        self.assertIn("error", r)
        self.assertEqual(r["error"]["code"], -32602)

    def test_unknown_method_is_protocol_error(self):
        r = call("nope/method")
        self.assertEqual(r["error"]["code"], -32601)

    def test_tool_failure_is_normal_result_with_iserror(self):
        """工具失败必须走 isError，让模型看见原因。"""
        original = mcp.HANDLERS["map_screen"]

        def boom(**kwargs):
            raise mcp.ToolError("读不到屏幕：需要屏幕录制权限")

        mcp.HANDLERS["map_screen"] = boom
        try:
            r = call("tools/call", {"name": "map_screen", "arguments": {}})
        finally:
            mcp.HANDLERS["map_screen"] = original
        self.assertNotIn("error", r, "工具失败不该是协议错误")
        self.assertTrue(r["result"]["isError"])
        self.assertIn("屏幕录制权限", r["result"]["content"][0]["text"])

    def test_unexpected_exception_also_becomes_iserror(self):
        original = mcp.HANDLERS["map_recent"]

        def kaboom(**kwargs):
            raise RuntimeError("意外")

        mcp.HANDLERS["map_recent"] = kaboom
        try:
            r = call("tools/call", {"name": "map_recent", "arguments": {}})
        finally:
            mcp.HANDLERS["map_recent"] = original
        self.assertTrue(r["result"]["isError"])


class StdioLoop(unittest.TestCase):
    def _run(self, lines):
        stdin = io.StringIO("\n".join(lines) + "\n")
        stdout = io.StringIO()
        mcp.serve(stdin=stdin, stdout=stdout)
        return [json.loads(l) for l in stdout.getvalue().splitlines() if l.strip()]

    def test_answers_requests_and_silences_notifications(self):
        out = self._run([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ])
        self.assertEqual([r["id"] for r in out], [1, 2])

    def test_bad_json_line_is_skipped_not_fatal(self):
        out = self._run([
            "not json at all",
            json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}),
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], 9)

    def test_blank_lines_ignored(self):
        out = self._run(["", json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"}), ""])
        self.assertEqual(len(out), 1)


class StdoutIsSacred(unittest.TestCase):
    """stdout 只能有协议消息；一行杂输出就会毁掉会话。"""

    def test_no_stdout_from_logging(self):
        import subprocess

        script = (
            "import logging, sys;"
            "sys.path.insert(0, %r);"
            "from thistelles.map import mcp_server as m;"
            "m.logger.warning('这条不该出现在 stdout');"
            "print('TOKENS')"
        ) % str(ROOT)
        # 只验证 logger 不写 stdout：用 stderr 捕获，stdout 只剩 TOKENS
        out = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True
        )
        self.assertIn("TOKENS", out.stdout)
        self.assertNotIn("这条不该出现在 stdout", out.stdout)


if __name__ == "__main__":
    unittest.main()
