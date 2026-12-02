"""面板片段：打完一个半角分号记号再按空格，就地展开成用户写的模板。

只在面板里、手动按空格时才展开；语音转写和直接送出都不经过这里。
记号和正文存在 ~/.voice-input/snippets.db（标准库 sqlite3，一张 snippet 表）。
旧的 snippets.md 只在库为空时导入一次，不创建、不写回。
"""

import logging
import os
import re
import sqlite3
import string

logger = logging.getLogger(__name__)

DATA_DIR = os.path.expanduser("~/.voice-input")
SNIPPETS_MD = os.path.join(DATA_DIR, "snippets.md")
SNIPPETS_DB = os.path.join(DATA_DIR, "snippets.db")

_MIGRATED_KEY = "migrated_md"

_TOKEN_CHARS = set(string.ascii_letters + string.digits + "_-")
_TOKEN_BODY = r"[A-Za-z0-9_-]{1,32}"
# 记号：半角 ; 加 1~32 个字母/数字/_/-，前面是开头或空白，正好结束在光标处。
_TOKEN_RE = re.compile(r"(?<![^\s])(;" + _TOKEN_BODY + r")\Z")
# 一整个记号（存进库的形状）：半角 ; 加 1~32 个字母/数字/_/-。
_TOKEN_FULL_RE = re.compile(r";" + _TOKEN_BODY + r"\Z")
# 一行：可选列表符号 + 记号 + 箭头（→ 或 ->）+ 正文。
_LINE_RE = re.compile(r"^(?:[-*+]\s+)?(;" + _TOKEN_BODY + r")\s*(?:→|->)\s*(.*)$")


def _unescape(body: str) -> str:
    """只处理两种转义：\\\\ 是一个反斜杠，\\n 是换行。"""
    out = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            nxt = body[i + 1]
            if nxt == "\\":
                out.append("\\")
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _cursor_split(template: str) -> tuple[str, int]:
    """把模板拆成（文字, 光标偏移）。

    `||` 先看成一条真正的竖线；第一个单独的 `|` 是光标，从文字里去掉；
    没有 `|` 时光标落在文字末尾。
    """
    out = []
    cursor = None
    i = 0
    n = len(template)
    while i < n:
        ch = template[i]
        if ch == "|":
            if i + 1 < n and template[i + 1] == "|":
                out.append("|")
                i += 2
                continue
            if cursor is None:
                cursor = len(out)
                i += 1
                continue
            out.append("|")
            i += 1
            continue
        out.append(ch)
        i += 1
    text = "".join(out)
    if cursor is None:
        cursor = len(text)
    return text, cursor


