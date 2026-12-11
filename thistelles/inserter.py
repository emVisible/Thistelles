"""Deliver transcribed text: copy to clipboard and/or paste at cursor.

Paste is simulated with a synthetic Cmd+V via the Quartz CGEvent API,
which requires Accessibility permission (already required for global hotkeys).
"""

import logging
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

_VK_V = 0x09  # kVK_ANSI_V
_PASTE_SETTLE_S = 0.15
_RESTORE_DELAY_S = 0.6

# 每次 deliver 开始都推进一代。成功粘贴后延迟写回的线程若发现自己不是
# 最新一代，说明已经有一次更新的投递动过剪贴板，它必须直接放弃，
# 不能拿更早记下的内容去盖掉新的。
_generation_lock = threading.Lock()
_deliver_generation = 0


def _bump_generation() -> int:
    global _deliver_generation
    with _generation_lock:
        _deliver_generation += 1
        return _deliver_generation


try:
    from Quartz import (
        CGEventCreateKeyboardEvent,
        CGEventKeyboardSetUnicodeString,
        CGEventPost,
        CGEventSetFlags,
        kCGEventFlagMaskCommand,
        kCGHIDEventTap,
    )
    _QUARTZ_OK = True
except Exception:
    _QUARTZ_OK = False

# 定向投递：把按键直接发给记下的那个进程，而不是「谁在前台谁收到」。
# 老系统 / 少了这个符号时保持 None，退回 HID 全局投递。
try:
    from Quartz import CGEventPostToPid
except Exception:
    CGEventPostToPid = None


_AX_PROMPT = None
try:
    from ApplicationServices import (
        AXIsProcessTrustedWithOptions,
        kAXTrustedCheckOptionPrompt,
    )
    _AX_PROMPT = (AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt)
except ImportError:
    pass  # 依赖缺失：下方降级为不可用，并以 warning 提示


def accessibility_trusted(prompt: bool = True) -> bool:
    """Check (and optionally prompt for) Accessibility permission.

    prompt=True 会弹出系统授权框并把应用注册进「辅助功能」列表。
    """
    if _AX_PROMPT is None:
        # 依赖缺失时无法检测也无法请求——按未授权处理并大声说出来，
        # 绝不能静默 False 让用户在系统设置里找不到原因
        logger.warning(
            "accessibility: ApplicationServices unavailable "
            "(pyobjc-framework-ApplicationServices missing?) — treat as untrusted"
        )
        return False
    try:
        options = {kAXTrustedCheckOptionPrompt: bool(prompt)}
        return bool(AXIsProcessTrustedWithOptions(options))
    except Exception:
        logger.warning("accessibility: check failed", exc_info=True)
        return False


def paste_at_cursor(pid: int = 0) -> bool:
    """Synthesize Cmd+V. Returns True if events were posted.

    pid > 0 时把按下/抬起直接发给那个进程（CGEventPostToPid）：听写结束时
    前台可能已经换了，按键不该跟着新前台走进别的应用。
    pid 为 0（或系统没有 CGEventPostToPid）时仍是 HID 全局投递。
    PostToPid 自己失败就返回 False——绝不改投 HID，那会打进别人的窗口。
    """
    if not _QUARTZ_OK:
        logger.error("paste: Quartz unavailable")
        return False
    targeted = pid > 0 and CGEventPostToPid is not None
    if pid > 0 and CGEventPostToPid is None:
        logger.warning("paste: CGEventPostToPid unavailable, falling back to HID (pid=%s)", pid)
    try:
        down_v = CGEventCreateKeyboardEvent(None, _VK_V, True)
        up_v = CGEventCreateKeyboardEvent(None, _VK_V, False)
        CGEventSetFlags(down_v, kCGEventFlagMaskCommand)
        CGEventSetFlags(up_v, kCGEventFlagMaskCommand)
        if targeted:
            CGEventPostToPid(pid, down_v)
            time.sleep(0.01)
            CGEventPostToPid(pid, up_v)
        else:
            CGEventPost(kCGHIDEventTap, down_v)
            time.sleep(0.01)
            CGEventPost(kCGHIDEventTap, up_v)
        return True
    except Exception:
        logger.exception("paste: failed to post events (pid=%s)", pid)
        return False


def get_clipboard() -> str | None:
    try:
        out = subprocess.run(
            ["pbpaste"], capture_output=True, timeout=2
        ).stdout
        return out.decode("utf-8", errors="replace")
    except Exception:
        return None


def set_clipboard(text: str) -> bool:
    try:
        proc = subprocess.run(
            ["pbcopy"], input=text.encode("utf-8"), timeout=2
        )
        return proc.returncode == 0
    except Exception:
        return False


