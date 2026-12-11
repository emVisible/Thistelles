"""模板：重型骨架，进去了要填，骨架不可删。

与片段的区别（这是整轮升级的判断依据）：

- **片段**是轻量替换：打完就走，插入后就是普通文字。
- **模板**是重型骨架：插入后仍在这个结构里工作，只改插值位。

所以两者的存储、解析、交互全都分开。本模块只管模板的数据与语法。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass

from . import paths
from . import form_render, template_schema

logger = logging.getLogger(__name__)

# 插值语法：
#   {名}  命名插值位；同名多处**同时选中**，改一处其余跟着变（照 VS Code 的 $1 语义）
#   |     无名插值位，Tab 依次跳入；也可以只写一个，表示光标最终停这
#   {{ }} 字面量花括号
#   \| \{ \}  字面量
SLOT_ANON = ""


@dataclass(frozen=True)
class Segment:
    """模板解析后的一段。要么是字面文字，要么是一个插值位。"""

    kind: str  # "text" | "slot"
    value: str  # text 时是文字；slot 时是名字（无名则为空串）

    @property
    def is_slot(self) -> bool:
        return self.kind == "slot"


def parse(body: str) -> list[Segment]:
    """把模板原文解析成 text/slot 交替的序列。

    为什么不用正则：`{{` 转义与前后的 `{` 会互相干扰，顺序扫描更不容易错。
    实测这条：`标题：{{不是插值}}` 必须还原成 `标题：{不是插值}`，
    正则版本会把它当成插值位。
    """
    out: list[Segment] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            out.append(Segment("text", "".join(buf)))
            buf.clear()

    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        # 转义
        if ch == "\\" and i + 1 < n and body[i + 1] in "{}|\\":
            buf.append(body[i + 1])
            i += 2
            continue
        # 字面量花括号
        if ch == "{" and i + 1 < n and body[i + 1] == "{":
            buf.append("{")
            i += 2
            continue
        if ch == "}" and i + 1 < n and body[i + 1] == "}":
            buf.append("}")
            i += 2
            continue
        # 命名插值
        if ch == "{":
            close = body.find("}", i + 1)
            if close > i + 1:
                name = body[i + 1 : close]
                # 名字里不许再有花括号，否则视为字面量
                if "{" not in name:
                    flush()
                    out.append(Segment("slot", name.strip()))
                    i = close + 1
                    continue
        # 无名插值
        if ch == "|":
            flush()
            out.append(Segment("slot", SLOT_ANON))
            i += 1
            continue
        buf.append(ch)
        i += 1
    flush()
    return out


def segments_to_text(segments: list[Segment]) -> str:
    """把解析结果拼回文字（插值位当空位）。用于渲染骨架。"""
    return "".join(s.value if s.kind == "text" else "" for s in segments)


def slot_positions(segments: list[Segment]) -> list[tuple[int, str]]:
    """每个插值位在渲染后文字里的偏移与名字。

    骨架文字的偏移是「按字面段累加」——插值位本身不占字符，
    所以位置就是它前面所有字面段的长度和。
    """
    out: list[tuple[int, str]] = []
    offset = 0
    for seg in segments:
        if seg.kind == "text":
            offset += len(seg.value)
        else:
            out.append((offset, seg.value))
    return out


def skeleton_spans(segments: list[Segment]) -> list[tuple[int, int]]:
    """字面段在渲染后文字里的 [start, end) 范围。这些是「不可删」的骨架。"""
    out: list[tuple[int, int]] = []
    offset = 0
    for seg in segments:
        if seg.kind == "text":
            if seg.value:
                out.append((offset, offset + len(seg.value)))
            offset += len(seg.value)
    return out


# ── 存储 ─────────────────────────────────────────────────────────


BUILTIN = [
    (
        "会议纪要",
        # 注意：这里是真换行（\n 在源码里就是一个转义），不是字面量反斜杠+n。
        # 曾经写成 "\\n" 导致整段被当成字面骨架，一个插值位都没有。
        "会议主题：|\n时间：{time}\n参会：{who}\n\n结论：\n|",
        0,
    ),
    (
        "代码审查",
        "改动范围：|\n\n问题：\n- \n- \n\n结论：|",
        1,
    ),
    (
        "缺陷报告",
        "现象：|\n\n复现步骤：{steps}\n\n期望：{expect}\n\n实际：|",
        2,
    ),
]


# 内置表单：账号 + 密码。body 里密码行是骨架，不可编辑；
# 真正的密码在 Keychain，投递时才取。账号是普通插值位，每次可改。
FORM_LOGIN_NAME = "登录 · 账号密码"
FORM_LOGIN_BODY = "账号：{账号}\n密码：{{secret}}"
FORM_LOGIN_FIELDS = [
    {"key": "username", "label": "账号", "kind": "text"},
    {
        "key": "password",
        "label": "密码",
        "type": "secret",
        "store": "keychain",
        "ref": f"form:{FORM_LOGIN_NAME}:密码",
    },
]


SECRET_TOKEN = "{{secret}}"
SECRET_MASK = "••••••"


def render_body(body: str) -> str:
    """面板里显示的表单正文：密码标记换成圆点，仍是一段不可编辑的骨架。"""
    return (body or "").replace(SECRET_TOKEN, SECRET_MASK)


def form_fields_from_body(name: str, body: str) -> list[dict] | None:
    """有 {{secret}} 的行才把整个模板升级成表单。

    每行取第一个中文/英文冒号前的内容当标签；密码行标成 secret，
    Keychain ref 用 `form:<模板名>:<标签>`。改名会换 ref，
    等于密码要重设——v1 接受这个取舍，免得再引一张 id 表。
    """
    if SECRET_TOKEN not in (body or ""):
        return None
    fields: list[dict] = []
    for line in (body or "").splitlines():
        for sep in ("：", ":"):
            if sep in line:
                label = line.split(sep, 1)[0].strip()
                if not label:
                    continue
                secret = SECRET_TOKEN in line
                field = {"key": label, "label": label, "type": "secret" if secret else "text"}
                if secret:
                    field["store"] = "keychain"
                    field["ref"] = f"form:{name}:{label}"
                fields.append(field)
                break
    return fields or None


def _db_path(db_path=None) -> str:
    # 与片段共用同一个 sqlite 文件，少一个要备份的东西。
    return paths.snippets_db() if db_path is None else db_path


def _connect(db_path=None) -> sqlite3.Connection:
    path = _db_path(db_path)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS template ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL UNIQUE, "
        "body TEXT NOT NULL, "
        "builtin INTEGER NOT NULL DEFAULT 0, "
        "sort INTEGER NOT NULL DEFAULT 0)"
    )
    # v2：表单模板。NULL = 文本模板，老库原地升级，不重建表。
    cols = {r[1] for r in conn.execute("PRAGMA table_info(template)").fetchall()}
    if "fields" not in cols:
        conn.execute("ALTER TABLE template ADD COLUMN fields TEXT")
        conn.commit()
    # 旧内置表单的密码行是字面圆点，改成标记，编辑器才能识别它。
    conn.execute(
        "UPDATE template SET body = ?, fields = ? WHERE name = ? AND body = ?",
        (
            FORM_LOGIN_BODY,
            json.dumps(FORM_LOGIN_FIELDS, ensure_ascii=False),
            FORM_LOGIN_NAME,
            "账号：{账号}\n密码：••••••",
        ),
    )
    conn.commit()
    return conn


def seed_builtin(db_path=None) -> None:
    """首次运行时写入内置模板。已存在同名的不覆盖——用户可能改过。"""
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("templates: open failed")
        return
    try:
        for name, body, order in BUILTIN:
            conn.execute(
                "INSERT INTO template (name, body, builtin, sort) VALUES (?, ?, 1, ?) "
                "ON CONFLICT(name) DO NOTHING",
                (name, body, order),
            )
        conn.execute(
            "INSERT INTO template (name, body, builtin, sort, fields) "
            "VALUES (?, ?, 1, 10, ?) ON CONFLICT(name) DO NOTHING",
            (
                FORM_LOGIN_NAME,
                FORM_LOGIN_BODY,
                json.dumps(FORM_LOGIN_FIELDS, ensure_ascii=False),
            ),
        )
        conn.commit()
    except Exception:
        logger.exception("templates: seed failed")
    finally:
        conn.close()


def all_templates(db_path=None) -> list[dict]:
    """全部模板，按 sort 再按名字。"""
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("templates: open failed")
        return []
    try:
        rows = conn.execute(
            "SELECT id, name, body, builtin, sort, fields FROM template "
            "ORDER BY sort, name"
        ).fetchall()
        out = []
        for r in rows:
            fields = template_schema.load(r[5])
            out.append(
                {
                    "id": r[0],
                    "name": r[1],
                    "body": r[2],
                    "builtin": bool(r[3]),
                    "sort": r[4],
                    "fields": fields,
                }
            )
        return out
    except Exception:
        logger.exception("templates: read failed")
        return []
    finally:
        conn.close()


def get_template(name: str, db_path=None) -> dict | None:
    for t in all_templates(db_path):
        if t["name"] == name:
            return t
    return None


def save_template(name: str, body: str, db_path=None) -> bool:
    """新增或改名保存。名字为空或正文为空则不写。"""
    name = (name or "").strip()
    if not name:
        return False
    if not (body or "").strip():
        return False
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("templates: open failed")
        return False
    try:
        fields = form_fields_from_body(name, body)
        conn.execute(
            "INSERT INTO template (name, body, fields) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET body = excluded.body, "
            "fields = excluded.fields",
            (name, body, template_schema.dump(fields)),
        )
        conn.commit()
        return True
    except Exception:
        logger.exception("templates: save failed")
        return False
    finally:
        conn.close()


def save_form(name: str, fields: list[dict], db_path=None) -> list[str]:
    """保存一份表单；返回校验错误，空列表表示成功。

    fields 是真相，body 只是给旧路径看的渲染结果。
    """
    name = (name or "").strip()
    if not name:
        return ["名称不能为空"]
    fields = template_schema.normalize(fields)
    problems = template_schema.validate(fields)
    if problems:
        return problems
    body = form_render.render(fields)
    try:
        conn = _connect(db_path)
    except Exception:
        return ["打不开模板库"]
    try:
        conn.execute(
            "INSERT INTO template (name, body, fields) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET body = excluded.body, "
            "fields = excluded.fields",
            (name, body, template_schema.dump(fields)),
        )
        conn.commit()
        return []
    except Exception:
        logger.exception("templates: save form failed")
        return ["保存失败"]
    finally:
        conn.close()


def delete_template(name: str, db_path=None) -> bool:
    # 先记下这个表单的密码 ref，删完模板一起清掉 Keychain，
    # 否则删了表单还留一条没人能再读到的密码。
    data = get_template(name, db_path)
    refs = [
        str(f.get("ref"))
        for f in (data or {}).get("fields") or []
        if f.get("store") == "keychain" and f.get("ref")
    ]
    try:
        conn = _connect(db_path)
    except Exception:
        return False
    try:
        cur = conn.execute("DELETE FROM template WHERE name = ?", (name,))
        conn.commit()
        if cur.rowcount > 0 and refs:
            from . import keychain

            for ref in refs:
                keychain.delete(ref)
        return cur.rowcount > 0
    except Exception:
        logger.exception("templates: delete failed")
        return False
    finally:
        conn.close()
