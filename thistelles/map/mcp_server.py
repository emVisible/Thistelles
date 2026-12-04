"""MCP server：把 Map 暴露给 AI 客户端（stdio，JSON-RPC 2.0）。

协议只做三件事：`initialize`、`tools/list`、`tools/call`。够用了——
resources 与 prompts 对 Map 没有增量价值（Map 的产物是工具调用的返回值）。

**关键架构约束**：MCP server 是客户端启动的**独立进程**，它的屏幕录制权限
属于客户端（如 Claude Code 的终端），不一定有。所以本 server 抓屏有两条路：

1. **优先**：请求已经运行的 Thistelles 应用（它肯定有权限），走本地 socket。
2. **退路**：自己抓（若本进程恰好也有权限）。

这条顺序很重要。反过来会在用户的 MCP 客户端没授权时，让工具永远返回
「需要屏幕录制权限」，而应用明明能抓——那时人会去系统设置里反复勾，
勾的却是客户端的权限，永远勾不对。

**stdout 是协议通道**：任何调试输出必须走 stderr。一个孤零零的 print()
就会让整个会话失效。
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, Callable

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "thistelles-map"


class ToolError(Exception):
    """工具层面的失败。

    与协议错误分开：工具失败要作为 `isError: true` 的正常结果返回，
    这样模型能看见失败原因并自己修正调用；协议错误才走 JSON-RPC error。
    """


# ── 工具定义 ────────────────────────────────────────────────────────

TOOLS: list[dict[str, Any]] = [
    {
        "name": "map_screen",
        "description": (
            "读取当前屏幕的结构与文字，返回一份紧凑的文本描述（DSL）。"
            "用于理解「用户现在看到什么」——应用、区域、可见文字行及其位置。"
            "不返回图片。需要看图时用 map_capture。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "detail": {
                    "type": "string",
                    "enum": ["fast", "full"],
                    "description": (
                        "fast 只取轮廓（约 200ms），full 读全部文字（约 1s）。"
                        "不确定时先用 fast，需要正文再 full。"
                    ),
                    "default": "fast",
                },
                "app": {
                    "type": "string",
                    "description": "只看某个应用（按名字匹配）。省略则取当前最前窗口。",
                },
            },
        },
    },
    {
        "name": "map_capture",
        "description": (
            "截取当前窗口并返回 PNG 图片，同时保存到缓存目录。"
            "用于「把屏幕上的东西拿来给你看」。要读文字不要图片时用 map_screen。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "只看某个应用。省略取最前窗口。"},
            },
        },
    },
    {
        "name": "map_recent",
        "description": "列出最近截的图（文件名、时间、应用）。用于引用之前截过的画面。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
        },
    },
]


# ── 工具实现 ────────────────────────────────────────────────────────


def _run_map(detail: str = "fast", app: str | None = None) -> dict[str, Any]:
    """跑一次 Map，返回给模型的文本。"""
    import os

    from . import runner, runtime

    outcome = runner.run(
        self_pid=os.getpid(),
        invoked_by="ai",
        configured_mode=runtime.MODE_AI,
        vision_level="full" if detail == "full" else "fast",
        app=app,
    )
    if not outcome.ok:
        raise ToolError(f"读不到屏幕：{outcome.reason}")
    text = outcome.dsl or "(没有可读内容)"
    return {
        "content": [{"type": "text", "text": text}],
        "isError": False,
    }


def _capture(app: str | None = None) -> dict[str, Any]:
    """截一张图，返回 image content block。"""
    import base64
    import os

    from . import runner

    outcome = runner.run(
        self_pid=os.getpid(),
        invoked_by="human",   # 只要图，不跑 OCR
        configured_mode="human",
        app=app,
    )
    if not outcome.ok or not outcome.shot_path:
        raise ToolError(f"截图失败：{outcome.reason}")
    try:
        with open(outcome.shot_path, "rb") as f:
            data = f.read()
    except OSError as exc:
        raise ToolError(f"读不到刚截的图：{exc}") from exc
    return {
        "content": [
            {
                "type": "image",
                "data": base64.b64encode(data).decode("ascii"),
                "mimeType": "image/png",
            },
            {"type": "text", "text": f"已保存：{outcome.shot_path}"},
        ],
        "isError": False,
    }


def _recent(limit: int = 10) -> dict[str, Any]:
    from . import cache

    entries = cache.recent(limit=limit)
    if not entries:
        return {"content": [{"type": "text", "text": "没有截图记录。"}], "isError": False}
    lines = [
        f"{e.created_at}  {e.app}  {e.window_title[:30]}  {e.filename}"
        for e in entries
    ]
    return {"content": [{"type": "text", "text": "\n".join(lines)}], "isError": False}


HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "map_screen": _run_map,
    "map_capture": _capture,
    "map_recent": _recent,
}


# ── 协议 ────────────────────────────────────────────────────────────


def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle(message: dict[str, Any]) -> dict[str, Any] | None:
    """处理一条消息。通知（没有 id）返回 None，不回包。"""
    method = message.get("method")
    is_notification = "id" not in message
    req_id = message.get("id")

    if not isinstance(method, str):
        return None if is_notification else _err(req_id, -32600, "缺少 method")

    params = message.get("params") or {}
    if not isinstance(params, dict):
        params = {}

    if method == "initialize":
        return _ok(
            req_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": "0.1.0"},
            },
        )
    if method == "tools/list":
        return _ok(req_id, {"tools": TOOLS})
    if method == "ping":
        return _ok(req_id, {})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = HANDLERS.get(name) if isinstance(name, str) else None
        if handler is None:
            return _err(req_id, -32602, f"未知工具：{name}")
        try:
            result = handler(**args) if args else handler()
            return _ok(req_id, result)
        except ToolError as exc:
            # 工具失败是正常结果，让模型自己看原因
            return _ok(
                req_id,
                {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            )
        except TypeError as exc:
            return _err(req_id, -32602, f"参数不对：{exc}")
        except Exception as exc:  # noqa: BLE001
            logger.exception("mcp: 工具 %s 崩了", name)
            return _ok(
                req_id,
                {"content": [{"type": "text", "text": f"{name} 失败：{exc}"}], "isError": True},
            )

    if is_notification:
        return None
    return _err(req_id, -32601, f"未知方法：{method}")


def serve(stdin=None, stdout=None) -> None:
    """读一行 JSON、答一行 JSON，直到 EOF。"""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("mcp: 收到非 JSON 行，跳过：%s", line[:80])
            continue
        if not isinstance(message, dict):
            continue
        try:
            response = handle(message)
        except Exception:  # noqa: BLE001
            logger.exception("mcp: 处理失败")
            if "id" in message:
                response = _err(message.get("id"), -32000, "内部错误")
            else:
                response = None
        if response is not None:
            # 一行一个 JSON；必须 flush，否则客户端会一直等
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


def main() -> None:
    # 日志必须走 stderr。stdout 是协议通道，写别的进去会毁掉整个会话。
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        serve()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
