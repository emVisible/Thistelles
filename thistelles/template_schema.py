"""模板字段的类型模型。

只做数据：类型、默认值、校验、旧数据迁移。不碰 AppKit、不碰存储。
新增一种字段类型，先改这里，再改 `form_render` 的映射。
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

TYPES = ("text", "multiline", "secret", "select", "checkbox")
SECRET_MASK = "••••••"
REQUIRED_KEYS = ("key", "label", "type")


def _as_type(raw: dict) -> str:
    kind = str(raw.get("type") or raw.get("kind") or "text")
    if kind not in TYPES:
        logger.warning("schema: 未知字段类型 %r，按 text 处理", kind)
        return "text"
    return kind


def normalize_field(raw: dict) -> dict:
    """把一条字段补成 v2 形状；旧 kind 自动迁移。"""
    out = dict(raw or {})
    out["type"] = _as_type(out)
    out.pop("kind", None)
    out["key"] = str(out.get("key") or out.get("label") or "").strip()
    out["label"] = str(out.get("label") or out.get("key") or "").strip()
    if out["type"] == "select":
        options = out.get("options")
        if not isinstance(options, list) or not options:
            options = []
        out["options"] = [str(o) for o in options if str(o).strip()]
        if out.get("default") not in out["options"]:
            out["default"] = out["options"][0] if out["options"] else ""
    if out["type"] == "checkbox":
        out["default"] = bool(out.get("default", False))
    if out["type"] == "secret":
        out.setdefault("store", "keychain")
    out["required"] = bool(out.get("required", False))
    return out


def normalize(raw) -> list[dict]:
    """接受 list（旧格式）或 {version, fields}，返回字段列表。"""
    if isinstance(raw, dict):
        items = raw.get("fields") or []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        field = normalize_field(item)
        if field["key"] and field["label"]:
            out.append(field)
    return out


def load(text: str | None) -> list[dict] | None:
    if not text:
        return None
    try:
        return normalize(json.loads(text))
    except (json.JSONDecodeError, TypeError):
        logger.warning("schema: fields JSON 解析失败")
        return None


def dump(fields: list[dict] | None) -> str | None:
    if not fields:
        return None
    return json.dumps(
        {"version": 2, "fields": [normalize_field(f) for f in fields]},
        ensure_ascii=False,
    )


def validate(fields: list[dict]) -> list[str]:
    """返回人话错误；空列表表示可以保存。"""
    problems: list[str] = []
    seen: set[str] = set()
    for i, field in enumerate(fields or [], 1):
        if not field.get("label"):
            problems.append(f"第 {i} 个字段没有名称")
        key = str(field.get("key") or "")
        if key in seen:
            problems.append(f"字段 key 重复：{key}")
        seen.add(key)
        if field.get("type") == "select" and not field.get("options"):
            problems.append(f"「{field.get('label')}」是选择字段，但没有选项")
    return problems