def set_rich_clipboard(text: str, rtfd: bytes | None, pngs=None) -> bool:
    """把图文写进剪贴板：扁平 RTFD + 首张 PNG + 纯文本。

    为什么要三种类型：
    - `com.apple.flat-rtfd`：图文混排（备忘录 / 邮件 / TextEdit）
    - `public.png`：聊天窗口与图片框只认图片类型，RTFD 它们不认
    - 纯文本：终端、搜索框只认文字

    为什么是 RTFD 而不是 RTF：`NSTextAttachment` 的图会被 AppKit 写成
    RTFD 包（TXT.rtf + Attachment.png）。把这个包的字节当 `public.rtf`
    写进去，目标按 RTF 解析只会看到一个指向包内文件的 `\\NeXTGraphic`，
    图贴不出来——这就是「图片送不出去」的第二个原因。
    """
    pngs = [p for p in (pngs or []) if p]
    try:
        from AppKit import (
            NSPasteboard,
            NSPasteboardTypePNG,
            NSPasteboardTypeRTFD,
            NSPasteboardTypeString,
        )
        from Foundation import NSData

        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        types = []
        if rtfd:
            types.append(NSPasteboardTypeRTFD)
        if pngs:
            types.append(NSPasteboardTypePNG)
        types.append(NSPasteboardTypeString)
        board.declareTypes_owner_(types, None)
        if rtfd:
            board.setData_forType_(
                NSData.dataWithBytes_length_(rtfd, len(rtfd)), NSPasteboardTypeRTFD
            )
        if pngs:
            board.setData_forType_(
                NSData.dataWithBytes_length_(pngs[0], len(pngs[0])),
                NSPasteboardTypePNG,
            )
        if text:
            board.setString_forType_(text, NSPasteboardTypeString)
        return True
    except Exception:
        logger.exception("rich clipboard: 写剪贴板失败")
        return False


def deliver_rich(text: str, rtfd: bytes | None, pngs=None, delay_ms: int = 200, pid: int = 0) -> bool:
    """写富文本剪贴板，等目标应用接过焦点，再粘贴。

    返回是否真的发出了粘贴事件。没有辅助功能权限时只写剪贴板：
    图还在，人还能手动 ⌘V，但别谎称「已插入」。
    """
    if not set_rich_clipboard(text, rtfd, pngs):
        return False
    if not accessibility_trusted(prompt=False):
        logger.info("rich: 无辅助功能权限，图片只进剪贴板")
        return False
    time.sleep(delay_ms / 1000.0)
    return paste_at_cursor(pid)


def landed(eff: str) -> bool:
    """文本是否真的落到了用户能用的地方（光标处或剪贴板）。

    只有 'reverted' 是两头落空：粘贴事件没发出去，上一份剪贴板也已写回，
    这句话哪儿都不在。调用方据此决定要不要记账、该怎么通知。
    """
    return eff in ("clipboard", "paste", "both")


def deliver(text: str, mode: str, delay_ms: int, pid: int = 0) -> tuple[bool, str]:
    """Deliver text per output mode.

    pid 是调用方在动手前记下的目标进程；0 表示用当时的前台（原来的行为）。

    Returns (pasted, effective_mode). Clipboard always ends up with a usable
    result: in 'both' it keeps the text; in 'paste' the previous clipboard
    content is restored after the target app consumes it. The one exception
    is 'reverted' — paste failed and the previous clipboard was written back,
    so the text is nowhere. See landed().
    """
    if not accessibility_trusted(prompt=False):
        _bump_generation()
        set_clipboard(text)
        return False, "clipboard"

    generation = _bump_generation()
    prev_clipboard = get_clipboard()
    set_clipboard(text)

    # 粘贴动作必须先经模式门禁——仅复制模式下绝不触发 CGEvent。
    if mode == "clipboard":
        return False, "clipboard"

    time.sleep(delay_ms / 1000.0)

    # 等待期间用户或别的程序换了剪贴板：此刻 Cmd+V 贴进去的是那份新内容，
    # 而账本会误以为贴的是 text。读到的东西不是我们放上去的，就立刻收手——
    # 不粘贴、不写回，原样留下现在的剪贴板，如实回报 superseded。
    # 读到 None（pbpaste 读失败）不算被换掉，仍按原样去粘贴。
    current = get_clipboard()
    if current is not None and current != text:
        return False, "superseded"

    pasted = paste_at_cursor(pid)

    if mode == "both":
        return pasted, "both"

    if pasted and mode == "paste":
        def restore():
            time.sleep(_RESTORE_DELAY_S)
            # 更新的投递已经开始：更早的那份 prev 已经过时，
            # 直接放弃，别去盖掉它刚刚放上去的东西。
            with _generation_lock:
                if generation != _deliver_generation:
                    return
            if not prev_clipboard:
                return
            # 这期间用户或别的程序换了剪贴板：不是我们贴出的那句，
            # 就留下现在的内容，不写回。
            if get_clipboard() != text:
                return
            with _generation_lock:
                if generation != _deliver_generation:
                    return
            set_clipboard(prev_clipboard)

        threading.Thread(target=restore, daemon=True).start()
        return True, "paste"

    # 粘贴没发出去（例如辅助功能拒收 CGEvent）：这句话根本没到光标处，
    # 剪贴板里留着它只会顶掉用户原来的内容。上一份还在就直接写回，
    # 不必再等 0.6 秒的线程——根本没有人会来消费这次粘贴。
    # 写回意味着新文本哪儿都不在了，这与「它留在剪贴板上」是两回事，
    # 调用方要能分辨，所以返回 'reverted' 而不是 'clipboard'。
    if prev_clipboard:
        set_clipboard(prev_clipboard)
        return False, "reverted"

    # 上一份是空的：没有可写回的，新文本还留在剪贴板上，仍算送达。
    return False, "clipboard"


