"""面板片段：打完一个半角分号记号再按空格，就地展开成用户写的模板。

只在面板里、手动按空格时才展开；语音转写和直接送出都不经过这里。
记号和正文都放在 ~/.voice-input/snippets.md，一行一条，和纠正词典同一种写法。
"""

import logging
import os
import re
import string

logger = logging.getLogger(__name__)

DATA_DIR = os.path.expanduser("~/.voice-input")
SNIPPETS_MD = os.path.join(DATA_DIR, "snippets.md")

_TOKEN_CHARS = set(string.ascii_letters + string.digits + "_-")
_TOKEN_BODY = r"[A-Za-z0-9_-]{1,32}"
# 记号：半角 ; 加 1~32 个字母/数字/_/-，前面是开头或空白，正好结束在光标处。
_TOKEN_RE = re.compile(r"(?<![^\s])(;" + _TOKEN_BODY + r")\Z")
# 一行：可选列表符号 + 记号 + 箭头（→ 或 ->）+ 正文。
_LINE_RE = re.compile(r"^(?:[-*+]\s+)?(;" + _TOKEN_BODY + r")\s*(?:→|->)\s*(.*)$")

SNIPPETS_TEMPLATE = """# 片段 — 面板里打一个记号，再按一下空格，就地展开成正文。
#
# 一行一条：`- ;记号 → 正文`（箭头也可以写成 ->）
# 记号是半角分号 `;` 加 1~32 个字母、数字、下划线或连字符，大小写敏感。
# 全角分号「；」不是记号；记号前面必须是开头或空白才算数。
# 例：`- ;addr → 北京市朝阳区建国路 88 号`
#
# 正文里可以写：
#   |     光标位置（第一个单独的 | 会成为光标，展开后停在它那里；不写就停在末尾）
#   ||    一条真正的竖线（不充当光标）
#   \\n    换行
#   \\\\    一个反斜杠
#
# 保存后，下一次在面板里按空格即生效，无需重启。
# 语音转写不会展开片段，只有手动按空格才会。
"""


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


def load_snippets() -> dict[str, str]:
    """读 ~/.voice-input/snippets.md；文件不存在就写一份只有注释的模板并返回空表。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(SNIPPETS_MD):
        try:
            with open(SNIPPETS_MD, "w", encoding="utf-8") as f:
                f.write(SNIPPETS_TEMPLATE)
        except Exception:
            logger.exception("snippets: template write failed")
        return {}
    try:
        with open(SNIPPETS_MD, encoding="utf-8") as f:
            return parse_snippets(f.read())
    except Exception:
        logger.exception("snippets: read failed")
        return {}
