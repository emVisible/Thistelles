"""聚合 input 的排版规则：Markdown 装饰 + thistelles 默认主题。

这个模块**不导入 AppKit**：扫出「哪一段是什么」是纯文本问题，能用普通
单测钉死；把结果画成字体/颜色由 `palette` 负责。

## 主题

所有可调参数集中在 `DEFAULT_THEME`。用户可以在 `config.json` 里写
`palette_style` 覆盖其中任意一项（`theme_from_config` 只认认识的键与
类型，写错不会把面板搞崩）：

    {
      "palette_style": {
        "font_size": 17,
        "line_gap": 4,
        "paragraph_gap": 10,
        "image_max_width": 360,
        "image_max_height": 260,
        "text_color": "#EDEDEF",
        "tag_text_color": "#D7D1FA"
      }
    }

## 扫描结果

`scan(text)` 返回 `(blocks, spans)`：

- blocks：整行的块级语义（标题 / 引用 / 列表 / 代码块）
- spans：行内语义（粗体 / 斜体 / 行内代码 / 链接）

两者的属性是叠加的：标题行里也可以有 **粗体**。行内代码与代码块内部
不再解析别的行内记号——反引号里的星号就是星号。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DEFAULT_THEME = {
    # 正文字号与行距（行高 = 字号 × line_height_factor，再加 line_gap）
    "font_size": 16.0,
    "line_height_factor": 1.3,
    "line_gap": 0.0,
    # 块之间的空隙（标题、代码块、引用之后）
    "paragraph_gap": 8.0,
    # 颜色（#RRGGBB）
    "text_color": "#EDEDEF",        # 正文
    "dim_color": "#8A8F98",         # 次要文字 / 占位符
    "accent_color": "#9D8FF0",      # 强调（光标、选中项、链接）
    "heading_color": "#F4F3FF",     # 标题
    "quote_color": "#A0A6B0",       # 引用
    "code_color": "#CDD6E4",        # 代码文字
    "code_fill": "#1A1C22",         # 行内代码 / 代码块底色
    "skeleton_color": "#8A8F98",    # 模板里的固定文字
    "tag_text_color": "#D7D1FA",    # 片段展开后的 tag 文字
    "tag_fill": "#9D8FF0",          # tag 圆角底色
    "tag_fill_alpha": 0.22,
    "skill_color": "#8FC7E8",       # 技能路径
    # 图片显示上限（点）。截图多为整屏，原尺寸会把面板撑爆。
    "image_max_width": 420.0,
    "image_max_height": 320.0,
}

# 认识的主题键与类型，用于过滤 config 里的手写值
_THEME_TYPES = {
    key: type(value) for key, value in DEFAULT_THEME.items()
}


def theme_from_config(config_get) -> dict:
    """默认主题 + config 里 `palette_style` 的覆盖。

    只认 DEFAULT_THEME 里已有的键，值类型必须对得上；写错的项静默忽略。
    面板是常用工具，配置里一个手滑不该让它打不开。
    """
    theme = dict(DEFAULT_THEME)
    raw = None
    try:
        raw = config_get("palette_style", None)
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        return theme
    for key, value in raw.items():
        if key not in _THEME_TYPES:
            continue
        want = _THEME_TYPES[key]
        try:
            if want is float:
                coerced = float(value)
            elif want is int:
                coerced = int(value)
            elif want is str:
                if not isinstance(value, str):
                    continue
                coerced = value
            else:
                continue
        except (TypeError, ValueError):
            continue
        if (
            want in (float, int)
            and key
            in (
                "font_size",
                "line_height_factor",
                "image_max_width",
                "image_max_height",
            )
            and coerced <= 0
        ):
            continue
        theme[key] = coerced
    return theme


# 语义名。blocks 与 spans 共用一套，调用方按名字取样式。
HEADING = "heading"
QUOTE = "quote"
LIST = "list"
CODE_BLOCK = "code_block"
BOLD = "bold"
ITALIC = "italic"
INLINE_CODE = "inline_code"
LINK = "link"
LINK_URL = "link_url"


@dataclass(frozen=True)
class Block:
    start: int          # 行首（含）
    end: int            # 行尾（不含换行）
    kind: str
    level: int = 0      # 标题 1-6


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str


_HEADING_CHARS = "#"
_MAX_HEADING = 6


def _line_ranges(text: str):
    """逐行产出 (start, end)，end 不含换行符。"""
    start = 0
    length = len(text)
    while start <= length:
        nl = text.find("\n", start)
        if nl < 0:
            yield (start, length)
            return
        yield (start, nl)
        start = nl + 1


def _heading(line: str):
    """`## 标题` → level；不是标题返回 0。`#tag` 不算（后面没空格）。"""
    if not line.startswith(_HEADING_CHARS):
        return 0
    level = 0
    while level < len(line) and line[level] == "#":
        level += 1
    if level > _MAX_HEADING:
        return 0
    if level < len(line) and line[level] in (" ", "\t"):
        return level
    return 0


def _is_list(line: str) -> bool:
    s = line.lstrip()
    if len(s) < 2:
        return False
    if s[0] in "-*+" and s[1] in (" ", "\t"):
        return True
    i = 0
    while i < len(s) and s[i].isdigit():
        i += 1
    if i == 0 or i > 9:
        return False
    return i + 1 < len(s) and s[i] in ".)" and s[i + 1] in (" ", "\t")


def _is_quote(line: str) -> bool:
    s = line.lstrip()
    return s.startswith(">") and (len(s) == 1 or s[1] in (" ", "\t"))


def _is_fence(line: str) -> bool:
    return line.lstrip().startswith("```")


# 行内记号。按优先级依次取，互不重叠。
_RE_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_RE_LINK = re.compile(r"\[([^\]\n]+)\]\(\s*([^)\n]+?)\s*\)")
_RE_BOLD_STAR = re.compile(r"\*\*([^*\n]+?)\*\*")
_RE_BOLD_UNDER = re.compile(r"(?<![\w])__([^_\n]+?)__(?![\w])")
_RE_ITALIC_STAR = re.compile(r"(?<![\w*])\*(?!\*)([^*\n]+?)\*(?!\*)")
_RE_ITALIC_UNDER = re.compile(r"(?<![\w_])_(?!_)([^_\n]+?)_(?![\w_])")


def _inline_spans(line: str, base: int):
    """扫描一行里的行内记号，偏移都加上 base。

    行内代码优先级最高：它里面的星号、下划线都不再解析。
    其余记号可以互相叠加（粗体里的链接既加粗又上色），只有代码是禁区。
    """
    found = []            # Span
    taken = [False] * len(line)

    def free(start, end):
        return not any(taken[start:end])

    def take(start, end):
        for i in range(start, end):
            taken[i] = True

    def scan(pattern, kind, group=1, protect=False):
        for match in pattern.finditer(line):
            start, end = match.span(group)
            if start < 0 or end <= start:
                continue
            if not free(start, end):
                continue
            if protect:
                take(start, end)
            found.append(Span(base + start, base + end, kind))

    # 顺序即优先级：代码是禁区，其余叠加。
    scan(_RE_INLINE_CODE, INLINE_CODE, protect=True)
    scan(_RE_LINK, LINK)
    scan(_RE_LINK, LINK_URL, group=2)
    scan(_RE_BOLD_STAR, BOLD)
    scan(_RE_BOLD_UNDER, BOLD)
    scan(_RE_ITALIC_STAR, ITALIC)
    scan(_RE_ITALIC_UNDER, ITALIC)
    return found


def scan(text: str):
    """把正文扫成 (blocks, spans)。纯函数，不碰 AppKit。"""
    text = text or ""
    blocks = []
    spans = []
    in_fence = False
    for start, end in _line_ranges(text):
        line = text[start:end]
        if _is_fence(line):
            # 围栏行本身也按代码块算，但用 level=1 标一下：面板把它画成
            # 浅色等宽的分隔线，而不是和代码行一样铺满底色——三个反引号
            # 被高亮成三个小方块看着像坏了。
            blocks.append(Block(start, end, CODE_BLOCK, 1))
            in_fence = not in_fence
            continue
        if in_fence:
            blocks.append(Block(start, end, CODE_BLOCK))
            continue
        level = _heading(line)
        if level:
            blocks.append(Block(start, end, HEADING, level))
            # 标题里也可能有 **粗体**，行内记号照扫。
            spans.extend(_inline_spans(line, start))
            continue
        if _is_quote(line):
            blocks.append(Block(start, end, QUOTE))
            spans.extend(_inline_spans(line, start))
            continue
        if _is_list(line):
            blocks.append(Block(start, end, LIST))
            spans.extend(_inline_spans(line, start))
            continue
        spans.extend(_inline_spans(line, start))
    return blocks, spans