def parse_snippets(md_text: str) -> dict[str, str]:
    """从 md 文本提取片段：`- ;记号 → 正文`（兼容 ASCII ->）。

    注释行、空行、形状不对的记号、正文为空的条目都跳过；同一记号保留先出现的。
    返回值是「记号 → 正文模板」，模板里仍带着 `|` / `||` 光标记号，
    由 expand_at 在展开时再拆成文字和光标偏移。
    """
    table: dict[str, str] = {}
    for line in (md_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = _LINE_RE.match(s)
        if not m:
            continue
        token = m.group(1)
        if token in table:
            continue
        body = m.group(2).strip()
        text, _ = _cursor_split(_unescape(body))
        if not text:
            continue
        table[token] = body
    return table


def find_token(text: str, cursor: int) -> tuple[int, str] | None:
    """找光标前正好结束的记号，返回 (起点, 记号)；不像记号返回 None。

    记号前必须是开头或空白；光标所在处若还是记号字符，说明光标在记号中间，
    不算命中（避免把半个记号当成另一个记号展开）。
    """
    if text is None:
        return None
    try:
        cursor = int(cursor)
    except (TypeError, ValueError):
        return None
    if cursor < 0 or cursor > len(text):
        return None
    if cursor < len(text) and text[cursor] in _TOKEN_CHARS:
        return None
    m = _TOKEN_RE.search(text[:cursor])
    if m is None:
        return None
    return m.start(1), m.group(1)


def expand_at(text: str, cursor: int, table: dict[str, str]) -> tuple[str, int] | None:
    """把光标前那一个记号换成模板，返回 (新全文, 新光标)；不命中返回 None。

    新光标 = 记号起点 + 模板光标偏移。只替换这一个记号，模板里再出现别的记号不连环展开。
    """
    found = find_token(text, cursor)
    if found is None:
        return None
    start, token = found
    template = table.get(token)
    if template is None:
        return None
    replacement, offset = _cursor_split(_unescape(template))
    if not replacement:
        return None
    new_text = text[:start] + replacement + text[cursor:]
    return new_text, start + offset


# ── sqlite 存储 ──────────────────────────────────────────────────
# 列表、添加、修改、删除都是纯函数加 sqlite，不碰 AppKit，测试可用临时目录。


def normalize_token(raw) -> str | None:
    """把用户填的记号规范成 `;addr`；形状不对返回 None。

    只填 addr 时补一个半角分号；已经带半角分号的不再加。
    全角分号「；」不是记号，补上分号后形状仍不合法而被拒绝。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if not text.startswith(";"):
        text = ";" + text
    if not _TOKEN_FULL_RE.match(text):
        return None
    return text


def _valid_body(body) -> bool:
    return isinstance(body, str) and body.strip() != ""


def _db_file(db_path=None) -> str:
    return SNIPPETS_DB if db_path is None else db_path


def _connect(db_path=None) -> sqlite3.Connection:
    path = _db_file(db_path)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS snippet ("
        "token TEXT PRIMARY KEY, body TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    return conn


def _upsert(conn: sqlite3.Connection, token: str, body: str):
    conn.execute(
        "INSERT INTO snippet (token, body) VALUES (?, ?) "
        "ON CONFLICT(token) DO UPDATE SET body = excluded.body",
        (token, body),
    )


def all_snippets(db_path=None) -> dict[str, str]:
    """返回库里全部片段（记号 → 正文），按记号排序；读失败返回空表。"""
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("snippets: open failed")
        return {}
    try:
        rows = conn.execute(
            "SELECT token, body FROM snippet ORDER BY token"
        ).fetchall()
        return {token: body for token, body in rows}
    except Exception:
        logger.exception("snippets: read failed")
        return {}
    finally:
        conn.close()


def save_snippet(token, body, db_path=None) -> bool:
    """新增或修改一条片段；同一个记号再存就是修改。形状不对不写入。"""
    normalized = normalize_token(token)
    if normalized is None or not _valid_body(body):
        return False
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("snippets: open failed")
        return False
    try:
        _upsert(conn, normalized, body)
        conn.commit()
        return True
    except Exception:
        logger.exception("snippets: save failed")
        return False
    finally:
        conn.close()


def delete_snippet(token, db_path=None) -> bool:
    """删除一条片段；返回是否真的删到了。"""
    normalized = normalize_token(token)
    if normalized is None:
        return False
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("snippets: open failed")
        return False
    try:
        cur = conn.execute("DELETE FROM snippet WHERE token = ?", (normalized,))
        conn.commit()
        return cur.rowcount > 0
    except Exception:
        logger.exception("snippets: delete failed")
        return False
    finally:
        conn.close()


def import_md_entries(md_text: str, db_path=None) -> int:
    """把旧 md 文本里的条目写进库，并标记迁移已完成；返回写入条数。"""
    table = parse_snippets(md_text)
    if not table:
        return 0
    try:
        conn = _connect(db_path)
    except Exception:
        logger.exception("snippets: open failed")
        return 0
    try:
        for token, body in table.items():
            _upsert(conn, token, body)
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (_MIGRATED_KEY, "1"),
        )
        conn.commit()
        return len(table)
    except Exception:
        logger.exception("snippets: import failed")
        return 0
    finally:
        conn.close()


def _migrate_md_once(conn: sqlite3.Connection):
    """库为空、md 有内容时导入一次；文件不存在就当没有旧数据。"""
    count = conn.execute("SELECT COUNT(*) FROM snippet").fetchone()[0]
    if count:
        return
    marker = conn.execute(
        "SELECT 1 FROM meta WHERE key = ?", (_MIGRATED_KEY,)
    ).fetchone()
    if marker is not None:
        return
    if not os.path.isfile(SNIPPETS_MD):
        # 不创建 md；下次启动若出现旧文件，仍有机会导入一次。
        return
    try:
        with open(SNIPPETS_MD, encoding="utf-8") as f:
            table = parse_snippets(f.read())
    except Exception:
        logger.exception("snippets: md read failed")
        return
    for token, body in table.items():
        _upsert(conn, token, body)
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
        (_MIGRATED_KEY, "1"),
    )
    conn.commit()
    if table:
        logger.info("snippets: imported %d entries from snippets.md", len(table))


def load_snippets() -> dict[str, str]:
    """读片段库；库为空时把旧 snippets.md 导入一次再读。"""
    try:
        conn = _connect()
    except Exception:
        logger.exception("snippets: open failed")
        return {}
    try:
        _migrate_md_once(conn)
        rows = conn.execute(
            "SELECT token, body FROM snippet ORDER BY token"
        ).fetchall()
        return {token: body for token, body in rows}
    except Exception:
        logger.exception("snippets: read failed")
        return {}
    finally:
        conn.close()