# ── 多字段投递（表单） ───────────────────────────────────────────────

_VK_TAB = 48
_VK_RETURN = 36


def _post_key(keycode: int, pid: int = 0) -> bool:
    """发一个不带修饰键的按键。pid>0 时定向给那个进程。"""
    if not _QUARTZ_OK:
        return False
    try:
        down = CGEventCreateKeyboardEvent(None, keycode, True)
        up = CGEventCreateKeyboardEvent(None, keycode, False)
        if pid > 0 and CGEventPostToPid is not None:
            CGEventPostToPid(pid, down)
            time.sleep(0.01)
            CGEventPostToPid(pid, up)
        else:
            CGEventPost(kCGHIDEventTap, down)
            time.sleep(0.01)
            CGEventPost(kCGHIDEventTap, up)
        return True
    except Exception:
        logger.exception("keys: post failed (pid=%s, key=%s)", pid, keycode)
        return False


def type_text(text: str, pid: int = 0) -> bool:
    """把文本作为 Unicode 键盘事件打进去，不走剪贴板。

    密码走这条路：剪贴板可能被历史管理器、远程桌面、其他应用看到。
    代价是慢，并且目标字段必须接受合成键盘事件。
    """
    if not _QUARTZ_OK or not text:
        return False
    try:
        for ch in text:
            down = CGEventCreateKeyboardEvent(None, 0, True)
            CGEventKeyboardSetUnicodeString(down, len(ch), ch)
            up = CGEventCreateKeyboardEvent(None, 0, False)
            CGEventKeyboardSetUnicodeString(up, len(ch), ch)
            if pid > 0 and CGEventPostToPid is not None:
                CGEventPostToPid(pid, down)
                CGEventPostToPid(pid, up)
            else:
                CGEventPost(kCGHIDEventTap, down)
                CGEventPost(kCGHIDEventTap, up)
            time.sleep(0.005)
        return True
    except Exception:
        logger.exception("type: failed (pid=%s)", pid)
        return False


def fill_fields(
    values: list[str],
    *,
    secret: list[bool] | None = None,
    pid: int = 0,
    delay_ms: int = 60,
    submit: bool = False,
    should_continue=None,
) -> tuple[bool, str]:
    """按顺序把值投进目标应用的连续字段。

    文本走剪贴板 + Cmd+V；密码走合成键入。每段之间按 Tab。
    `should_continue` 每段前调用一次，返回 False 就停（前台变了）。
    返回 (是否全部完成, 地址：ok / stopped / failed:<i>)。
    """
    secret = list(secret or [False] * len(values))
    original = get_clipboard() if any(not s for s in secret) else None
    try:
        for i, value in enumerate(values):
            if should_continue is not None and not should_continue():
                return False, "stopped"
            ok = type_text(value, pid) if secret[i] else (
                set_clipboard(value) and paste_at_cursor(pid)
            )
            if not ok:
                return False, f"failed:{i}"
            time.sleep(max(0, delay_ms) / 1000.0)
            if i < len(values) - 1 and not _post_key(_VK_TAB, pid):
                return False, f"failed:{i}"
        if submit:
            _post_key(_VK_RETURN, pid)
        return True, "ok"
    finally:
        if original is not None:
            set_clipboard(original)
