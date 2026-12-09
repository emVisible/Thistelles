"""Hotkey capture: NSEvent → canonical config string + display symbols.

纯函数模块（无 GUI 依赖），便于单元测试。
"""

# macOS 菜单惯例的修饰键展示顺序
_MODIFIER_ORDER = ["shift", "ctrl", "alt", "cmd"]
_SYMBOLS = {"cmd": "⌘", "ctrl": "⌃", "alt": "⌥", "shift": "⇧"}

# NSEvent.modifierFlags 的设备无关位
FLAG_SHIFT = 1 << 17
FLAG_CTRL = 1 << 18
FLAG_ALT = 1 << 19
FLAG_CMD = 1 << 20

_ESC_KEYCODE = 53

_PRINTABLE_FALLBACK = set(
    "abcdefghijklmnopqrstuvwxyz0123456789',./;[]\\-=`"
)

# Apple kVK_ANSI 虚拟键码 → 基础字符（shift 无关形态）。
# Apple 虚拟键码（NSEvent.keyCode 与 Quartz CGEvent 键码共用这套编号）
VK_TO_CHAR = {
    0: "a", 11: "b", 8: "c", 2: "d", 14: "e", 3: "f", 5: "g", 4: "h",
    34: "i", 38: "j", 40: "k", 37: "l", 46: "m", 45: "n", 31: "o",
    35: "p", 12: "q", 15: "r", 1: "s", 17: "t", 32: "u", 9: "v",
    13: "w", 7: "x", 16: "y", 6: "z",
    29: "0", 18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6",
    26: "7", 28: "8", 25: "9",
    27: "-", 24: "=", 33: "[", 30: "]", 41: ";", 39: "'", 43: ",",
    47: ".", 44: "/", 42: "\\", 50: "`", 49: " ",
}


def base_char_from_vk(keycode) -> str | None:
    """虚拟键码转基础字符；不可打印（F 键/方向键等）返回 None。"""
    try:
        return VK_TO_CHAR.get(int(keycode))
    except (TypeError, ValueError):
        return None


CHAR_TO_VK = {ch: vk for vk, ch in VK_TO_CHAR.items()}


def vk_for_char(ch: str) -> int | None:
    """基础字符转虚拟键码；未收录返回 None。"""
    return CHAR_TO_VK.get(ch)


# ⌘ 编辑键 → NSTextView 自己的动作名。
# 菜单栏应用没有编辑菜单，Cmd+C/V/X/A/Z 没人接，面板得自己认领。
_EDIT_ACTIONS = {
    CHAR_TO_VK["a"]: "selectAll",
    CHAR_TO_VK["c"]: "copy",
    CHAR_TO_VK["x"]: "cut",
    CHAR_TO_VK["v"]: "paste",
}


def edit_action(keycode, shift=False) -> str | None:
    """虚拟键码 + shift → 编辑动作名；不是这几个键返回 None。

    只用 VK_TO_CHAR 里已有的键码：a 全选、c 复制、x 剪切、v 粘贴，
    z 撤销、⇧z 重做。返回值就是 NSTextView 的方法名去掉下划线。
    """
    try:
        code = int(keycode)
    except (TypeError, ValueError):
        return None
    if code == CHAR_TO_VK["z"]:
        return "redo" if shift else "undo"
    return _EDIT_ACTIONS.get(code)


def is_snippet_save_key(keycode, shift=False, alt=False, ctrl=False, cmd=False) -> bool:
    """⌘S（且没叠加 ⇧/⌥/⌃）才在面板里存片段。"""
    try:
        code = int(keycode)
    except (TypeError, ValueError):
        return False
    return code == CHAR_TO_VK["s"] and cmd and not (shift or alt or ctrl)


# 方向键与删除键的虚拟键码（Carbon / NSEvent 同一套编号）
KEY_LEFT = 123
KEY_RIGHT = 124
KEY_DOWN = 125
KEY_UP = 126
KEY_BACKSPACE = 51
KEY_FORWARD_DELETE = 117

# ⌘ + 方向键 / 删除键 → NSTextView 的标准动作名。
#
# 为什么菜单栏应用得自己认领：这些组合键在普通应用里由「编辑 > 移动」
# 菜单项接住（菜单项就是这些 selector）。我们没有菜单栏，⌘← 到了视图
# 就没人认，表现是「按了没反应」。NSTextView 自己实现了这些动作，
# 直接按名字调过去即可。
#
# 为什么不处理 ⌥←/⌥→：那两组在 StandardKeyBinding.dict 里，走
# interpretKeyEvents 就能到 NSTextView，不需要拦。
_NAV_ACTIONS = {
    KEY_LEFT: ("moveToBeginningOfLine", "moveToBeginningOfLineAndModifySelection"),
    KEY_RIGHT: ("moveToEndOfLine", "moveToEndOfLineAndModifySelection"),
    KEY_UP: ("moveToBeginningOfDocument", "moveToBeginningOfDocumentAndModifySelection"),
    KEY_DOWN: ("moveToEndOfDocument", "moveToEndOfDocumentAndModifySelection"),
    KEY_BACKSPACE: ("deleteToBeginningOfLine", None),
    KEY_FORWARD_DELETE: ("deleteToEndOfLine", None),
}


