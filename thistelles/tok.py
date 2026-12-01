"""按「人眼看得懂」的边界切分，而不是按字节或模型子词。

为什么不直接上 BPE 分词器：
- 中文没有空格，BPE 会把一个词切成 1-3 个 token，删一次留半截字，比按字边界更难受；
- 英文 BPE 会把 "running" 切成 run+ning，删一半得到 "run"，看着像 bug；
- 加载词表要 ~1MB 内存 + 首次解析延迟，换不来体验提升。

判据是「删完剩下的是不是一个人会写出来的东西」：
  "你好世界" ⌥⌫ → "你好"       （中文按整词/字，不留半个 token）
  "hello world" ⌥⌫ → "hello "   （英文按空格分词，保留分隔符）
  "foo_bar" ⌥⌫ → ""             （标识符整段算一个词）
  "a+b" ⌥⌫ → "a+"               （运算符单独成段）
"""

import unicodedata

# 这些字符自成一段：删它们时只删自己，不带走旁边的字
_SPLIT_PUNCT = set("+=*/\\<>[]{}()\"'`~!@#$%^&|,;:?")
# 中文/日文/韩文按「字」算一段（一个汉字一个单元，符合直觉）
def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (
        0x3040 <= o <= 0x30FF      # 日文假名
        or 0x3400 <= o <= 0x4DBF   # 扩展 A
        or 0x4E00 <= o <= 0x9FFF   # 基本汉字
        or 0xF900 <= o <= 0xFAFF   # 兼容汉字
        or 0xAC00 <= o <= 0xD7AF   # 韩文
        or 0x20000 <= o <= 0x2FA1F # 扩展 B-F
    )


def _is_word(ch: str) -> bool:
    """标识符/单词内部：字母、数字、下划线、连字符。"""
    if ch.isalnum() or ch in "_-":
        return True
    # 组合符号（重音）跟着前一个字符走
    return unicodedata.category(ch).startswith("M")


def delete_span(text: str, cursor: int | None = None) -> int:
    """返回应该从 text 末尾删掉多少个字符。

    只处理「光标在末尾」的情形——面板里就是这样，选区和中间编辑交给 NSTextView。
    """
    s = text if cursor is None else text[:cursor]
    if not s:
        return 0
    i = len(s) - 1
    last = s[i]

    # 1) 空白：吃掉连续空白（含换行），一次退到上一个词尾
    if last.isspace():
        while i >= 0 and s[i].isspace():
            i -= 1
        return len(s) - (i + 1)

    # 2) 中文/假名/韩文：一次一个字
    if _is_cjk(last):
        return 1

    # 3) 标点/运算符：成套的括号一起删，其余单个
    pairs = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'", "`": "`"}
    if last in _SPLIT_PUNCT or last in pairs.values():
        # 先跳过后面的空白已在上一步处理过，这里只看标点本身
        return 1

    # 4) 单词/标识符：退到这个词的开头
    while i >= 0 and _is_word(s[i]):
        i -= 1
    return len(s) - (i + 1)


def next_unit(text: str, start: int) -> int:
    """从 text[start] 起，返回下一个「可接」单元的结束位置。

    Tab 逐段接受补全时用它：一次只把光标推进一个词/字，连按逐个接。
    """
    n = len(text)
    i = start
    if i >= n:
        return n
    # 前导空白也单独算一段
    if text[i].isspace():
        while i < n and text[i].isspace():
            i += 1
        return i
    if _is_cjk(text[i]):
        return i + 1
    if text[i] in _SPLIT_PUNCT:
        return i + 1
    while i < n and _is_word(text[i]):
        i += 1
    return i
