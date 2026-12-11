"""字段 ↔ 聚合 input 的行内文本。

纯函数，不碰 AppKit。侧面板保存的是 fields；input 里看到的是这些行：

    账号：qa@example.com
    密码：••••••
    环境：‹dev›
    [x] 记住我

select / checkbox 故意用符号而不是控件：input 是 NSTextView，
塞控件会打碎撤销、复制和图片。
"""

from __future__ import annotations

from . import template_schema as schema


def _value_for(field: dict, values: dict | None) -> str:
    if values and field.get("key") in values:
        return str(values[field["key"]])
    if field.get("type") == "secret":
        return schema.SECRET_MASK
    return str(field.get("default") or "")


def render(fields: list[dict], values: dict | None = None) -> str:
    lines = []
    for field in schema.normalize(fields):
        label = field["label"]
        kind = field["type"]
        value = _value_for(field, values)
        if kind == "checkbox":
            mark = "x" if value.lower() in ("1", "true", "yes", "on") else " "
            lines.append(f"[{mark}] {label}")
        elif kind == "select":
            lines.append(f"{label}：‹{value}›")
        elif kind == "secret":
            lines.append(f"{label}：{schema.SECRET_MASK}")
        else:
            lines.append(f"{label}：{value}")
    return "\n".join(lines)


def parse(fields: list[dict], text: str) -> tuple[list[str], list[bool]]:
    """从行内文本取值；secret 的值不取（正文里是圆点）。"""
    lines = (text or "").splitlines()
    values: list[str] = []
    secret: list[bool] = []
    for field in schema.normalize(fields):
        label = field["label"]
        kind = field["type"]
        value = ""
        if kind == "checkbox":
            for line in lines:
                if line.strip().endswith(label) and line.strip().startswith("["):
                    value = "true" if line.strip().startswith("[x]") else "false"
                    break
        else:
            for line in lines:
                for sep in ("：", ":"):
                    prefix = label + sep
                    if line.startswith(prefix):
                        value = line[len(prefix):].strip()
                        break
                if value:
                    break
            if kind == "select":
                value = value.strip("‹›").strip()
        if kind == "secret":
            value = ""
        values.append(value)
        secret.append(kind == "secret")
    return values, secret