def nav_action(keycode, shift=False, alt=False, ctrl=False, cmd=False) -> str | None:
    """⌘ + 方向键/退格 → NSTextView 动作名；不是这些组合返回 None。

    只认 ⌘（可叠 ⇧）。⌃/⌥ 一起按下时不抢：⌥ 的按词移动由系统的
    key binding 负责，⌃ 与系统快捷键冲突。
    """
    if not cmd or alt or ctrl:
        return None
    try:
        pair = _NAV_ACTIONS.get(int(keycode))
    except (TypeError, ValueError):
        return None
    if pair is None:
        return None
    plain, extend = pair
    return extend if (shift and extend) else plain


RETURN_NEWLINE = "newline"
RETURN_SEND = "send"
RETURN_IME = "ime"
RETURN_IGNORE = "ignore"
RETURN_PICK = "pick"
RETURN_ARM = "arm"


def return_key_action(shift, cmd, marked, has_pick, repeat) -> str:
    """回车按下的第一拍该做什么，纯函数，判定顺序即优先级。

    中文输入法里打英文时，按一下回车是把未上屏的字母确认进正文，
    不该把整段送出去；所以普通回车只「架起」计时，长按才送出。

    - shift 且无 cmd：换行（Shift+回车仍是换行）
    - cmd：立刻送出（⌘回车保持原行为）
    - marked：输入法有未上屏文本，交还给输入法和 NSTextView
    - repeat：自动连发，忽略，不重新计时也不送出
    - has_pick：接受候选行，不送
    - 其余：arm —— 架起计时，长按到点才送
    """
    if shift and not cmd:
        return RETURN_NEWLINE
    if cmd:
        return RETURN_SEND
    if marked:
        return RETURN_IME
    if repeat:
        return RETURN_IGNORE
    if has_pick:
        return RETURN_PICK
    return RETURN_ARM


# 上下键在历史候选里的走向，纯函数判定，palette 负责执行。
NAV_PASS = "pass"    # 交给 NSTextView：在正文里移动
NAV_ENTER = "enter"  # 从正文进历史，选中第 0 条
NAV_NEXT = "next"    # 历史里往下一条
NAV_STAY = "stay"    # 已在历史最后一条，往下停住
NAV_PREV = "prev"    # 历史里往上一条
NAV_EXIT = "exit"    # 历史第 0 条往上：退出历史回到输入框


def nav_key_action(delta, at_end, n_rows, pick) -> str:
    """上下键该做什么，纯函数。

    - delta：+1 下键、-1 上键
    - at_end：选区在正文末尾（length 为 0 且 location == len(正文)）
    - n_rows：当前候选条数
    - pick：当前高亮下标，None 表示还没进历史

    已进历史：下键下一条、最后一条停住不环绕；上键上一条，
    在第 0 条按上键退出历史回到输入框。
    未进历史：下键只有光标在末尾且有候选才进入，否则交给正文；
    上键始终交给正文。
    """
    if delta > 0:
        if pick is not None:
            return NAV_NEXT if pick < n_rows - 1 else NAV_STAY
        if at_end and n_rows > 0:
            return NAV_ENTER
        return NAV_PASS
    if pick is None:
        return NAV_PASS
    if pick <= 0:
        return NAV_EXIT
    return NAV_PREV


# 与 Quartz kCGEventFlagMask* 位一致（NSEvent 设备无关修饰位同源）
MOD_FLAGS = {"cmd": FLAG_CMD, "ctrl": FLAG_CTRL, "alt": FLAG_ALT, "shift": FLAG_SHIFT}


def flags_to_mods(flags: int) -> list[str]:
    """修饰位 → 规范命名列表（按 cmd+ctrl+alt+shift 展示惯例排序）。"""
    out = []
    for name in ("shift", "ctrl", "alt", "cmd"):
        if flags & MOD_FLAGS[name]:
            out.append(name)
    return out


def modifiers_from_flags(flags: int) -> list[str]:
    mods = []
    if flags & FLAG_SHIFT:
        mods.append("shift")
    if flags & FLAG_CTRL:
        mods.append("ctrl")
    if flags & FLAG_ALT:
        mods.append("alt")
    if flags & FLAG_CMD:
        mods.append("cmd")
    return mods


def is_cancel_keycode(keycode: int) -> bool:
    return keycode == _ESC_KEYCODE


def base_character(event) -> str | None:
    """提取按键的基础字符（忽略修饰键影响）；不可打印返回 None。

    charactersIgnoringModifiers 给出未加 shift 的基础字符，
    这正是配置串需要的形态（如 ⇧+' 记作 ' 而非 "）。
    """
    chars = event.charactersIgnoringModifiers() or ""
    if len(chars) != 1:
        return None
    ch = chars.lower()
    if ch in _PRINTABLE_FALLBACK or ch == " ":
        return ch
    return None


def canonical_hotkey(mods: list[str], key_char: str) -> str:
    """修饰键规范化排序后拼接配置串，如 cmd+shift+'。"""
    order = {"cmd": 0, "ctrl": 1, "alt": 2, "shift": 3}
    unique = sorted(set(mods), key=lambda m: order.get(m, 99))
    return "+".join(unique + [key_char])


def symbol_for(hotkey: str) -> str:
    """配置串转展示符号；修饰键按 macOS 菜单惯例排序（⇧⌃⌥⌘）。"""
    parts = [p for p in hotkey.lower().split("+") if p]
    mods = "".join(_SYMBOLS[n] for n in ("shift", "ctrl", "alt", "cmd") if n in parts)
    keys = [p for p in parts if p not in ("shift", "ctrl", "alt", "cmd", "option")]
    if not keys:
        return mods
    key = keys[-1].upper() if len(keys[-1]) == 1 else keys[-1]
    return mods + key
