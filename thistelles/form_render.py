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


# ── 行内编辑辅助（select / checkbox） ─────────────────────────────

def line_index(text: str, cursor: int) -> int:
    """光标在第几行（0 基）。"""
    cursor = max(0, min(int(cursor), len(text)))
    return text.count("\n", 0, cursor)


def line_range(text: str, line: int) -> tuple[int, int]:
    """第 line 行（0 基）在全文里的 [start, end)。"""
    lines = text.split("\n")
    if not (0 <= line < len(lines)):
        return (0, 0)
    start = sum(len(x) + 1 for x in lines[:line])
    return start, start + len(lines[line])


def field_for_line(fields: list[dict], index: int) -> dict | None:
    fields = schema.normalize(fields)
    return fields[index] if 0 <= index < len(fields) else None


def cycle_select(fields: list[dict], text: str, index: int, delta: int) -> str | None:
    field = field_for_line(fields, index)
    if not field or field.get("type") != "select":
        return None
    options = field.get("options") or []
    if not options:
        return None
    start, end = line_range(text, index)
    line = text[start:end]
    current = ""
    if "‹" in line and "›" in line:
        current = line.split("‹", 1)[1].split("›", 1)[0]
    try:
        pos = options.index(current)
    except ValueError:
        pos = 0
    value = options[(pos + (1 if delta > 0 else -1)) % len(options)]
    new_line = f"{field['label']}：‹{value}›"
    return text[:start] + new_line + text[end:]


def toggle_checkbox(fields: list[dict], text: str, index: int) -> str | None:
    field = field_for_line(fields, index)
    if not field or field.get("type") != "checkbox":
        return None
    start, end = line_range(text, index)
    line = text[start:end]
    stripped = line.lstrip()
    if not stripped.startswith("["):
        return None
    mark = " " if stripped.startswith("[x]") else "x"
    prefix = line[: len(line) - len(stripped)]
    return text[:start] + prefix + f"[{mark}]" + stripped[3:] + text[end:]
