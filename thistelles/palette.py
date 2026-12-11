"""全机唤出的输入纸条。

打字或听写都先落在这里，回车再走原来的 inserter.deliver。
面板打开时，桌面上的那根荆棘藤改画在纸条里，不另起一条。
"""

import logging
import time

import objc
from AppKit import (
    NSAnimationContext,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSBoldFontMask,
    NSButton,
    NSColor,
    NSFloatingWindowLevel,
    NSFont,
    NSFontManager,
    NSLayoutManager,
    NSMutableParagraphStyle,
    NSTextStorageEditedCharacters,
    NSMakeRect,
    NSRunningApplication,
    NSScreen,
    NSScrollView,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSImage,
    NSTextAttachment,
    NSTextView,
    NSUnderlineStyleSingle,
    NSView,
    NSWindow,
    NSWorkspace,
    NSApplicationDidBecomeActiveNotification,
)
from Foundation import (
    NSAttributedString,
    NSMutableAttributedString,
    NSNotificationCenter,
    NSObject,
)

from Quartz import CGColorCreateGenericRGB

from . import app_icon
from . import config as cfg
from . import motion, pipe, snippets, style as style_mod, tok, waveform
from .keymap import (
    FLAG_ALT,
    FLAG_CMD,
    FLAG_CTRL,
    FLAG_SHIFT,
    NAV_ENTER,
    NAV_EXIT,
    NAV_NEXT,
    NAV_PASS,
    NAV_PREV,
    NAV_STAY,
    RETURN_ARM,
    RETURN_IGNORE,
    RETURN_IME,
    RETURN_NEWLINE,
    RETURN_PICK,
    RETURN_SEND,
    edit_action,
    is_snippet_save_key,
    nav_action,
    nav_key_action,
    return_key_action,
)

try:
    from AppKit import NSApplicationActivateIgnoringOtherApps
except ImportError:
    NSApplicationActivateIgnoringOtherApps = 1 << 1

try:
    from AppKit import NSScrollerKnobStyleLight
except ImportError:
    NSScrollerKnobStyleLight = 2

logger = logging.getLogger(__name__)

WIN_W, WIN_H = 760, 600
_PAD = 16
_RETURN = (36, 76)
_DELETE = (51, 117)  # Backspace / Forward Delete
_ESCAPE = 53
_TAB = 48
_SPACE = 49
_DOWN = 125
_UP = 126
_LEFT = 123
_RIGHT = 124
_ROW_H = 34
_LIST_CAP = 5
# 普通回车按住多久才送出。中文输入法里按一下回车是确认未上屏的字母，
# 要给这一下留出「短按」的余地，抖一下不该把整段送走。
_RETURN_HOLD = 0.4


def front_app() -> tuple[str, str]:
    try:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return "", ""
        return str(app.bundleIdentifier() or ""), str(app.localizedName() or "")
    except Exception:
        return "", ""


def front_app_pid() -> int:
    """当前前台应用的 pid；拿不到返回 0。

    为什么要 pid：只记 bundle id 时，恢复焦点会遍历 runningApplications 找第一个
    同 bundle 的实例——同一个应用开了两个窗口、或者它中途重启过，就会激活错的那个，
    或者静默失败（旧实现只 logger.debug，用户看到的是"投递没了"）。
    """
    try:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return 0
        return int(app.processIdentifier())
    except Exception:
        return 0


def _own_bundle() -> str:
    try:
        return str(NSRunningApplication.currentApplication().bundleIdentifier() or "")
    except Exception:
        return ""


def _rgba(r, g, b, a=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(r / 255.0, g / 255.0, b / 255.0, a)


def _color(value, alpha=1.0):
    """`#RRGGBB` → NSColor。写错了退回白色，不让排版把面板弄挂。"""
    try:
        text = str(value).lstrip("#")
        if len(text) != 6:
            raise ValueError(value)
        r = int(text[0:2], 16)
        g = int(text[2:4], 16)
        b = int(text[4:6], 16)
    except Exception:
        r = g = b = 0xFF
    return _rgba(r, g, b, alpha)


def _cg(r, g, b, a=1.0):
    # NSColor.CGColor() 在 PyObjC 里是无类型指针，图层可能拿到已释放的颜色。
    return CGColorCreateGenericRGB(r / 255.0, g / 255.0, b / 255.0, a)


def _begin_anim(duration, completion=None):
    """开一段动画分组：时长从 motion 读，曲线用强 ease-out。

    QuartzCore 拿不到控制点时只保留时长，不影响显隐。
    """
    NSAnimationContext.beginGrouping()
    ctx = NSAnimationContext.currentContext()
    ctx.setDuration_(duration)
    fn = motion.timing_function()
    if fn is not None:
        ctx.setTimingFunction_(fn)
    if completion is not None:
        ctx.setCompletionHandler_(completion)


def _row_title(row: dict, ink, dim, accent, width):
    kind = row.get("kind")
    room = max(18, int((width - 36) / 13))
    if kind == "skill":
        name = row.get("name") or ""
        body = (row.get("description") or "").replace("\n", " ")
        body_room = max(8, room - len(name))
        if len(body) > body_room:
            body = body[:body_room] + "…"
        full = name + "  " + body
        text = NSMutableAttributedString.alloc().initWithString_(full)
        text.setAttributes_range_(
            {"NSFont": NSFont.systemFontOfSize_(13), "NSColor": dim},
            (0, len(full)),
        )
        text.setAttributes_range_(
            {
                "NSFont": NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.5),
                "NSColor": accent,
            },
            (0, len(name)),
        )
        return text
    if kind == "snippet":
        mark = "片段 "
        label = (row.get("token") or "").lstrip(";")
        body = (row.get("text") or "").replace("\n", " ")
        body_room = max(8, room - len(mark) - len(label))
        if len(body) > body_room:
            body = body[:body_room] + "…"
        full = mark + label + "  " + body
        text = NSMutableAttributedString.alloc().initWithString_(full)
        text.setAttributes_range_(
            {"NSFont": NSFont.systemFontOfSize_(13), "NSColor": dim},
            (0, len(full)),
        )
        text.setAttributes_range_(
            {
                "NSFont": NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.5),
                "NSColor": accent,
            },
            (0, len(mark) + len(label)),
        )
        return text
    count = f"×{int(row.get('count') or 0)}  "
    mark = "刺 " if kind == "thorn" else ""
    app = row.get("app_name") or ""
    app = f"{app}  " if app else ""
    body = (row.get("text") or "").replace("\n", " ")
    prefix = len(mark) + len(count) + len(app)
    if len(body) > max(8, room - prefix):
        body = body[: max(8, room - prefix)] + "…"
    full = mark + count + app + body
    text = NSMutableAttributedString.alloc().initWithString_(full)
    tone = ink if kind == "thorn" else dim
    text.setAttributes_range_(
        {"NSFont": NSFont.systemFontOfSize_(13), "NSColor": tone},
        (0, len(full)),
    )
    text.setAttributes_range_(
        {
            "NSFont": NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.5),
            "NSColor": accent,
        },
        (0, len(mark) + len(count)),
    )
    return text


class KeyPanel(NSWindow):
    def canBecomeKeyWindow(self):
        return True

    def canBecomeMainWindow(self):
        return True

    # 无边框窗口默认不能成为 key，签名不对时 PyObjC 会丢掉这个返回值。
    canBecomeKeyWindow = objc.selector(canBecomeKeyWindow, signature=b"B@:")
    canBecomeMainWindow = objc.selector(canBecomeMainWindow, signature=b"B@:")


class SlipText(NSTextView):
    def initWithFrame_(self, frame):
        self = objc.super(SlipText, self).initWithFrame_(frame)
        if self is None:
            return None
        self.palette = None
        return self

    def acceptsFirstMouse_(self, _event):
        return True

    # ── 模板骨架守卫 ──────────────────────────────────────────
    # 模板的预设文字不可删。所有编辑（退格 / 删除 / 剪切 / 拖拽 / 输入法）
    # 都会经过 shouldChangeTextInRange，所以判断**只放在这一处**。
    # 分散到各个按键处理里一定会漏。
    TT_SKELETON = "TTSkeleton"
    TT_TAG = "TTTag"
    TT_TAG_NAME = "TTTagName"
    TT_SKILL = "TTSkill"

    def shouldChangeTextInRange_replacementString_(self, rng, replacement):
        """骨架守卫 + 交给 NSTextView 的原始实现。

        **必须调 super**：NSTextView 正是在这个方法里登记撤销的
        （一次编辑一组，连续键入由它自己合并）。早先只做守卫、
        直接 return True，整条撤销链就此断开——⌘Z 永远无事发生，
        主人看到的「聚合 input 没有撤销」就是这么来的。
        """
        storage = self.textStorage()
        if storage is None:
            return True
        loc = int(rng[0])
        length = int(rng[1])
        if length > 0:
            limit = min(loc + length, int(storage.length()))
            for i in range(loc, limit):
                try:
                    value, _ = storage.attribute_atIndex_effectiveRange_(
                        self.TT_SKELETON, i, None
                    )
                except Exception:
                    value = None
                if value:
                    owner = self.palette
                    if owner is not None:
                        owner.flash_skeleton_guard()
                    return False
        return objc.super(
            SlipText, self
        ).shouldChangeTextInRange_replacementString_(rng, replacement)

    def drawRect_(self, rect):
        """绘制入口。

        **装饰性绘制全部包在 try 里**，只有 super 必须跑。

        理由是一次真实闪退：`_draw_tag_backgrounds` 里用了 `NSBezierPath`
        却忘了导入。绘制回调里抛出的异常会被 PyObjC 转成 ObjC 异常，
        NSApplication 直接 _crashOnException → SIGTRAP，整个应用没了，
        日志里一个字都没有。

        自定义装饰画不出来顶多不好看，不该让人丢失正在写的正文。
        super 不包——它的异常是真问题，得暴露出来。
        """
        try:
            self._draw_tag_backgrounds()
        except Exception:
            logger.exception("palette: tag 背景绘制失败")
        objc.super(SlipText, self).drawRect_(rect)
        owner = self.palette
        if owner is None:
            return
        try:
            self._draw_overlays(owner)
        except Exception:
            logger.exception("palette: 装饰绘制失败")

    def _draw_overlays(self, owner):
        """占位符与灰色后缀。与正文无关的装饰，失败不影响可用性。"""
        text = str(self.string() or "")
        if not text:
            self._paint_text(
                getattr(owner, "_placeholder", ""), self._origin_point(), owner._dim
            )
            return
        suffix = getattr(owner, "_suffix", "") or ""
        if not suffix:
            return
        span = self.selectedRange()
        if int(span.length) != 0 or int(span.location) != len(text):
            return
        shown = suffix.replace("\n", " ↵ ")
        if len(shown) > 48:
            shown = shown[:48] + "…"
        self._paint_text(shown, self._tail_point(), owner._dim)

    def _draw_tag_backgrounds(self):
        """给带 TTTag 属性的范围画圆角底。

        为什么用属性 + 自绘而不是 NSTextAttachment：属性方案里文字仍是真文字，
        复制、搜索、送出全都是自然行为，不需要额外把 tag 展开。
        """
        storage = self.textStorage()
        owner = self.palette
        if storage is None or owner is None:
            return
        total = int(storage.length())
        if total == 0:
            return
        layout = self.layoutManager()
        container = self.textContainer()
        if layout is None or container is None:
            return
        origin = self.textContainerOrigin()
        pad = 0.0
        try:
            pad = float(container.lineFragmentPadding())
        except Exception:
            pass
        index = 0
        while index < total:
            try:
                value, effective = storage.attribute_atIndex_effectiveRange_(
                    self.TT_TAG, index, None
                )
            except Exception:
                break
            if value:
                length = int(effective[1]) if effective else 1
                glyph = layout.glyphIndexForCharacterAtIndex_(index)
                rect = layout.boundingRectForGlyphRange_inTextContainer_(
                    (glyph, length), container
                )
                box = NSMakeRect(
                    origin.x + pad + rect.origin.x - 3,
                    origin.y + rect.origin.y - 1,
                    rect.size.width + 6,
                    rect.size.height + 2,
                )
                path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(box, 4, 4)
                owner._tag_fill.set()
                path.fill()
                index += max(1, length)
            else:
                index += 1

    def _paint_text(self, text, point, color):
        if not text:
            return
        owner = self.palette
        font = getattr(owner, "_base_font", None) or self.font()
        if font is None:
            font = NSFont.systemFontOfSize_(16)
        drawn = NSMutableAttributedString.alloc().initWithString_(text)
        drawn.setAttributes_range_(
            {"NSFont": font, "NSColor": color},
            (0, len(text)),
        )
        drawn.drawAtPoint_(point)

    def _origin_point(self):
        origin = self.textContainerOrigin()
        pad = 0.0
        container = self.textContainer()
        if container is not None:
            pad = float(container.lineFragmentPadding())
        return (origin.x + pad, origin.y)

    def _tail_point(self):
        layout = self.layoutManager()
        container = self.textContainer()
        origin = self.textContainerOrigin()
        n = len(str(self.string() or ""))
        if layout is None or container is None or n == 0:
            return self._origin_point()
        glyph = layout.glyphIndexForCharacterAtIndex_(n - 1)
        rect = layout.boundingRectForGlyphRange_inTextContainer_((glyph, 1), container)
        return (origin.x + rect.origin.x + rect.size.width, origin.y + rect.origin.y)

    def mouseDown_(self, event):
        """点击命中 tag 时弹出片段原文预览。

        为什么放在 mouseDown_ 而不是用 NSLinkAttributeName：链接属性会带来
        蓝色下划线样式，还会被当成 URL 参与复制与拖拽，副作用太多。
        这里只做一次位置命中检测——点中了就弹窗，没点中就完全交给
        NSTextView 走原来的选中与拖动逻辑（不能拦，否则选不了字）。

        **装饰性判断整段包在 try 里**：光标定位是输入框最基本的操作。
        早先这里的位置换算把 PyObjC 返回的 `(index, fraction)` 元组当整数
        用，每次都抛 TypeError，异常穿过 ObjC 回调后整次点击被丢掉——
        表现就是「鼠标点击不会让光标到对应位置」。以后再有类似错误，
        也必须退回 super，不能连累定位。
        """
        owner = self.palette
        if owner is not None:
            try:
                token = self._tag_at_event(event)
            except Exception:
                logger.exception("palette: tag 命中检测失败")
                token = None
            if token is not None:
                owner.show_tag_preview(token)
                return
        objc.super(SlipText, self).mouseDown_(event)

    def rightMouseDown_(self, event):
        """在图片上按右键：复制 / 删除。

        图片没有别的交互入口（不像 tag 可以点开预览），右键菜单是它
        唯一的操作面。命中不到图就交回 NSTextView。
        """
        owner = self.palette
        image = self._attachment_at_event(event)
        if owner is not None and image is not None:
            owner.show_image_menu(image, event)
            return
        objc.super(SlipText, self).rightMouseDown_(event)

    def _char_index_at_event(self, event):
        """窗口坐标 → 字符位置。拿不到返回 None。

        `characterIndexForPoint...` 在 PyObjC 里返回 **(index, fraction)**
        元组，不是单个整数。早先直接拿它和整数比大小，每次都抛
        TypeError，于是点击、右键全部失效。
        """
        storage = self.textStorage()
        layout = self.layoutManager()
        container = self.textContainer()
        if storage is None or layout is None or container is None:
            return None
        try:
            point = self.convertPoint_fromView_(event.locationInWindow(), None)
            origin = self.textContainerOrigin()
            in_container = (
                point.x - origin.x - float(container.lineFragmentPadding()),
                point.y - origin.y,
            )
            result = layout.characterIndexForPoint_inTextContainer_fractionOfDistanceBetweenInsertionPoints_(
                in_container, container, None
            )
            index = int(result[0]) if isinstance(result, tuple) else int(result)
        except Exception:
            return None
        if not (0 <= index < int(storage.length())):
            return None
        return index

    def _attachment_at_event(self, event):
        """事件位置的图片附件；没命中返回 None。"""
        index = self._char_index_at_event(event)
        if index is None:
            return None
        try:
            value, _ = self.textStorage().attribute_atIndex_effectiveRange_(
                "NSAttachment", index, None
            )
        except Exception:
            return None
        return value if value is not None else None

    def _tag_at_event(self, event):
        """屏幕坐标 → 字符位置 → 该位置的 tag 名字。没命中返回 None。"""
        index = self._char_index_at_event(event)
        if index is None:
            return None
        storage = self.textStorage()
        try:
            value, _ = storage.attribute_atIndex_effectiveRange_(
                self.TT_TAG_NAME, index, None
            )
        except Exception:
            return None
        return str(value) if value else None

    def keyDown_(self, event):
        owner = self.palette
        try:
            if owner is not None and owner.handleKey_(event):
                return
        except Exception:
            logger.exception("palette: key failed")
            return
        objc.super(SlipText, self).keyDown_(event)

    def keyUp_(self, event):
        # 回车抬起：普通回车只是「按下」不算送出。抬起就撤掉计时，
        # 不补一次 send()——长按够久的那些已经被 handleKey_ 送去出了。
        # 仍转给 super，输入法也要看到这次抬起。
        owner = self.palette
        try:
            if owner is not None and int(event.keyCode()) in _RETURN:
                owner.returnReleased()
        except Exception:
            logger.exception("palette: key up failed")
        objc.super(SlipText, self).keyUp_(event)

    # 菜单栏应用没有编辑菜单，⌘C/⌘X/⌘V/⌘A/⌘Z 没有菜单项替它们收键。
    # NSTextView 的编辑动作本来靠菜单项接住这些组合键，这里直接认领。
    _DIRECT_EDITS = ("selectAll", "copy", "cut", "paste")

    def performKeyEquivalent_(self, event):
        flags = int(event.modifierFlags())
        cmd = bool(flags & FLAG_CMD)
        ctrl = bool(flags & FLAG_CTRL)
        alt = bool(flags & FLAG_ALT)
        owner = self.palette
        # ⌘S：把当前输入框存成片段。只由面板认领，不占复制/粘贴/撤销。
        if owner is not None and is_snippet_save_key(
            int(event.keyCode()),
            shift=bool(flags & FLAG_SHIFT),
            alt=alt,
            ctrl=ctrl,
            cmd=cmd,
        ):
            if owner._save_snippet_request():
                return True
        # 只认 ⌘（可以叠 ⇧）。⌃/⌥ 一起按下时不抢，交给 super。
        if cmd and not (ctrl or alt):
            action = edit_action(int(event.keyCode()), shift=bool(flags & FLAG_SHIFT))
            if action is not None and self._run_edit(action):
                return True
            nav = nav_action(
                int(event.keyCode()),
                shift=bool(flags & FLAG_SHIFT),
                alt=alt,
                ctrl=ctrl,
                cmd=cmd,
            )
            if nav is not None and self._run_nav(nav):
                return True
        return objc.super(SlipText, self).performKeyEquivalent_(event)

    def _run_nav(self, action):
        """执行 NSTextView 的移动/删除动作（⌘←、⌘⌫ 等）。

        直接按名字调视图自己的方法：这些动作在普通应用里由编辑菜单接住，
        我们只能自己派发。
        """
        method = getattr(self, action + "_", None)
        if method is None:
            return False
        try:
            method(None)
        except Exception:
            logger.exception("palette: nav action failed: %s", action)
            return False
        return True

    def _run_edit(self, action):
        if action in self._DIRECT_EDITS:
            method = getattr(self, action + "_", None)
            if method is None:
                return False
            method(None)
            return True
        if action in ("undo", "redo"):
            # 直接问自文本视图的 undoManager。不靠响应链找 `undo:`：
            # 菜单栏应用没有编辑菜单，响应链上谁接这个动作取决于
            # AppKit 版本，接不住时表现是「按了没反应」，很难查。
            manager = self.undoManager()
            if manager is None:
                return False
            if action == "undo" and not manager.canUndo():
                return True          # 没有可撤的，也算认领：别让它继续下传
            if action == "redo" and not manager.canRedo():
                return True
            getattr(manager, action)()
            return True
        # 其余编辑动作（剪切等之外的少数）仍走标准的响应链派发。
        return bool(self.tryToPerform_with_(action + ":", None))


class Palette(NSObject):
    def initWithApp_(self, app):
        self = objc.super(Palette, self).init()
        if self is None:
            return None
        self.app = app
        self.window = None
        self.slip = None
        self.thorn = None
        self.scroll = None
        self.listView = None
        self.modeLabel = None
        self.hintLabel = None
        self._open = False
        self._gen = 0
        self._watching = False
        self._placeholder = ""
        self._suffix = ""
        self._hint = ""
        self._promoted = False
        self._mute = False
        self._pick = None
        self._rows = []
        self._row_notes = []
        self._list_offset = 0  # 列表当前从第几行开始显示
        self._snippet_edit = False
        self._hidden_for_capture = False
        # 模板模式：进入后骨架不可删，Tab 在插值位之间跳。
        self._template = None        # 当前模板的 dict；None = 草稿模式
        self._slots = []             # [(offset, name)]，渲染后的位置
        self._slot_index = 0
        # 同名插值位联动用：上一次看到的「插值位文字快照」。
        # 键是名字，值是该名字当前在正文里的文字。编辑后与当前值比对，
        # 变了就把同名位置一起改写。
        self._slot_values: dict[str, str] = {}
        self._tag_preview = None
        self._syncing = False
        # 输入框里的图片。[{attachment, png, added}]，按插入顺序。
        # 为什么自己记：NSTextAttachment 是 ObjC 对象，挂不上 Python 属性；
        # 而「右键复制」与「60 秒自动消失」都要按对象找它现在的位置。
        self._images = []
        self._template_names = []    # 菜单里列出的模板名
        self._template_forms = {}    # name -> fields（None 表示文本模板）
        self._template_pick = None   # 菜单高亮的序号
        self._form = None            # 当前进入的表单 fields；None = 文本模板
        self._editor = None          # 侧面板（模板/表单编辑）
        self._editing_token = None
        self._return_held = False
        # 能力注册表：这里登记面板「能做什么」。新增能力只改这一处，
        # 不需要到键位分发里加分支。
        from . import editor_capabilities as _ec

        self._capabilities = _ec.build_default_registry(
            preview_open=lambda: self._tag_preview is not None,
            tr=self.app._tr,
        )
        self._target = ("", "")
        self._target_pid = 0
        self._theme = {}
        self._ink = _rgba(0xED, 0xED, 0xEF)
        self._dim = _rgba(0x8A, 0x8F, 0x98)
        self._accent = _rgba(0x9D, 0x8F, 0xF0)
        # tag 底色：比正文暗一点，能看出来是「一段被标记的东西」但不刺眼。
        self._tag_fill = _rgba(0x9D, 0x8F, 0xF0, 0.22)
        self._locking = False
        self._load_theme()
        self._typing = {
            "NSFont": self._base_font,
            "NSColor": self._ink,
            "NSParagraphStyle": self._base_para,
        }
        return self

    def _load_theme(self):
        """从 config 读排版主题，重建字体与颜色。

        所有风格参数都在 `style.DEFAULT_THEME`，用户可用 config 的
        `palette_style` 覆盖；这里只做「主题 → AppKit 对象」的翻译。
        """
        theme = style_mod.theme_from_config(self.app.config_get)
        self._theme = theme
        size = float(theme["font_size"])
        self._base_font = NSFont.systemFontOfSize_(size)
        self._mono_font = (
            NSFont.userFixedPitchFontOfSize_(max(11.0, size - 1.0))
            or self._base_font
        )
        manager = NSFontManager.sharedFontManager()
        self._bold_font = (
            manager.convertFont_toHaveTrait_(self._base_font, NSBoldFontMask)
            or self._base_font
        )
        self._ink = _color(theme["text_color"])
        self._dim = _color(theme["dim_color"])
        self._accent = _color(theme["accent_color"])
        self._heading_color = _color(theme["heading_color"])
        self._quote_color = _color(theme["quote_color"])
        self._code_color = _color(theme["code_color"])
        self._code_fill = _color(theme["code_fill"])
        self._skeleton_color = _color(theme["skeleton_color"])
        self._tag_text_color = _color(theme["tag_text_color"])
        self._skill_color = _color(theme["skill_color"])
        self._tag_fill = _color(
            theme["tag_fill"], float(theme["tag_fill_alpha"])
        )
        self._para_cache = {}
        self._base_para = self._make_para(self._base_font)
        self._line_style = self._base_para
        if getattr(self, "_typing", None) is not None:
            # 面板开着时改了配置，下一次 show() 会走到这里：输入属性也要跟着换。
            self._typing = {
                "NSFont": self._base_font,
                "NSColor": self._ink,
                "NSParagraphStyle": self._base_para,
            }

    def _make_para(self, font, before=0.0, after=0.0, head=0.0, first=0.0):
        """按主题造一个段落样式。

        行高用 minimumLineHeight 固定：中文字形 16pt、英文字形 18pt，
        混着打时整行会跳一下，固定住才稳。

        按参数缓存：每次按键都整段重排，同一种块样式会被反复要，
        不缓存就是每键几十个新对象。
        """
        key = (id(font), float(before), float(after), float(head), float(first))
        cached = self._para_cache.get(key)
        if cached is not None:
            return cached
        style = NSMutableParagraphStyle.alloc().init()
        base = NSLayoutManager.alloc().init().defaultLineHeightForFont_(font)
        style.setMinimumLineHeight_(base + float(self._theme["line_gap"]))
        style.setLineSpacing_(float(self._theme["line_gap"]))
        style.setParagraphSpacing_(float(after))
        style.setParagraphSpacingBefore_(float(before))
        style.setHeadIndent_(float(head))
        style.setFirstLineHeadIndent_(float(first))
        self._para_cache[key] = style
        return style

    def is_open(self):
        return bool(self._open)

    def begin_snippet_edit(self):
        """在当前面板里改片段。已经写着的字留着，当作正文。"""
        self._snippet_edit = True
        self._editing_token = None
        self._hint = ""
        if self._open:
            self._refresh_header()
            self._refresh_rows()
            self._focus_slip()
            return
        self.show()

    def toggle(self):
        if self._open:
            self.close()
        else:
            self.show()

    def show(self):
        self._load_template_names()
        self._template_pick = None
        self._cancel_return_hold()
        self._capture_target()
        self._load_theme()
        self._promote()
        self._activate_self()
        if self.window is None:
            self._build()
        else:
            # 上次降级/动画异常后可能留下「visible 但不在屏上」的状态，
            # 这种窗口 orderFront 是空操作，必须先下屏再上屏。
            try:
                if self.window.alphaValue() < 0.99 or not self.window.isOnActiveSpace():
                    self.window.orderOut_(None)
                    self.window.setAlphaValue_(1.0)
                    self.window.setFrameOrigin_(self._origin())
            except Exception:
                logger.debug("palette: show heal failed", exc_info=True)
        self._refresh_header()
        self._refresh_rows()
        self._restyle()
        # 面板关着的这段时间计时器被取消了，这里补一次「按年龄清理」：
        # 不然关掉两分钟再打开，过期的截图还挂在那里。
        self.expire_images()
        self._open = True
        self.app._slip_open = True
        # 全局热键唤出时，这一拍应用往往还没激活，makeKey 会被丢掉。
        # 当时抢一次，激活落定后再抢一次。这两次只抢焦点，不重播出现动画。
        self._watch_active()
        self._gen = motion.next_generation(self._gen)
        self._play_show(self._gen, self._origin())
        self.focusSlip()
        self.performSelector_withObject_afterDelay_("focusSlip", None, 0.15)
        logger.info("palette: open -> %s", self._target[1] or "?")

    def _play_show(self, gen, origin):
        """先把窗口藏在最终位置下方 8pt，再 0.18s ease-out 收到 alpha 1 与最终原点。"""
        win = self.window
        if win is None:
            return
        size = win.frame().size
        start = ((origin[0], origin[1] - motion.SLIDE), size)
        end = (origin, size)
        win.setAlphaValue_(0.0)
        win.setFrame_display_(start, False)
        win.orderFrontRegardless()

        def on_finish():
            # 已经关上了：不许把 alpha 留在 1 的收尾路径上。
            if not motion.completion_may_settle(gen, self._gen, True, self._open):
                return
            win.setAlphaValue_(1.0)
            win.setFrameOrigin_(origin)

        _begin_anim(motion.PANEL_SHOW, on_finish)
        win.animator().setAlphaValue_(1.0)
        win.animator().setFrame_display_(end, False)
        NSAnimationContext.endGrouping()

    def close(self):
        self._shut_down(True)

    def hide_for_capture(self):
        """截图前临时藏起来，但**不算关闭**。

        为什么不能直接 `close()`：close 会 `_activate_target()` 把焦点还给
        打开面板时的那个应用，同时把 `_open` 置假。结果是框选完面板已经没了，
        截图也就没法放回面板里。

        这里只做两件事：窗口 orderOut、记住自己原本是开着的。框选结束后
        调 `restore_after_capture()` 原样回来。
        """
        self._hidden_for_capture = bool(self._open)
        win = self.window
        if win is not None:
            # 立刻隐藏，不要动画：框选层马上要全屏出现，动画会盖在它上面。
            self._gen = motion.next_generation(self._gen)
            win.orderOut_(None)
            win.setAlphaValue_(1.0)
            win.setFrameOrigin_(self._origin())

    def restore_after_capture(self):
        """框选完把面板放回来。原本没开就什么都不做。"""
        if getattr(self, "_hidden_for_capture", False):
            self._hidden_for_capture = False
            win = self.window
            if win is not None:
                win.orderFrontRegardless()
                self._focus_slip()

    def _shut_down(self, restore):
        if self._editor is not None:
            self._close_editor()
        was = self._open
        self._open = False
        self._snippet_edit = False
        self._editing_token = None
        self.close_tag_preview()
        self._cancel_return_hold()
        self._cancel_image_expiry()
        self.app._slip_open = False
        if restore and was:
            self._activate_target()
        win = self.window
        if win is None:
            self._demote()
            return
        self._gen = motion.next_generation(self._gen)
        if not was:
            win.orderOut_(None)
            self._demote()
            return
        self._play_hide(self._gen, win)

    def _play_hide(self, gen, win):
        """0.14s ease-out 把 alpha 收到 0、原点下移 8pt；完成回调里再 orderOut。"""
        frame = win.frame()
        end = ((frame.origin.x, frame.origin.y - motion.SLIDE), frame.size)

        def on_finish():
            # 期间又被打开：不许 orderOut，也不许把 alpha 打回 0。
            if not motion.completion_may_settle(gen, self._gen, False, self._open):
                return
            win.orderOut_(None)
            # 复位，下次打开才不会从看不见/偏移的状态起步。
            win.setAlphaValue_(1.0)
            win.setFrameOrigin_(self._origin())
            # 窗口下了屏再降级激活策略；顺序反了会把窗口卡成「可见但不在屏上」。
            self._demote()

        _begin_anim(motion.PANEL_HIDE, on_finish)
        win.animator().setAlphaValue_(0.0)
        win.animator().setFrame_display_(end, False)
        NSAnimationContext.endGrouping()

    def toggle_editor(self):
        """⌘E：在同一个窗口右侧展开/收起管理视图。"""
        if self._editor is not None:
            self._close_editor()
            return
        self._open_manager()

    def _editor_height(self):
        return self.window.frame().size.height

    def _mount_editor(self, obj, view):
        """第一次展开：把视图放右侧，窗口向右长。"""
        from . import template_editor

        frame = self.window.frame()
        view.setFrame_(((WIN_W, 0), (template_editor.WIDTH, frame.size.height)))
        self.window.contentView().addSubview_(view)
        self._editor = obj
        self._editor_frame = frame
        new_w = frame.size.width + template_editor.WIDTH
        x = frame.origin.x
        screen = NSScreen.mainScreen().visibleFrame()
        if x + new_w > screen.origin.x + screen.size.width:
            x = screen.origin.x + screen.size.width - new_w
        self.window.setFrame_display_(((x, frame.origin.y), (new_w, frame.size.height)), True)

    def _replace_editor(self, obj, view):
        """已经展开：换掉右侧内容，不再改窗口大小。"""
        from . import template_editor

        if self._editor is not None and self._editor.view is not None:
            self._editor.view.removeFromSuperview()
        view.setFrame_(((WIN_W, 0), (template_editor.WIDTH, self._editor_height())))
        self.window.contentView().addSubview_(view)
        self._editor = obj

    def _open_manager(self):
        from . import manager_view, template_editor

        manager = manager_view.ManagerView(
            self._manage_open, self._manage_new, self._manage_delete, self._close_editor
        )
        view = manager.build(template_editor.WIDTH, self._editor_height())
        if self.window.frame().size.width > WIN_W:
            self._replace_editor(manager, view)
        else:
            self._mount_editor(manager, view)

    def _back_to_manager(self):
        if self._editor is not None and self._editor.view is not None:
            self._editor.view.removeFromSuperview()
        self._editor = None
        self._open_manager()

    def _manage_open(self, kind, key):
        from . import item_editor, template_editor, templates as tpl

        if kind == "template":
            data = tpl.get_template(key)
            if data and data.get("fields"):
                editor = template_editor.TemplateEditorView(
                    self._save_editor, self._back_to_manager
                )
                view = editor.build(data, template_editor.WIDTH, self._editor_height())
                self._replace_editor(editor, view)
                editor.focus()
                return
            editor = item_editor.TextItemView(
                "template", self._back_to_manager, self._back_to_manager, self._back_to_manager
            )
            view = editor.build(key, template_editor.WIDTH, self._editor_height())
            self._replace_editor(editor, view)
            editor.focus()
            return
        editor = item_editor.TextItemView(
            "snippet", self._back_to_manager, self._back_to_manager, self._back_to_manager
        )
        view = editor.build(key, template_editor.WIDTH, self._editor_height())
        self._replace_editor(editor, view)
        editor.focus()

    def _manage_new(self, kind, subtype=None):
        from . import item_editor, template_editor

        if kind == "template" and subtype == "text":
            editor = item_editor.TextItemView(
                "template", self._back_to_manager, self._back_to_manager, self._back_to_manager
            )
            view = editor.build(None, template_editor.WIDTH, self._editor_height())
            self._replace_editor(editor, view)
            editor.focus()
            return
        if kind == "template":
            editor = template_editor.TemplateEditorView(
                self._save_editor, self._back_to_manager
            )
            view = editor.build(None, template_editor.WIDTH, self._editor_height())
            self._replace_editor(editor, view)
            editor.focus()
            return
        editor = item_editor.TextItemView(
            "snippet", self._back_to_manager, self._back_to_manager, self._back_to_manager
        )
        view = editor.build(None, template_editor.WIDTH, self._editor_height())
        self._replace_editor(editor, view)
        editor.focus()

    def _manage_delete(self, kind, key):
        from . import snippets, templates as tpl

        if kind == "template":
            tpl.delete_template(key)
            self._load_template_names()
            self._refresh_header()
        else:
            snippets.delete_snippet(key)

    def _close_editor(self):
        if self._editor is None:
            return
        if self._editor.view is not None:
            self._editor.view.removeFromSuperview()
        self._editor = None
        frame = getattr(self, "_editor_frame", None)
        if frame is not None:
            self.window.setFrame_display_(frame, True)
        self._focus_slip()

    def _save_editor(self, name, fields):
        from . import templates as tpl

        errors = tpl.save_form(name, fields)
        if errors:
            return errors
        self._load_template_names()
        self._refresh_header()
        self._back_to_manager()
        return []

    def _editor_closed(self):
        self._close_editor()

    def _form_values(self, text):
        """把表单正文按字段标签拆成值；密码不取正文（正文里是圆点）。"""
        from . import form_render

        return form_render.parse(self._form or [], text)

    def send(self):
        text = self._plain().replace("\ufffc", "").strip()
        logger.info("palette: send (form=%s)", bool(self._form))
        has_images = self.attachment_count() > 0
        # 有图时即使没有文字也要能送出——一张截图本身就是内容。
        if not text and not has_images:
            return
        target = self._target
        form = self._form
        if form is not None:
            if not self.app.prepare_form(form):
                return
            values, secret = self._form_values(text)
            self._pick = None
            self._cancel_return_hold()
            self._shut_down(True)
            self._reset_board()
            try:
                self.app.commit_form(
                    form, values, secret, target, self._target_pid
                )
            except Exception:
                logger.exception("palette: form commit failed")
            return
        rtfd = self._export_rtfd() if has_images else None
        pngs = self._image_pngs() if has_images else None
        self._pick = None
        self._cancel_return_hold()
        self._shut_down(True)
        self._reset_board()
        try:
            if has_images:
                self.app.commit_palette_rich(
                    text, rtfd, target, pngs=pngs, pid=self._target_pid
                )
            else:
                self.app.commit_palette(text, target)
        except Exception:
            logger.exception("palette: commit failed")

    def _reset_board(self):
        """送出后清空正文，并丢掉撤销栈。

        为什么连撤销栈一起清：面板是复用的，送出后重开还是同一个
        NSTextView。留着上一条的撤销记录，重开后 ⌘Z 会把刚送出去
        的话倒回输入框，再按一次回车就送出第二遍——这不是撤销，
        是把旧内容倒车。
        """
        if self.slip is None:
            return
        self._mute = True
        try:
            self.slip.setString_("")
            self.slip.setTypingAttributes_(self._typing)
        finally:
            self._mute = False
        self._drop_undo()

    def _drop_undo(self):
        try:
            manager = self.slip.undoManager() if self.slip is not None else None
            if manager is not None:
                manager.removeAllActions()
        except Exception:
            logger.debug("palette: clear undo failed", exc_info=True)

    def _export_rtfd(self):
        """把输入框导出成**扁平 RTFD**（含图片附件）。

        为什么不是 RTF：`NSTextAttachment` 的图不是内联在图元里的，
        AppKit 会把它写成 RTFD 包（`TXT.rtf` + `Attachment.png`），
        `RTFDFromRange:` 返回的就是这个包的扁平字节流。
        早先把它当 `public.rtf` 写进剪贴板，目标应用按 RTF 解析，
        里面只有一个指向包内文件的 `\\NeXTGraphic`，图自然出不来。
        正确的类型是 `com.apple.flat-rtfd`。
        """
        if self.slip is None:
            return None
        try:
            storage = self.slip.textStorage()
            if storage is None or storage.length() == 0:
                return None
            n = int(storage.length())
            # 导出前摘掉面板自己的装饰属性（深色底上的浅色字、字号、底色）。
            # 不摘的话，粘到白底应用里就是一串几乎看不见的浅灰字。
            # 附件（NSAttachment）与文字本身保留。
            copy = storage.attributedSubstringFromRange_((0, n)).mutableCopy()
            for attribute in self._MANAGED_ATTRS:
                copy.removeAttribute_range_(attribute, (0, n))
            data = copy.RTFDFromRange_documentAttributes_((0, n), None)
            return bytes(data) if data else None
        except Exception:
            logger.exception("palette: 导出 RTFD 失败")
            return None

    def _attachment_spans(self):
        """当前还在输入框里的附件：[(attachment, location, length)]。"""
        out = []
        if self.slip is None:
            return out
        try:
            storage = self.slip.textStorage()
            length = int(storage.length())
            index = 0
            while index < length:
                result = storage.attribute_atIndex_effectiveRange_(
                    "NSAttachment", index, None
                )
                value = result[0] if result else None
                effective = result[1] if result and len(result) > 1 else None
                if value is not None:
                    span = int(effective[1]) if effective else 0
                    out.append((value, int(effective[0]) if effective else index, span))
                    index += max(1, span)
                else:
                    index += 1
        except Exception:
            logger.debug("palette: 扫描附件失败", exc_info=True)
        return out

    def _image_pngs(self):
        """输入框里现存的图片的原始 PNG 字节，按出现顺序。

        为什么要原始字节：RTFD 只对认富文本的目标有用。聊天窗口、图片框
        这类目标只认 `public.png` / TIFF，必须同时写一份图片类型。
        """
        spans = self._attachment_spans()
        out = []
        for item in self._images:
            for attachment, _loc, _length in spans:
                if attachment is item["attachment"]:
                    out.append(item["png"])
                    break
        return out


    def _insert_text(self, text):
        text = (text or "").strip()
        if not text or not self._open or self.slip is None:
            return
        # 输入框里有图片时**不能**走 _set_text：它用 `setString_` 整体重写，
        # 而 _plain() 把附件压成了 `￼` 占位符，写回去图就没了。
        # 这类情况一律在末尾追加，不让全文重写碰到附件。
        if self.attachment_count() > 0:
            self._append_text(text)
            return
        cur = self._plain()
        if cur and not cur[-1].isspace():
            text = " " + text
        self._set_text(cur + text)

    def _append_text(self, text):
        """在末尾追加纯文本，保留已有附件。"""
        try:
            from Foundation import NSAttributedString

            storage = self.slip.textStorage()
            if storage is None:
                return
            if storage.length() > 0:
                text = " " + text
            piece = NSAttributedString.alloc().initWithString_(text)
            if piece is None:
                return
            end = int(storage.length())
            if not _apply_edit(self, (end, 0), piece):
                return
            self.slip.setSelectedRange_((int(storage.length()), 0))
        except Exception:
            logger.exception("palette: 追加文字失败")

    def _insert_image(self, png):
        """把一张截图放进输入框，作为可粘贴的图片附件。

        为什么走 NSTextAttachment 而不是「保存路径 + 插入路径文字」：
        用户要的是「图片和文字一起管理再粘贴」。附件在 text storage 里，
        复制时会被序列化成图片类型，粘到微信 / 邮件里就是图，不是一段路径。

        纯文本导出（`self._plain()`）拿不到它——这是有意的：文字补全和
        片段展开只看字，把图片当成文字会让那些逻辑崩掉。
        """
        if not png or not self._open or self.slip is None:
            return False
        try:
            from Foundation import NSData

            data = NSData.dataWithBytes_length_(png, len(png))
            image = NSImage.alloc().initWithData_(data)
            if image is None:
                return False
            size = image.size()
            if size.width <= 0 or size.height <= 0:
                return False
            # 图片默认收小：整屏截图按原尺寸会把面板撑爆，也不方便和文字
            # 一起扫。上限来自主题（默认 420×320），再被输入框宽度压一道。
            max_w = min(
                float(self._theme["image_max_width"]),
                max(120.0, float(self.slip.bounds().size.width) - 24.0),
            )
            max_h = float(self._theme["image_max_height"])
            scale = min(1.0, max_w / size.width, max_h / size.height)
            if scale < 1.0:
                image.setSize_((size.width * scale, size.height * scale))

            attachment = NSTextAttachment.alloc().init()
            attachment.setImage_(image)
            attr = NSAttributedString.attributedStringWithAttachment_(attachment)
            # 图后面补一个换行，方便接着打字
            newline = NSAttributedString.alloc().initWithString_("\n")
            if newline is not None:
                piece = NSMutableAttributedString.alloc().init()
                piece.appendAttributedString_(attr)
                piece.appendAttributedString_(newline)
            else:
                piece = attr

            storage = self.slip.textStorage()
            end = int(storage.length())
            if not _apply_edit(self, (end, 0), piece):
                return False
            self._images.append(
                {"attachment": attachment, "png": bytes(png), "added": time.monotonic()}
            )
            self._schedule_image_expiry()
            self.slip.setSelectedRange_((int(storage.length()), 0))
            return True
        except Exception:
            logger.exception("palette: 插入图片失败")
            return False

    def attachment_count(self):
        """输入框里有几张图。导出与投递时用来判断要不要走富文本路径。"""
        if self.slip is None:
            return 0
        return len(self._attachment_spans())

    # ── 图片：右键复制 / 删除 / 自动消失 ──────────────────────

    def _image_record(self, tag):
        try:
            index = int(tag)
        except (TypeError, ValueError):
            return None
        if 0 <= index < len(self._images):
            return self._images[index]
        return None

    def _image_index(self, attachment):
        for index, item in enumerate(self._images):
            if item["attachment"] is attachment:
                return index
        return -1

    def _live_span(self, attachment):
        """附件现在在正文里的位置；已经被删掉返回 None。"""
        for att, loc, length in self._attachment_spans():
            if att is attachment:
                return (loc, length)
        return None

    def show_image_menu(self, attachment, event):
        """图片右键菜单：复制到剪贴板 / 删除。"""
        index = self._image_index(attachment)
        if index < 0:
            return
        menu = self._build_image_menu(index)
        if menu is None:
            return
        try:
            from AppKit import NSMenu

            if self.slip is not None:
                NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self.slip)
        except Exception:
            logger.debug("palette: 图片菜单失败", exc_info=True)

    def _build_image_menu(self, index):
        """菜单单独构造，测试不用真的弹出它。"""
        try:
            from AppKit import NSMenu, NSMenuItem

            menu = NSMenu.alloc().init()
            copy = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                self.app._tr("palette_image_copy"), "copyImage:", ""
            )
            copy.setTarget_(self)
            copy.setTag_(index)
            menu.addItem_(copy)
            delete = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                self.app._tr("palette_image_delete"), "deleteImage:", ""
            )
            delete.setTarget_(self)
            delete.setTag_(index)
            menu.addItem_(delete)
            return menu
        except Exception:
            logger.debug("palette: 图片菜单构造失败", exc_info=True)
            return None

    def copyImage_(self, sender):
        """右键「复制图片」：把原始 PNG 放进剪贴板。"""
        item = self._image_record(sender.tag() if sender is not None else None)
        if item is None:
            return
        if _write_image_png(item["png"]):
            self._hint = self.app._tr("palette_image_copied")
        else:
            self._hint = self.app._tr("notify_insert_failed")
        self._refresh_header()

    def deleteImage_(self, sender):
        """右键「删除图片」：可撤销的一次编辑。"""
        item = self._image_record(sender.tag() if sender is not None else None)
        if item is None:
            return
        span = self._live_span(item["attachment"])
        if span is None:
            return
        if self._remove_image_at(span):
            self._hint = self.app._tr("palette_image_deleted")
            self._refresh_rows()

    def _remove_image_at(self, span):
        """删掉一张图，连同插入时补的那个换行。"""
        slip = self.slip
        if slip is None:
            return False
        loc = max(0, int(span[0]))
        length = max(1, int(span[1]))
        try:
            storage = slip.textStorage()
            text = str(storage.string() or "")
            if loc + length < len(text) and text[loc + length] == "\n":
                length += 1
        except Exception:
            logger.debug("palette: measure image span failed", exc_info=True)
        return _apply_edit(self, (loc, length), "")

    def image_ttl_seconds(self) -> float:
        """图片自动消失的秒数；0 表示不自动消失。"""
        try:
            ttl = float(self.app.config_get("palette_image_ttl_s", 60))
        except (TypeError, ValueError):
            ttl = 60.0
        return max(0.0, ttl)

    def expire_images(self, now=None):
        """移除超过 TTL 的图片，返回移除张数。

        为什么走**普通可撤销编辑**：绕过撤销登记直接改正文，看起来更「干净」，
        但 AppKit 的撤销栈是按编辑位置记账的——后面一次 ⌘Z 会按旧位置
        去改已经变短的正文，直接抛 NSRangeException（实测会崩）。所以清理
        必须和别的编辑一样登记。代价是 ⌘Z 能把刚过期的图拿回来；我认为
        那反而是个逃生口：手滑关早了还能救。拿回来的图按「重新计时」处理
        （`added` 归到现在），不会立刻又被删。
        """
        ttl = self.image_ttl_seconds()
        if ttl <= 0:
            return 0
        moment = time.monotonic() if now is None else float(now)
        spans = self._attachment_spans()
        targets = []
        for item in self._images:
            try:
                age = moment - float(item["added"])
            except (TypeError, ValueError):
                continue
            if age < ttl:
                continue
            for attachment, loc, length in spans:
                if attachment is item["attachment"]:
                    targets.append((loc, length, item))
                    break
        if not targets:
            return 0
        self._mute = True
        try:
            for loc, length, item in sorted(targets, key=lambda t: -t[0]):
                if self._remove_image_at((loc, length)):
                    item["added"] = moment
        finally:
            self._mute = False
        self._hint = self.app._tr("palette_image_expired").format(int(ttl))
        self._refresh_rows()
        self._schedule_image_expiry()
        return len(targets)

    def _schedule_image_expiry(self):
        ttl = self.image_ttl_seconds()
        if ttl <= 0:
            return
        self._cancel_image_expiry()
        self.performSelector_withObject_afterDelay_("expireImages", None, ttl + 0.2)

    def _cancel_image_expiry(self):
        try:
            NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(
                self, "expireImages", None
            )
        except Exception:
            logger.debug("palette: cancel image expiry failed", exc_info=True)

    def expireImages(self):
        try:
            self.expire_images()
        except Exception:
            logger.exception("palette: 图片自动消失失败")

    expireImages = objc.selector(expireImages, signature=b"v@:")

    def _pulse_amp(self, amplitude, elapsed):
        waveform.drive(self.thorn, amplitude, elapsed or "")

    def rest(self):
        view = self.thorn
        if view is None:
            return
        view.amplitudes = [0.0] * waveform.THORN_COUNT
        view._smoothed = 0.0
        view.elapsed_text = ""
        view.setNeedsDisplay_(True)

    def handleKey_(self, event):
        """键位分发。

        改成「构造快照 → 交给能力 → 执行动作」，不再用 if/elif 按模式排除。

        以前的分发是一百六十行 if/elif，每段开头先判断「现在是不是某个
        模式，不是才继续」。加一个能力要在多处加判断，漏一处就静默失效；
        「模板里不能用片段」就是这么来的。

        现在只问三件事：这个键归谁（能力自己认领）、那个能力现在可用吗
        （能力自己声明）、认领之后要做什么（返回动作名，这里执行）。
        """
        flags = int(event.modifierFlags())
        if flags & FLAG_CMD and not flags & FLAG_SHIFT and int(event.keyCode()) == 14:
            self.toggle_editor()
            return True
        if (
            self._form
            and int(event.keyCode()) in (36, 76)
            and flags & FLAG_ALT
            and not flags & FLAG_CMD
        ):
            # ⌥↩：重设这张表单的密码。没有这个入口，密码一旦存下就只能删表重建。
            self.app.reset_form_secret(self._form)
            return True
        if self._form and not flags & FLAG_CMD and self.slip is not None:
            from . import form_render

            plain = self._plain()
            selection = self.slip.selectedRange()
            cursor = int(selection[0])
            has_selection = bool(int(selection[1]))
            keycode = int(event.keyCode())
            new_text = None
            if not has_selection:
                index = form_render.line_index(plain, cursor)
                if keycode in (123, 124) and flags & FLAG_ALT:
                    new_text = form_render.cycle_select(
                        self._form, plain, index, -1 if keycode == 123 else 1
                    )
                elif keycode == 49 and not flags & (FLAG_ALT | FLAG_CTRL | FLAG_SHIFT):
                    new_text = form_render.toggle_checkbox(self._form, plain, index)
            if new_text is not None:
                if _apply_edit(self, (0, len(plain)), new_text):
                    self.slip.setSelectedRange_((min(cursor, len(new_text)), 0))
                return True
        key = self._snapshot_key(event)
        when = self._snapshot_when(key)
        name, result = self._capabilities.dispatch(key, when)
        if name is None:
            return False
        return self._run_capability_action(name, result)

    def _snapshot_key(self, event):
        from . import capabilities as cap

        flags = int(event.modifierFlags())
        return cap.Key(
            code=int(event.keyCode()),
            shift=bool(flags & FLAG_SHIFT),
            ctrl=bool(flags & FLAG_CTRL),
            alt=bool(flags & FLAG_ALT),
            cmd=bool(flags & FLAG_CMD),
            repeat=bool(event.isARepeat()),
            marked=bool(self.slip is not None and self.slip.hasMarkedText()),
        )

    def _snapshot_when(self, key=None):
        """把面板当前状态收成一个只读快照交给能力。

        能力不直接改面板状态，只描述「该做什么」。这样组合规则
        能用纯逻辑测试钉死，也不会有能力之间偷改状态。
        """
        from . import capabilities as cap

        plain = self._plain()
        selection = self.slip.selectedRange() if self.slip is not None else None
        cursor = int(selection[0]) if selection is not None else len(plain)
        has_selection = bool(int(selection[1])) if selection is not None else False
        return cap.When(
            plain=plain,
            cursor=cursor,
            has_selection=has_selection,
            has_marked=bool(getattr(key, "marked", False)),
            rows=tuple(self._rows),
            pick=self._pick,
            in_template=self._template is not None,
            slot_index=self._slot_index,
            slot_count=len(self._slots),
            snippet_edit=self._snippet_edit,
            template_names=tuple(self._template_names),
            template_pick=self._template_pick,
            suffix=self._suffix,
        )

    def _run_capability_action(self, name, result):
        """执行能力返回的动作。副作用全在这里。"""
        from . import editor_capabilities as ec

        if result is None or result is True:
            return True
        if result == ec.HANDLED:
            return True
        if result == ec.PASS:
            return False

        # 带参数的动作
        if isinstance(result, tuple):
            action, value = result
            if action == "cycle_template":
                self._cycle_template(value)
                return True
            if action == ec.ACT_NAV:
                self._nav_pick(value)
                return True
            return False

        action = result
        # 下面三个是**字符串**动作，不是 (动作, 参数) 元组。
        # 早先把它们写在 isinstance(result, tuple) 分支里，
        # 于是永远进不去——上下键整个失效。
        if action == ec.ACT_NAV_ENTER:
            self._nav_enter()
            return True
        if action == ec.ACT_NAV_EXIT:
            self._nav_exit()
            return True
        if action == ec.ACT_NAV_STAY:
            return True
        if action == ec.ACT_CLOSE:
            self.close()
            return True
        if action == ec.ACT_CLOSE_PREVIEW:
            self.close_tag_preview()
            return True
        if action == ec.ACT_ENTER_TEMPLATE:
            # 进入当前高亮的模板。索引越界就当没这回事，
            # 交回给调用方（回车继续走送出）。
            pick = self._template_pick
            if pick is not None and 0 <= pick < len(self._template_names):
                return self.enter_template(self._template_names[pick])
            return False
        if action == ec.ACT_EXIT_TEMPLATE:
            self.exit_template()
            return True
        if action == ec.ACT_NEXT_SLOT:
            return self.next_slot(backward=False)
        if action == ec.ACT_PREV_SLOT:
            return self.next_slot(backward=True)
        if action == ec.ACT_TAKE_PICK:
            self._take_pick()
            return True
        if action == ec.ACT_SEND:
            self._send_with_hold()
            return True
        if action == ec.ACT_NEWLINE:
            return False          # 交给 NSTextView 换行
        if action == ec.ACT_ACCEPT_SUFFIX:
            self._set_text(self._plain() + self._suffix)
            return True
        if action == ec.ACT_ACCEPT_NEXT_UNIT:
            return self._accept_next_unit()
        if action == ec.ACT_DELETE_SPAN:
            return self._delete_span()
        if action == ec.ACT_SAVE_SNIPPET:
            return self._save_snippet_request()
        logger.debug("palette: 未知能力动作 %r", action)
        return False

    def _nav_pick(self, delta):
        """在候选行间移动高亮。"""
        if not self._rows:
            return
        if self._pick is None:
            self._pick = 0 if delta > 0 else len(self._rows) - 1
        else:
            self._pick = max(0, min(len(self._rows) - 1, self._pick + delta))
        self._refresh_rows()

    def _delete_span(self):
        """⌥⌫：在光标处按「词或字」删一段。

        早先这里只算文末：`tok.delete_span(全文)` 然后整段重写。
        光标在中间时，删掉的是**全文最后那一截**，光标位置的字原地不动——
        看着像「按了没反应」，接着再打字才发现别处少了一段。
        现在按光标切分：`tok.delete_span(光标前的正文)` 给出该删几个字。
        """
        slip = self.slip
        if slip is None:
            return False
        span = slip.selectedRange()
        cursor = int(span[0])
        selected = int(span[1])
        plain = self._plain()
        if selected > 0:
            # 有选区就删选区，和系统行为一致
            return _apply_edit(self, (cursor, selected), "")
        span = tok.delete_span(plain, cursor)
        if not span or cursor <= 0:
            return False
        return _apply_edit(self, (max(0, cursor - span), min(span, cursor)), "")

    def _nav_enter(self):
        """↓ 进入候选选择：高亮落到第一条。"""
        if not self._rows:
            return
        self._pick = 0
        self._refresh_rows()

    def _nav_exit(self):
        """↑ 从第一条退出选择，回到输入框。"""
        self._pick = None
        self._refresh_rows()

    def _accept_next_unit(self):
        """Tab 接一个词/字（连按逐个接，像逐字敲出来）。"""
        if not self._suffix:
            return False
        plain = self._plain()
        full_text = plain + self._suffix
        cut = tok.next_unit(full_text, len(plain))
        if cut <= len(plain):
            self._set_text(full_text)
        else:
            self._set_text(full_text[:cut])
        return True

    def _send_with_hold(self):
        """回车送出。按住连发不重复送，短按留出输入法确认的余地。

        「长按才送」是早期为中文输入法做的保护；现在输入法未上屏时
        能力层已经拦下（has_marked 时 PASS），这里只处理按住连发。
        """
        if self._return_held:
            return
        logger.info("palette: send hold scheduled (form=%s)", bool(self._form))
        self._return_held = True
        self.performSelector_withObject_afterDelay_(
            "returnHeld", None, _RETURN_HOLD
        )

    # ── 模板模式 ──────────────────────────────────────────────

    def enter_template(self, name):
        """进入模板：渲染骨架，光标落在第一个插值位。

        骨架字符带 TTSkeleton 属性，SlipText.shouldChangeTextInRange 会拦住
        对它们的删除。插值位是骨架之间的空位，可以自由输入。
        """
        from . import templates as tpl

        data = tpl.get_template(name)
        if data is None:
            return False
        from . import form_render

        is_form = bool(data.get("fields"))
        if is_form:
            rendered = form_render.render(data["fields"])
        else:
            rendered = tpl.render_body(data["body"])
        segments = tpl.parse(rendered)
        body = "".join(s.value if s.kind == "text" else "" for s in segments)
        # 表单的值是自由文本，不能整段标成骨架；先不加骨架标记，
        # 光标落到第一个字段的值后面（标签仍可被误删，v1 接受）。
        spans = [] if is_form else tpl.skeleton_spans(segments)
        slots = [] if is_form else tpl.slot_positions(segments)
        cursor = 0
        if is_form and data.get("fields"):
            first = data["fields"][0].get("label") or ""
            cursor = len(first) + 1  # 标签 + 冒号

        slip = self.slip
        if slip is None:
            return False
        storage = slip.textStorage()
        if storage is None:
            return False

        self._mute = True
        try:
            self._strip_skeleton()
            if not _apply_edit(self, (0, int(storage.length())), body):
                return False
            if int(storage.length()) > 0:
                storage.setAttributes_range_(self._typing, (0, int(storage.length())))
                for start, end in spans:
                    storage.addAttribute_value_range_(
                        SlipText.TT_SKELETON, True, (start, max(0, end - start))
                    )
            slip.setTypingAttributes_(self._typing)
        finally:
            self._mute = False

        self._template = data
        self._form = data.get("fields")
        self._slots = slots
        self._slot_index = 0
        self._pick = None
        self._slot_values = {}
        self._restyle()
        if slots:
            self._goto_slot(0)
        elif slip is not None:
            slip.setSelectedRange_((cursor, 0))
        self._refresh_rows()
        self._focus_slip()
        return True

    def exit_template(self):
        """退出模板，**回到刚呼出面板时的空白草稿**。

        为什么清空而不是保留：模板是「填一份东西」的容器，Esc 的语义是
        「这份我不填了」。留下半截骨架残渣（时间：、参会：）再当普通文字
        送出去，几乎不会是想要的。

        要保留内容改成普通文字的场合：先按 Esc 后又想留，可以撤销（⌘Z），
        或者整段重打。取舍是「干净的退出」优先——这是主人选的。

        清空要连骨架标记一起去掉，否则残留属性会让新输入的字也删不掉。
        """
        self._template = None
        self._form = None
        self._slots = []
        self._slot_index = 0
        self._slot_values = {}
        slip = self.slip
        if slip is not None:
            storage = slip.textStorage()
            if storage is not None:
                self._mute = True
                try:
                    self._strip_skeleton()
                    _apply_edit(self, (0, int(storage.length())), "")
                    slip.setTypingAttributes_(self._typing)
                finally:
                    self._mute = False
            slip.setSelectedRange_((0, 0))
        self._restyle()
        self._refresh_rows()
        self._refresh_header()

    def _goto_slot(self, index):
        """把光标移到第 index 个插值位，并选中同名的所有位置。"""
        slip = self.slip
        if slip is None or not self._slots:
            return
        if index < 0:
            index = 0
        if index >= len(self._slots):
            # 超过最后一个就停在末尾
            n = int(slip.textStorage().length()) if slip.textStorage() else 0
            slip.setSelectedRange_((n, 0))
            self._slot_index = index
            return
        offset, name = self._slots[index]
        self._slot_index = index
        # 插值位里可能已经填过字（同名联动写进来的）。跳到它**末尾**，
        # 而不是起点——停在起点的话继续打字会插到已有内容前面，
        # 手感是错的。没有内容时 offset 与末尾是同一个位置。
        end = offset + self._slot_content_length(index)
        slip.setSelectedRange_((end, 0))
        slip.scrollRangeToVisible_((end, 0))

    # ── 同名插值位联动 ────────────────────────────────────────
    #
    # 模板里写两次 {who}，改一处另一处跟着变（VS Code 的 $1 语义）。
    #
    # 关键事实：**插值位是位置，不是区间**。骨架文字是连续排布的
    # （"开始：" 紧接 "\n中间："），插值位是它们之间的零宽点。
    # 所以不能靠「骨架之间有没有空隙」去反推——永远测不出来。
    #
    # 可靠做法是精确跟踪偏移：NSTextStorage 的编辑回调会给出
    # editedRange 与 changeInLength，据此可以把每个插值位平移到位。
    # 自己算位置而不是反复搜索，才不会在多次编辑后漂。

    def slot_offsets(self) -> list[int]:
        """当前各插值位的字符偏移，与 self._slots 顺序一致。"""
        if self._template is None or not self._slots:
            return []
        return [int(off) for off, _name in self._slots]

    def track_edit(self, location: int, removed: int, inserted: int, delta=None):
        """按一次编辑平移所有插值位。由 NSTextStorage 回调驱动。

        逐个比较，三种情况必须分开（混在一起一定算错）：

        - 编辑**严格在插值位之前**：平移 inserted - removed
        - 编辑**恰好发生在插值位上**（location == offset）：
          插值位不动。这时输入的字就是**填进**这个插值位的，
          起点当然还是原处。这一条最容易写错——把「编辑点等于插值位」
          当成「编辑在它之前」，每敲一个字插值位就往后跑一个字，
          于是后面的同名联动永远找不到正确位置。
        - 编辑**跨越**插值位：它被抹掉，落到编辑起点

        `delta` 可以直接给（`changeInLength`）。为什么需要：NSTextStorage
        的 editedRange 会被属性修正撑大（排版每键都改属性，就会这样），
        由范围反推的 removed/inserted 会把位移算少一个。真实位移只有
        changeInLength 说得准。

        返回被编辑的那个插值位的序号（没命中返回 None）。用**旧位置**判定，
        因为调用方要靠它定位「改的是哪一处」。
        """
        if self._template is None or not self._slots:
            return None
        location = int(location)
        if delta is None:
            delta = int(inserted) - int(removed)
        delta = int(delta)
        end_of_removal = location + int(removed)
        old = self._slots

        # 用旧位置定位：取起点不大于 location 的最后一处。
        #
        # 找不到（编辑在第一处之前）时**不能提前返回**——位置照样要平移，
        # 只是没有「被编辑的插值位」可回报。早先在这里 return None，
        # 结果在正文开头插入内容时插值位全部不后移，后续编辑全错位。
        hit = None
        for index, (offset, _name) in enumerate(old):
            if int(offset) <= location:
                hit = index
            else:
                break

        out = []
        for offset, name in old:
            offset = int(offset)
            if location < offset <= end_of_removal:
                # 被这次删除吞掉了一半以上：落到编辑起点
                offset = location
            elif location < offset:
                # 编辑完全在它之前
                offset += delta
            # 其余（含 location == offset）：不动
            out.append((max(0, offset), name))
        self._slots = out
        return hit

    def skeleton_spans_now(self) -> list[tuple[int, int]]:
        """当前带 TTSkeleton 的区间，按位置排序。

        只用来求「插值位到哪结束」——插值位的正文到下一个骨架字符为止，
        而不是到下一个插值位。这两个不同：中间隔着骨架文字。
        """
        slip = self.slip
        if slip is None:
            return []
        storage = slip.textStorage()
        if storage is None:
            return []
        n = int(storage.length())
        spans: list[tuple[int, int]] = []
        i = 0
        while i < n:
            try:
                value, effective = storage.attribute_atIndex_effectiveRange_(
                    SlipText.TT_SKELETON, i, None
                )
            except Exception:
                break
            if value:
                length = int(effective[1]) if effective else 1
                spans.append((i, i + max(1, length)))
                i += max(1, length)
            else:
                i += 1
        return spans

    def _slot_content_length(self, index: int) -> int:
        """第 index 个插值位当前填了多少字。"""
        slip = self.slip
        if slip is None or slip.textStorage() is None:
            return 0
        total = int(slip.textStorage().length())
        if not (0 <= index < len(self._slots)):
            return 0
        start = self._slots[index][0]
        limit = self._slot_content_limit(index, total)
        return max(0, limit - start)

    def _slot_content_limit(self, index: int, total: int) -> int:
        """第 index 个插值位的内容到哪结束：下一个骨架起点，或正文末尾。"""
        if index + 1 < len(self._slots):
            nxt = self._slots[index + 1][0]
        else:
            nxt = total
        for start, _end in self.skeleton_spans_now():
            if start >= self._slots[index][0] and start < nxt:
                return start
        return nxt

    def _range_has_skeleton(self, storage, start: int, length: int) -> bool:
        if length <= 0:
            return False
        try:
            value, _ = storage.attribute_atIndex_effectiveRange_(
                SlipText.TT_SKELETON, start + length - 1, None
            )
            return bool(value)
        except Exception:
            return False

    def _first_skeleton_at_or_after(self, storage, start: int, limit: int) -> int:
        """从 start 往后找第一个骨架字符，作为可替换范围的终点。"""
        for pos in range(start, limit):
            try:
                value, _ = storage.attribute_atIndex_effectiveRange_(
                    SlipText.TT_SKELETON, pos, None
                )
            except Exception:
                return pos
            if value:
                return pos
        return limit

    def _sync_named_slots(self, source_index: int):
        """把第 source_index 个插值位的内容同步到所有同名位置。

        只在名字重复时才有事可做；无名位（`|`）各管各的。

        实现上有两条硬纪律，都是踩出来的：

        1. **先算完再写**。一边算限位一边写，前面的写入会让后面的位置
           全部失效，限位算错就会吃到骨架文字。
        2. **写完按骨架重排位置**。插值位是零宽点，没有属性可以标记，
           但骨架段有；所以定位规则是「第 i 个插值位在第 i 段骨架之前」
           ——与渲染方式一致，重排比累加增量稳。
        """
        if self._template is None or self._syncing:
            return
        slip = self.slip
        if slip is None:
            return
        storage = slip.textStorage()
        if storage is None:
            return

        slots = self._slots
        if not (0 <= source_index < len(slots)):
            return
        name = slots[source_index][1]
        if not name:
            return
        spots = [i for i, (_off, n) in enumerate(slots) if n == name]
        if len(spots) < 2:
            return

        total = int(storage.length())

        def content(index):
            offset = slots[index][0]
            limit = self._slot_content_limit(index, total)
            length = max(0, limit - offset)
            if length == 0:
                return ""
            try:
                return str(
                    storage.attributedSubstringFromRange_((offset, length)).string()
                )
            except Exception:
                return ""

        value = content(source_index)

        # 阶段一：只读，把所有要改的地方算清楚（不改任何东西）
        plan = []
        for index in spots:
            if index == source_index:
                continue
            if content(index) == value:
                continue
            limit = self._slot_content_limit(index, total)
            start = slots[index][0]
            # 护栏：要替换的范围绝不能碰到骨架字符。
            # 这个 bug 出现过一次——限位算多一个字，同步删除时
            # 把 "中间：" 的冒号一起删掉了，正文少一个字符。
            if self._range_has_skeleton(storage, start, max(0, limit - start)):
                limit = self._first_skeleton_at_or_after(storage, start, limit)
            plan.append((start, max(0, limit - start), value))
        if not plan:
            return

        # 阶段二：从后往前写，前面的位置就不会被影响
        self._syncing = True
        written = []
        try:
            for offset, length, val in sorted(plan, key=lambda x: -x[0]):
                storage.replaceCharactersInRange_withString_((offset, length), val)
                if val:
                    storage.setAttributes_range_(self._typing, (offset, len(val)))
                written.append((offset, length, len(val)))
            slip.setTypingAttributes_(self._typing)
        finally:
            self._syncing = False

        # 阶段三：手动平移。写入时 _syncing 为真，存储回调整段被跳过，
        # 所以位置没被更新过。这里按写入顺序（已是后→前）逐笔补上。
        for offset, length, inserted_len in written:
            self.track_edit(offset, length, inserted_len)

    def next_slot(self, backward=False):
        if self._template is None or not self._slots:
            return False
        step = -1 if backward else 1
        nxt = self._slot_index + step
        if nxt < 0:
            return True  # 已经在第一个，吃掉这个键
        self._goto_slot(nxt)
        return True

    def _load_template_names(self):
        from . import templates as tpl

        # 首次运行时写入内置模板。放在这里而不是启动时，
        # 是因为只有真的要用模板才需要它——启动路径不加活儿。
        tpl.seed_builtin()
        rows = tpl.all_templates()
        self._template_names = [t["name"] for t in rows]
        self._template_forms = {t["name"]: t.get("fields") for t in rows}

    def _board_is_blank(self) -> bool:
        """面板是空的——只有「空」的时候左右键才有资格切模板。

        三条都要满足：
        - 正文没有非空白字符（不然左右键是在正文里挪光标）
        - 没有挂着的片段编辑会话
        - 没有正在被选中的候选行

        为什么不用「候选列表为空」当判据：补全会基于历史给出建议，
        空面板时也可能有好几行。列表有没有内容是渲染层的事，
        跟「用户现在想干什么」无关，拿它当开关一定会错。
        """
        if self._snippet_edit:
            return False
        if self._pick is not None:
            return False
        return not self._plain().strip()

    def _cycle_template(self, step):
        """左右键在模板菜单里切换高亮。"""
        if not self._template_names:
            return
        count = len(self._template_names)
        if self._template_pick is None:
            # 从「草稿」进入时，第一次按方向键落到第一个模板
            self._template_pick = 0 if step > 0 else count - 1
        else:
            self._template_pick = (self._template_pick + step) % count
        self._refresh_header()

    def show_tag_preview(self, token: str):
        """弹出片段原文的只读预览。

        为什么需要它：tag 在编辑器里只显示**展开后的文字**，不显示记号。
        人看到一个紫色块，想知道「这原本是哪条片段」就得能点开看。
        浮层只读，Esc 或点别处关掉，不参与编辑。
        """
        from . import snippets

        body = snippets.load_snippets().get(token)
        if body is None:
            return
        self.close_tag_preview()
        if self.window is None:
            return
        try:
            from AppKit import (
                NSBackingStoreBuffered,
                NSBox,
                NSScreen,
                NSTextField,
                NSWindowStyleMaskBorderless,
                NSTextAlignmentLeft,
            )

            frame = self.window.frame()
            w, h = 420.0, 180.0
            x = frame.origin.x + (frame.size.width - w) / 2
            y = frame.origin.y + frame.size.height * 0.5
            win = KeyPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                ((x, y), (w, h)), NSWindowStyleMaskBorderless,
                NSBackingStoreBuffered, False,
            )
            win.setOpaque_(False)
            win.setHasShadow_(True)
            win.setLevel_(NSFloatingWindowLevel)
            win.setReleasedWhenClosed_(False)
            win.setHidesOnDeactivate_(False)
            content = NSView.alloc().initWithFrame_(((0, 0), (w, h)))
            win.setContentView_(content)
            content.setWantsLayer_(True)
            layer = content.layer()
            if layer is not None:
                layer.setCornerRadius_(12)
                layer.setBackgroundColor_(_cg(0x11, 0x12, 0x14, 0.98))
                layer.setBorderWidth_(1)
                layer.setBorderColor_(_cg(157, 143, 240, 0.45))

            title = NSTextField.labelWithString_(
                self.app._tr("palette_tag_preview") + "  " + token
            )
            title.setFrame_(((16, h - 34), (w - 32, 20)))
            title.setFont_(NSFont.systemFontOfSize_(12))
            title.setTextColor_(self._accent)
            content.addSubview_(title)

            view = SlipText.alloc().initWithFrame_(((16, 16), (w - 32, h - 56)))
            view.palette = None
            view.setEditable_(False)
            view.setSelectable_(True)
            view.setDrawsBackground_(False)
            view.setTextColor_(self._ink)
            view.setFont_(self._typing["NSFont"])
            view.setString_(body)
            content.addSubview_(view)

            win.makeKeyAndOrderFront_(None)
            self._tag_preview = win
        except Exception:
            logger.debug("palette: tag preview failed", exc_info=True)

    def close_tag_preview(self):
        win = getattr(self, "_tag_preview", None)
        self._tag_preview = None
        if win is not None:
            try:
                win.orderOut_(None)
                win.close()
            except Exception:
                pass

    def flash_skeleton_guard(self):
        """删到骨架时给一句提示，而不是静默无反应。"""
        self._hint = self.app._tr("palette_template_locked")
        self._refresh_header()

    def _strip_skeleton(self):
        """去掉全部骨架标记。

        模板的「整段换掉」（进入/退出模板）要绕开骨架守卫，否则
        `shouldChangeTextInRange` 会把这次替换当成「人在删固定文字」拦下，
        退出模板时正文清不掉。守卫防的是用户误删，不是我们自己的整段替换。
        """
        slip = self.slip
        if slip is None:
            return
        storage = slip.textStorage()
        if storage is None:
            return
        n = int(storage.length())
        if n <= 0:
            return
        try:
            storage.removeAttribute_range_(SlipText.TT_SKELETON, (0, n))
        except Exception:
            logger.debug("palette: strip skeleton failed", exc_info=True)

    def returnReleased(self):
        """回车抬起：撤掉计时，不补送。"""
        self._cancel_return_hold()

    def returnHeld(self):
        """按下够久：仍然按着、面板还开着才送。"""
        if not self._return_held:
            return
        if not self._open:
            return
        self._return_held = False
        self.send()

    def _cancel_return_hold(self):
        self._return_held = False
        try:
            NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(
                self, "returnHeld", None
            )
        except Exception:
            logger.debug("palette: cancel return hold failed", exc_info=True)

    returnHeld = objc.selector(returnHeld, signature=b"v@:")

    def textDidChange_(self, _notification):
        if self._mute or self._locking:
            return
        # 拼音上屏前先别刷新。中途改列表会让正文跟着跳。
        if self.slip is not None and self.slip.hasMarkedText():
            return
        self._break_undo_at_word()
        self._restyle()
        self._pick = None
        self._hint = ""
        self._refresh_rows()

    def _break_undo_at_word(self):
        """在词与词之间断开撤销合并。

        NSTextView 自带的合并会把一整段连续输入并成一步——写十句，
        ⌘Z 一次退回刚呼出面板时。在空格、换行之后断开，一步只退一个词，
        这是 VS Code 的手感。断开动作放在「已经落下一个空白」之后，
        所以那一步撤回的是整个上一个词（含它后面的空格）。
        """
        slip = self.slip
        if slip is None:
            return
        try:
            span = slip.selectedRange()
            if int(span[1]) != 0:
                return
            pos = int(span[0])
            text = str(slip.string() or "")
            if 0 < pos <= len(text) and text[pos - 1].isspace():
                slip.breakUndoCoalescing()
        except Exception:
            logger.debug("palette: undo break failed", exc_info=True)

    def textStorage_didProcessEditing_range_changeInLength_(
        self, storage, edit_type, edited_range, change_in_length
    ):
        """NSTextStorage 编辑完成回调。

        只关心「字符真的变了」那种编辑。属性编辑也会进来（我们自己在设
        TTSkeleton），那些不动长度，跟着算会重复平移。

        NSLayoutManager 传进来的 edited_range 是本次编辑后的范围，
        所以「被删掉的长度」= 本范围长度 - changeInLength。
        """
        # 注意：这个常量是 2，不是 1（1 是「只改了属性」）。
        # 早先写死成 1，结果字符编辑全被当作属性编辑跳过，联动根本不触发。
        # 所以必须导入，不能自己编。
        if not (int(edit_type) & NSTextStorageEditedCharacters):
            return
        if self._syncing or self._mute:
            return
        if self._template is None:
            return
        try:
            loc = int(edited_range[0])
            new_len = int(edited_range[1])
            delta = int(change_in_length)
            removed = max(0, new_len - delta)
            inserted = max(0, new_len - removed)
            # 位移必须用 changeInLength：editedRange 会被属性修正撑大，
            # 由它反推的 inserted - removed 会少算（排版每键都在改属性）。
            index = self.track_edit(loc, removed, inserted, delta=delta)
            if index is not None and not self._syncing:
                self._sync_named_slots(index)
        except Exception:
            logger.exception("palette: slot track failed")

    # ── 排版：Markdown + 主题 ─────────────────────────────────

    # 我们管理的属性：每次重排先摘掉再按扫描结果加回去。
    # **不能碰** TTSkeleton / TTTag / TTTagName / TTSkill / NSAttachment
    # 那几样——它们是语义标记和附件本身，摘掉会把模板守卫或图片弄丢。
    _MANAGED_ATTRS = (
        "NSFont",
        "NSColor",
        "NSParagraphStyle",
        "NSBackgroundColor",
        "NSUnderlineStyle",
        "NSObliqueness",
    )

    def _restyle(self):
        """按 Markdown 与主题重排整段正文。

        只改字体/颜色/段落/底色这些**装饰属性**，不动文字与附件。
        每次编辑后整段重排：文档只有几百字，比维护「哪一段变了」可靠，
        也不会出现光标走到旧样式里接着打的情况。
        """
        slip = self.slip
        if slip is None:
            return
        storage = slip.textStorage()
        if storage is None:
            return
        text = str(storage.string() or "")
        n = int(storage.length())
        self._locking = True
        try:
            storage.beginEditing()
            try:
                if n > 0:
                    for attr in self._MANAGED_ATTRS:
                        storage.removeAttribute_range_(attr, (0, n))
                    storage.addAttributes_range_(self._typing, (0, n))
                    blocks, spans = style_mod.scan(text)
                    for block in blocks:
                        self._style_block(storage, block)
                    for span in spans:
                        self._style_span(storage, span)
                    self._style_marks(storage, n)
            finally:
                storage.endEditing()
        except Exception:
            logger.exception("palette: 排版失败")
        finally:
            self._locking = False
        slip.setTypingAttributes_(self._typing)
        slip.setNeedsDisplay_(True)

    def _style_block(self, storage, block):
        theme = self._theme
        size = float(theme["font_size"])
        gap = float(theme["paragraph_gap"])
        length = int(block.end) - int(block.start)
        if length <= 0:
            return
        if block.kind == style_mod.CODE_BLOCK:
            if int(block.level) == 1:
                # 围栏行（```）：只做分隔提示，不铺底色。
                attrs = {
                    "NSFont": self._mono_font,
                    "NSColor": self._dim,
                    "NSParagraphStyle": self._make_para(
                        self._mono_font, before=2, after=2, head=10, first=10
                    ),
                }
            else:
                attrs = {
                    "NSFont": self._mono_font,
                    "NSColor": self._code_color,
                    "NSBackgroundColor": self._code_fill,
                    "NSParagraphStyle": self._make_para(
                        self._mono_font, before=2, after=2, head=10, first=10
                    ),
                }
        elif block.kind == style_mod.HEADING:
            scale = {1: 1.55, 2: 1.4, 3: 1.25, 4: 1.15, 5: 1.08, 6: 1.0}.get(
                int(block.level), 1.0
            )
            font = NSFontManager.sharedFontManager().convertFont_toHaveTrait_(
                NSFont.systemFontOfSize_(size * scale), NSBoldFontMask
            )
            attrs = {
                "NSFont": font,
                "NSColor": self._heading_color,
                "NSParagraphStyle": self._make_para(
                    font, before=gap, after=gap * 0.35
                ),
            }
        elif block.kind == style_mod.QUOTE:
            attrs = {
                "NSColor": self._quote_color,
                "NSParagraphStyle": self._make_para(
                    self._base_font, after=gap * 0.5, head=16, first=16
                ),
            }
        elif block.kind == style_mod.LIST:
            attrs = {
                "NSParagraphStyle": self._make_para(
                    self._base_font, head=18, first=0
                )
            }
        else:
            return
        storage.addAttributes_range_(attrs, (int(block.start), length))

    def _font_at(self, storage, index):
        try:
            attrs, _ = storage.attributesAtIndex_effectiveRange_(int(index), None)
            font = attrs.get("NSFont") if attrs else None
        except Exception:
            font = None
        return font or self._base_font

    def _style_span(self, storage, span):
        length = int(span.end) - int(span.start)
        if length <= 0:
            return
        rng = (int(span.start), length)
        font = self._font_at(storage, span.start)
        manager = NSFontManager.sharedFontManager()
        if span.kind == style_mod.BOLD:
            storage.addAttribute_value_range_(
                "NSFont", manager.convertFont_toHaveTrait_(font, NSBoldFontMask), rng
            )
        elif span.kind == style_mod.ITALIC:
            # 中文没有真正的斜体字形，把 PingFang 换成 italic 也还是正体。
            # 用 NSObliqueness 合成倾斜：中英文都有同一个视觉信号。
            storage.addAttribute_value_range_("NSObliqueness", 0.22, rng)
        elif span.kind == style_mod.INLINE_CODE:
            mono = NSFont.userFixedPitchFontOfSize_(font.pointSize()) or self._mono_font
            storage.addAttributes_range_(
                {
                    "NSFont": mono,
                    "NSColor": self._code_color,
                    "NSBackgroundColor": self._code_fill,
                },
                rng,
            )
        elif span.kind == style_mod.LINK:
            storage.addAttributes_range_(
                {
                    "NSColor": self._accent,
                    "NSUnderlineStyle": NSUnderlineStyleSingle,
                },
                rng,
            )
        elif span.kind == style_mod.LINK_URL:
            storage.addAttribute_value_range_("NSColor", self._dim, rng)

    def _style_marks(self, storage, n):
        """给语义标记上色：片段 tag、模板骨架、技能路径。

        这三样和普通正文必须一眼分得开：
        - 模板骨架：灰的，表示「这是固定内容」
        - 片段 tag：浅紫字 + 圆角底（底色由 drawRect 单独画）
        - 技能路径：冷色等宽，表示「这是给 agent 的指令，不是给人读的散文」
        """
        marks = (
            (SlipText.TT_TAG, {"NSColor": self._tag_text_color}),
            (SlipText.TT_SKELETON, {"NSColor": self._skeleton_color}),
            (
                SlipText.TT_SKILL,
                {"NSColor": self._skill_color, "NSFont": self._mono_font},
            ),
        )
        for attribute, attrs in marks:
            index = 0
            while index < n:
                try:
                    value, effective = storage.attribute_atIndex_effectiveRange_(
                        attribute, index, None
                    )
                except Exception:
                    break
                if value:
                    length = int(effective[1]) if effective else 1
                    storage.addAttributes_range_(attrs, (index, max(1, length)))
                    index += max(1, length)
                else:
                    index += 1

    def rowPressed_(self, sender):
        idx = int(sender.tag())
        if not (0 <= idx < len(self._rows)):
            return
        self._pick = idx
        self._take_pick()
        self._focus_slip()

    def ripenPressed_(self, sender):
        idx = int(sender.tag())
        if not (0 <= idx < len(self._rows)):
            return
        text = self._rows[idx]["text"]
        name = self._target[1] if self._target else ""
        if pipe.ripen(text, name):
            try:
                self.app.note_ripened(text)
            except Exception:
                logger.exception("palette: ripen notify failed")
        self._refresh_rows()
        self._focus_slip()

    def focusSlip(self):
        if not self._open or self.window is None or self.slip is None:
            return
        try:
            if self.window.isKeyWindow() and self.window.firstResponder() == self.slip:
                return
        except Exception:
            pass
        self._activate_self()
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(self.slip)

    focusSlip = objc.selector(focusSlip, signature=b"v@:")

    def appDidActive_(self, _notification):
        self.focusSlip()

    def _watch_active(self):
        if self._watching:
            return
        self._watching = True
        NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self,
            "appDidActive:",
            NSApplicationDidBecomeActiveNotification,
            None,
        )

    def windowDidBecomeKey_(self, _notification):
        self._focus_slip()

    def _focus_slip(self):
        if self._open and self.window is not None and self.slip is not None:
            self.window.makeFirstResponder_(self.slip)

    def _build(self):
        w, h = WIN_W, WIN_H
        pad = _PAD
        origin = self._origin()

        win = KeyPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((origin[0], origin[1]), (w, h)),
            0,
            NSBackingStoreBuffered,
            False,
        )
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setMovableByWindowBackground_(True)
        win.setReleasedWhenClosed_(False)
        win.setLevel_(NSFloatingWindowLevel)
        win.setHidesOnDeactivate_(False)
        win.setTitle_("Thistelles")
        win.setDelegate_(self)
        try:
            from AppKit import (
                NSWindowCollectionBehaviorFullScreenAuxiliary,
                NSWindowCollectionBehaviorMoveToActiveSpace,
            )

            win.setCollectionBehavior_(
                NSWindowCollectionBehaviorFullScreenAuxiliary
                | NSWindowCollectionBehaviorMoveToActiveSpace
            )
        except Exception:
            logger.debug("palette: collection behavior unavailable", exc_info=True)

        content = NSView.alloc().initWithFrame_(((0, 0), (w, h)))
        win.setContentView_(content)
        content.setWantsLayer_(True)
        layer = content.layer()
        bg = _rgba(0x08, 0x09, 0x0A, 0.96)
        if layer is not None:
            layer.setCornerRadius_(14)
            layer.setMasksToBounds_(True)
            layer.setBackgroundColor_(_cg(0x08, 0x09, 0x0A, 0.96))
            layer.setBorderWidth_(1)
            layer.setBorderColor_(_cg(237, 237, 239, 0.08))
            win.setBackgroundColor_(NSColor.clearColor())
        else:
            win.setBackgroundColor_(bg)

        self.modeLabel = _label("", pad, h - 40, w / 2 - pad, self._dim, 12, NSTextAlignmentLeft)
        self.hintLabel = _label("", w / 2, h - 40, w / 2 - pad, self._dim, 12, NSTextAlignmentRight)
        content.addSubview_(self.modeLabel)
        content.addSubview_(self.hintLabel)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(pad, 80, w - pad * 2, 200))
        scroll.setBorderType_(0)
        scroll.setDrawsBackground_(False)
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        try:
            scroll.setAutomaticallyAdjustsContentInsets_(False)
            scroll.contentView().setAutomaticallyAdjustsContentInsets_(False)
        except Exception:
            pass
        try:
            scroll.setScrollerKnobStyle_(NSScrollerKnobStyleLight)
        except Exception:
            pass
        slip = SlipText.alloc().initWithFrame_(((0, 0), (w - pad * 2, 200)))
        slip.palette = self
        slip.setRichText_(False)
        slip.setImportsGraphics_(False)
        slip.setUsesFontPanel_(False)
        slip.setAllowsUndo_(True)
        slip.setDrawsBackground_(False)
        slip.setBackgroundColor_(NSColor.clearColor())
        slip.setTextColor_(self._ink)
        slip.setInsertionPointColor_(self._accent)
        slip.setTypingAttributes_(self._typing)
        slip.setDefaultParagraphStyle_(self._line_style)
        slip.setFont_(self._typing["NSFont"])
        slip.setAutomaticQuoteSubstitutionEnabled_(False)
        slip.setAutomaticDashSubstitutionEnabled_(False)
        slip.setAutomaticTextReplacementEnabled_(False)
        slip.setAutomaticSpellingCorrectionEnabled_(False)
        slip.setContinuousSpellCheckingEnabled_(False)
        slip.setGrammarCheckingEnabled_(False)
        slip.setVerticallyResizable_(True)
        slip.setHorizontallyResizable_(False)
        slip.setAutoresizingMask_(2)
        slip.setMinSize_((0, 200))
        slip.setMaxSize_((1.0e7, 1.0e7))
        slip.setTextContainerInset_((6, 8))
        container = slip.textContainer()
        container.setWidthTracksTextView_(True)
        container.setContainerSize_((w - pad * 2, 1.0e7))
        slip.setDelegate_(self)
        # 挂文本存储的编辑回调：同名插值位联动靠它精确跟踪偏移。
        # NSTextStorage 的 delegate 只有一个槽位，这里没被别处占用。
        storage = slip.textStorage()
        if storage is not None:
            storage.setDelegate_(self)
        scroll.setDocumentView_(slip)
        content.addSubview_(scroll)
        self.scroll = scroll
        self.slip = slip
        win.setInitialFirstResponder_(slip)

        self.thorn = waveform._ThornView.alloc().initWithFrame_(((pad, 40), (w - pad * 2, 28)))
        self.thorn.clears = False
        content.addSubview_(self.thorn)

        self.listView = NSView.alloc().initWithFrame_(((pad, pad), (w - pad * 2, 1)))
        content.addSubview_(self.listView)
        self.window = win
        self._place()

    def _place(self):
        """列表永远留出四行。行数一变就去改正文高度的话，光标会跳。"""
        if self.window is None or self.scroll is None or self.listView is None:
            return
        w, h = WIN_W, WIN_H
        pad = _PAD
        header_h, thorn_h = 22, 28
        list_h = _LIST_CAP * _ROW_H + 6
        gap = 8
        header_y = h - pad - header_h
        thorn_y = pad + list_h + gap
        text_y = thorn_y + thorn_h
        text_h = header_y - 8 - text_y
        width = w - pad * 2
        self.modeLabel.setFrame_(NSMakeRect(pad, header_y, w / 2 - pad, 20))
        self.hintLabel.setFrame_(NSMakeRect(w / 2, header_y, w / 2 - pad, 20))
        self.scroll.setFrame_(NSMakeRect(pad, text_y, width, text_h))
        self.slip.setMinSize_((0, text_h))
        container = self.slip.textContainer()
        if container is not None:
            container.setContainerSize_((width, 1.0e7))
        self.thorn.setFrame_(NSMakeRect(pad, thorn_y, width, thorn_h))
        self.listView.setFrame_(NSMakeRect(pad, pad, width, list_h))

    def _origin(self):
        frame = waveform.WaveformOverlay._screen_under_mouse()
        if frame is None:
            screen = NSScreen.mainScreen()
            frame = None if screen is None else screen.frame()
        if frame is None:
            return (200, 200)
        x = frame.origin.x + (frame.size.width - WIN_W) / 2
        y = frame.origin.y + frame.size.height * 0.38
        return (x, y)

    def _plain(self) -> str:
        if self.slip is None:
            return ""
        return str(self.slip.string() or "")

    def _set_text(self, text):
        if self.slip is None:
            return
        self._hint = ""
        storage = self.slip.textStorage()
        if storage is None:
            return
        self._mute = True
        try:
            n = int(storage.length())
            if not _apply_edit(self, (0, n), text or ""):
                return
            n = int(storage.length())
            if n > 0:
                storage.setAttributes_range_(self._typing, (0, n))
            self.slip.setTypingAttributes_(self._typing)
            self.slip.setSelectedRange_((n, 0))
            self.slip.scrollRangeToVisible_((n, 0))
        finally:
            self._mute = False
        self._restyle()
        self._refresh_rows()

    def _header_span(self, full: bool):
        """模板列表用整条标题栏；其余状态恢复左右两半。

        模板名原来只占左半条（右边留给提示），7 个模板就会被裁掉。
        选模板时提示让位——先让人看见有哪些可选项。
        """
        if self.modeLabel is None or self.hintLabel is None:
            return
        w = self.window.frame().size.width if self.window is not None else WIN_W
        f = self.modeLabel.frame()
        y, h = f.origin.y, f.size.height
        if full:
            self.modeLabel.setFrame_(((f.origin.x, y), (w - 2 * _PAD, h)))
            self.modeLabel.setFont_(NSFont.systemFontOfSize_(12))
            self.hintLabel.setHidden_(True)
        else:
            self.modeLabel.setFrame_(((f.origin.x, y), (w / 2 - _PAD, h)))
            self.modeLabel.setFont_(NSFont.systemFontOfSize_(12))
            self.hintLabel.setFrame_(((w / 2, y), (w / 2 - _PAD, h)))
            self.hintLabel.setHidden_(False)

    def _refresh_header(self):
        if self.modeLabel is None:
            return
        self._header_span(False)
        # 模板模式：标题显示模板名 + 插值位进度
        if self._template is not None:
            total = len(self._slots)
            step = min(self._slot_index + 1, total) if total else 0
            left = f"{self._template['name']}"
            if total:
                left += f"  ·  第 {step}/{total} 处"
            self.modeLabel.setStringValue_(left)
            self.hintLabel.setStringValue_(
                self._hint or self.app._tr("palette_template_hint")
            )
            return
        # 草稿态：**只在真的在选模板时**才接管标题。
        # 早先只要库里有模板就无条件改写标题，于是正常的
        # 「粘贴 · 应用名」永远显示不出来，连按了左右键也看不出变化。
        if self._template_names and self._board_is_blank():
            parts = []
            for i, name in enumerate(self._template_names):
                label = f"[表单] {name}" if self._template_forms.get(name) else name
                parts.append(f"[{label}]" if i == self._template_pick else label)
            text = "草稿  ·  " + "  ".join(parts)
            self._header_span(True)
            # 条目多时先缩一档字号，仍比裁掉最后几个好读。
            self.modeLabel.setFont_(NSFont.systemFontOfSize_(12 if len(text) <= 46 else 10))
            self.modeLabel.setStringValue_(text)
            return
        left = self._mode_text()
        name = self._target[1] if self._target else ""
        if name:
            left = f"{left} · {name}"
        self.modeLabel.setStringValue_(left)
        if self._snippet_edit:
            key = "palette_snippet_bound" if self._editing_token else "palette_snippet_edit"
        elif self._pick is not None:
            key = "palette_fill"
        elif self._suffix:
            key = "palette_tab"
        else:
            key = "palette_send"
        # 候选被截断时的提示优先于通用文案——它说的是「你看到的不是全部」，
        # 比「↩ 送出」更要紧。但压不过显式设置的 `_hint`（那是刚发生的操作回执）。
        note = self._row_notes[0] if self._row_notes else ""
        self.hintLabel.setStringValue_(
            self._hint or note or self.app._tr(key)
        )
        self._placeholder = self.app._tr("palette_empty")

    def _mode_text(self) -> str:
        # 标题说的是「这一下会怎么投」，不是全局默认：按本次捕获的目标应用
        # 查路由。Terminal 只复制；没有路由的 bundle 才退回全局模式。
        bundle = self._target[0] if self._target else ""
        mode = cfg.route_for(
            {
                "output_mode": self.app.config_get("output_mode", "paste"),
                "app_routes": self.app.config_get("app_routes", None),
            },
            bundle,
        )
        key = {
            "paste": "palette_paste",
            "both": "palette_both",
            "clipboard": "palette_clipboard",
        }.get(mode, "palette_paste")
        return self.app._tr(key)

    def _refresh_rows(self):
        if self.listView is None:
            return
        plain = self._plain()
        table = snippets.load_snippets()
        if self._snippet_edit:
            # 正文可能很长，不能拿它当搜索词。列表只用来选要改的那一条。
            rows = snippets.match_rows("", table, limit=_LIST_CAP)
            token = self._editing_token
            if token and all(row.get("token") != token for row in rows):
                hit = [
                    row for row in snippets.match_rows(token.lstrip(";"), table, limit=4)
                    if row.get("token") == token
                ]
                if hit:
                    rows = hit + rows[: _LIST_CAP - 1]
            self._rows = rows
            self._row_notes = []
        elif self._template is not None:
            # 模板里也要能用片段——这是组合式系统的基本要求：
            # 模板给结构，片段给内容，两者本来就该能嵌套。
            #
            # 早先这里直接置空，理由是「人正在填骨架，列表会挡住正文」。
            # 那个判断错了：挡不挡是布局问题，不该用「关掉功能」来解决。
            #
            # 只取片段，不掺补全建议：补全基于整段历史句，在模板的
            # 半成品正文里匹配出来的东西与眼前这个字段无关。
            found = self._snippet_query_range()
            self._rows = []
            self._row_notes = []
            if found is not None:
                _start, query = found
                self._rows = snippets.match_rows(query, table)[: pipe.ROW_CAP]
        else:
            # 候选行由各能力自己贡献，不在这里写 if 分支。
            # 顺序 = 能力优先级：片段在前（人主动要的），补全在后。
            # 「模板里能不能用片段」这类问题因此不再需要特殊判断——
            # 片段能力只要可用就会贡献行，跟在不在模板里无关。
            when = self._snapshot_when()
            self._rows = self._capabilities.collect_rows(when)[: pipe.ROW_CAP]
            self._row_notes = self._capabilities.collect_notes(when)
        self._suffix = self._completion_suffix(plain)
        if self._pick is not None and not (0 <= self._pick < len(self._rows)):
            self._pick = None
        for view in list(self.listView.subviews()):
            view.removeFromSuperview()
        width = float(self.listView.frame().size.width)
        row_h = _ROW_H
        cap = _LIST_CAP
        if self._pick is not None:
            if self._pick < self._list_offset:
                self._list_offset = self._pick
            elif self._pick >= self._list_offset + cap:
                self._list_offset = self._pick - cap + 1
        self._list_offset = max(0, min(self._list_offset, max(0, len(self._rows) - cap)))
        visible = self._rows[self._list_offset:self._list_offset + cap]
        y = float(self.listView.frame().size.height) - row_h - 2
        for offset_i, row in enumerate(visible):
            i = self._list_offset + offset_i
            ripe = bool(row.get("ripe")) and row.get("kind") != "thorn"
            can_delete = self._snippet_edit and row.get("kind") == "snippet"
            btn_w = width - (88 if ripe else 72 if can_delete else 0)
            btn = NSButton.alloc().initWithFrame_(NSMakeRect(0, y, btn_w, row_h - 2))
            btn.setBordered_(False)
            btn.setAlignment_(NSTextAlignmentLeft)
            btn.setAttributedTitle_(_row_title(row, self._ink, self._dim, self._accent, btn_w))
            btn.setTarget_(self)
            btn.setAction_("rowPressed:")
            btn.setTag_(i)
            btn.setToolTip_(row.get("text") or "")
            btn.setRefusesFirstResponder_(True)
            if i == self._pick:
                btn.setWantsLayer_(True)
                layer = btn.layer()
                if layer is not None:
                    layer.setCornerRadius_(8)
                    layer.setBackgroundColor_(_cg(157, 143, 240, 0.18))
            try:
                btn.cell().setLineBreakMode_(4)
            except Exception:
                pass
            self.listView.addSubview_(btn)
            if ripe:
                thorn = NSButton.alloc().initWithFrame_(NSMakeRect(width - 84, y + 4, 80, 24))
                thorn.setBordered_(False)
                thorn.setAlignment_(NSTextAlignmentRight)
                title = NSMutableAttributedString.alloc().initWithString_(
                    self.app._tr("palette_ripen")
                )
                title.setAttributes_range_(
                    {"NSFont": NSFont.systemFontOfSize_(12), "NSColor": self._accent},
                    (0, len(self.app._tr("palette_ripen"))),
                )
                thorn.setAttributedTitle_(title)
                thorn.setTarget_(self)
                thorn.setAction_("ripenPressed:")
                thorn.setTag_(i)
                thorn.setRefusesFirstResponder_(True)
                self.listView.addSubview_(thorn)
            elif can_delete:
                delete = NSButton.alloc().initWithFrame_(NSMakeRect(width - 68, y + 4, 64, 24))
                delete.setBordered_(False)
                delete.setAlignment_(NSTextAlignmentRight)
                title = NSMutableAttributedString.alloc().initWithString_(
                    self.app._tr("palette_snippet_delete")
                )
                title.setAttributes_range_(
                    {
                        "NSFont": NSFont.systemFontOfSize_(12),
                        "NSColor": self._dim,
                    },
                    (0, len(self.app._tr("palette_snippet_delete"))),
                )
                delete.setAttributedTitle_(title)
                delete.setTarget_(self)
                delete.setAction_("snippetDeletePressed:")
                delete.setTag_(i)
                delete.setRefusesFirstResponder_(True)
                self.listView.addSubview_(delete)
            y -= row_h
        self._refresh_header()
        if self.slip is not None:
            self.slip.setNeedsDisplay_(True)

    def _completion_suffix(self, plain: str) -> str:
        if not plain or self.slip is None:
            return ""
        span = self.slip.selectedRange()
        if int(span.length) != 0 or int(span.location) != len(plain):
            return ""
        return pipe.complete(plain)

    def _take_pick(self):
        if self._pick is None or not (0 <= self._pick < len(self._rows)):
            return
        row = self._rows[self._pick]
        self._pick = None
        if row.get("kind") == "snippet":
            self._pick_snippet(row)
            return
        if row.get("kind") == "skill":
            self._pick_skill(row)
            return
        self._set_text(row["text"])

    def _pick_skill(self, row):
        """把 `#查询词` 换成该技能的 SKILL.md 绝对路径，后面留一个空格。

        与片段的关键差别：**不打 tag 底色**。tag 表示「这段是片段展开的」，
        技能插入的是一条普通路径，人还要在它前后接着写自己的话。

        为什么要留空格：路径后面直接接着打字会贴着路径，视觉上分不清边界，
        而且送出时 agent 侧解析路径也会把后一个字吞进去。
        """
        slip = self.slip
        if slip is None:
            return
        path = row.get("path") or ""
        if not path:
            return
        text = path + " "

        span = self._skill_range()
        if span is None:
            # 没有可替换的查询词（比如从列表里点的），在光标处插入
            sel = slip.selectedRange()
            span = (int(sel[0]), int(sel[1]))

        self._mute = True
        try:
            if not _apply_edit(self, span, text):
                return
            storage = slip.textStorage()
            if storage is not None:
                start = int(span[0])
                length = len(text)
                if length > 0:
                    storage.setAttributes_range_(self._typing, (start, length))
                    # 技能路径单独上色：它和散文不是一回事，人一眼要能分出来
                    storage.addAttribute_value_range_(
                        SlipText.TT_SKILL, True, (start, length)
                    )
            slip.setSelectedRange_((int(span[0]) + len(text), 0))
            slip.scrollRangeToVisible_((int(span[0]) + len(text), 0))
        finally:
            self._mute = False
        self._restyle()
        self._pick = None
        self._refresh_rows()
        self._focus_slip()

    def _pick_snippet(self, row):
        """插入片段为 tag：删掉查询词，把正文标成 tag 放进去。

        与旧实现的两处关键差别：
        1. **只替换查询词那一段**，不再清空整个输入框（旧代码 rng=(0,n)）。
        2. 插入的文字带 TTTag 属性，显示为有底色的 tag，能一眼看出是片段。

        tag 属性只活在编辑器里——送出时 `_plain()` / `_export_rtf()` 取的是
        文字本身，自定义属性自然消失，目标应用收到的就是普通文字。
        """
        if self._snippet_edit:
            self._load_snippet_for_edit(row)
            return
        slip = self.slip
        if slip is None:
            return
        token = row.get("token")
        template = snippets.load_snippets().get(token)
        if template is None:
            return
        text, _cursor = snippets.expand_template(template)

        span = self._query_range()
        if span is None:
            # 没有可替换的查询词（比如从列表里点的），在光标处插入
            sel = slip.selectedRange()
            span = (int(sel[0]), int(sel[1]))

        self._mute = True
        try:
            if not _apply_edit(self, span, text):
                return
            storage = slip.textStorage()
            if storage is not None:
                start = int(span[0])
                length = len(text)
                if length > 0:
                    storage.setAttributes_range_(self._typing, (start, length))
                    storage.addAttribute_value_range_(
                        SlipText.TT_TAG, True, (start, length)
                    )
                    if token:
                        storage.addAttribute_value_range_(
                            SlipText.TT_TAG_NAME, str(token), (start, length)
                        )
            slip.setSelectedRange_((int(span[0]) + len(text), 0))
            slip.scrollRangeToVisible_((int(span[0]) + len(text), 0))
        finally:
            self._mute = False
        self._restyle()
        self._pick = None
        self._refresh_rows()
        self._focus_slip()

    def _trigger_span(self, markers):
        """光标前的触发串要替换的范围 `(location, length)`；没有则 None。

        **必须**是这个形状：`replaceCharactersInRange_withString_` 要的是
        NSRange(location, length)。早先返回 `(start, end)`，直接喂进去时被
        当成「从 start 删 end 个」，把后面一大段正文一起吃了。两个都是整数，
        代码上看不出错。

        触发规则在 `editor_capabilities.trigger_range` 里，与候选行用的是
        同一份，所以「列出来的」和「被替换的」永远是同一段。
        """
        from . import editor_capabilities as ec

        slip = self.slip
        if slip is None:
            return None
        span = slip.selectedRange()
        if int(span.length) != 0:
            return None
        text = self._plain()
        found = ec.trigger_range(text, int(span.location), markers)
        if found is None:
            return None
        start, query = found
        return (start, 1 + len(query))

    def _snippet_query_range(self):
        """光标前正在输入的片段查询：(起点, 查询词)；没有则 None。

        **任意位置**打出 `;` 后开始匹配，不要求光标在文末，也不要求后面
        跟空格——只要求「光标前是一个 `;` 开头的连续串」。

        `#` 更靠近光标时这里返回 None：一个串里只认最近的那个触发符。
        """
        from . import editor_capabilities as ec

        slip = self.slip
        if slip is None:
            return None
        span = slip.selectedRange()
        if int(span.length) != 0:
            return None
        return ec.query_range(self._plain(), int(span.location))

    def _query_range(self):
        """要被替换掉的范围：`;查询词` 那一段（`location, length`）。"""
        from . import editor_capabilities as ec

        return self._trigger_span(ec.SNIPPET_TRIGGERS)

    def _skill_range(self):
        """要被替换掉的范围：`#查询词` 那一段（`location, length`）。"""
        from . import editor_capabilities as ec

        return self._trigger_span(ec.SKILL_TRIGGERS)

    def _load_snippet_for_edit(self, row):
        """把选中片段的库存原文放进当前输入框，| 留在正文里。"""
        token = row.get("token")
        template = snippets.load_snippets().get(token)
        if not token or template is None:
            return
        self._editing_token = token
        self._set_text(template)
        self._hint = self.app._tr("palette_snippet_bound")
        self._refresh_header()
        self._focus_slip()

    def snippetDeletePressed_(self, _sender):
        token = None
        try:
            idx = int(_sender.tag())
        except Exception:
            idx = -1
        if 0 <= idx < len(self._rows):
            token = self._rows[idx].get("token")
        token = token or self._editing_token
        if not token or not snippets.delete_snippet(token):
            self._hint = self.app._tr("snippets_invalid_token")
            self._refresh_header()
            return
        if self._editing_token == token:
            self._editing_token = None
            self._set_text("")
        self._hint = self.app._tr("snippets_deleted")
        self._refresh_rows()
        self._focus_slip()

    def _save_snippet_request(self):
        """⌘S：把当前输入框存成片段。输入法未上屏、输入框只有空白时不响应。

        正在改一条已有片段时，直接覆盖那条，不再问记号。
        """
        if self.slip is None:
            return False
        if self.slip.hasMarkedText():
            return False
        snapshot = self._plain()
        if not snapshot.strip():
            return False
        if self._snippet_edit and self._editing_token:
            self._write_snippet(self._editing_token, snapshot)
            return True
        self.app._prompt_text_async(
            self.app._tr("dlg_snippet_name"), "snippet_save", {"text": snapshot}
        )
        return True

    def _write_snippet(self, token, body):
        text = (body or "").strip()
        if not text:
            self._hint = self.app._tr("snippets_invalid_body")
            self._refresh_header()
            return
        if snippets.save_snippet(token, text):
            normalized = snippets.normalize_token(token)
            self._editing_token = normalized or token
            self._hint = self.app._tr("snippets_saved")
        else:
            self._hint = self.app._tr("snippet_invalid_token")
        self._refresh_rows()
        self._focus_slip()

    def snippet_saved(self, value, snapshot):
        """命名对话框回来：None 是取消；否则把开框时的快照正文存进片段库。"""
        if value is None:
            return
        self._write_snippet(value, snapshot)

    def _capture_target(self):
        bundle, name = front_app()
        if bundle and bundle != _own_bundle():
            self._target = (bundle, name)
            self._target_pid = front_app_pid()

    def _promote(self):
        self._promoted = False
        try:
            self._promoted = app_icon.promote_to_regular()
        except Exception:
            logger.debug("palette: promote failed", exc_info=True)

    def _demote(self):
        if not self._promoted:
            return
        if self._settings_visible():
            panel = getattr(self.app, "_settings_panel", None)
            if panel is not None:
                panel._policy_promoted = True
            self._promoted = False
            return
        self._promoted = False
        try:
            NSApplication.sharedApplication().setActivationPolicy_(
                NSApplicationActivationPolicyAccessory
            )
        except Exception:
            logger.debug("palette: demote failed", exc_info=True)

    def _settings_visible(self) -> bool:
        panel = getattr(self.app, "_settings_panel", None)
        win = getattr(panel, "window", None) if panel else None
        try:
            return bool(win is not None and win.isVisible())
        except Exception:
            return False

    def _activate_self(self):
        try:
            NSRunningApplication.currentApplication().activateWithOptions_(
                NSApplicationActivateIgnoringOtherApps
            )
        except Exception:
            try:
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                logger.debug("palette: activate failed", exc_info=True)

    def _activate_target(self) -> bool:
        """把焦点还给调用前的应用。返回是否成功。

        顺序很要紧：**先按 pid 找**，pid 死了再按 bundle 找。
        只按 bundle 找会激活同应用的另一实例（多窗口场景很常见），
        而 pid 是唯一能指认「刚才那个」的东西。
        """
        bundle = self._target[0] if self._target else ""
        if not bundle:
            return True
        pid = int(getattr(self, "_target_pid", 0) or 0)
        apps = []
        try:
            apps = list(NSWorkspace.sharedWorkspace().runningApplications())
        except Exception:
            logger.debug("palette: cannot list running apps", exc_info=True)

        # 1) pid 精确匹配
        if pid:
            for app in apps:
                try:
                    if int(app.processIdentifier()) == pid and app.isTerminated() is False:
                        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                        return True
                except Exception:
                    continue
            logger.info("palette: target pid %s gone, falling back to bundle %s", pid, bundle)

        # 2) bundle 降级
        for app in apps:
            try:
                if str(app.bundleIdentifier() or "") == bundle:
                    app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                    return True
            except Exception:
                continue
        logger.warning("palette: restore focus failed (bundle=%s pid=%s)", bundle, pid)
        return False


def _label(text, x, y, width, color, size, align):
    label = NSTextField.labelWithString_(text)
    label.setFrame_(NSMakeRect(x, y, width, 20))
    label.setTextColor_(color)
    label.setFont_(NSFont.systemFontOfSize_(size))
    label.setAlignment_(align)
    return label


def _write_image_png(png):
    """把一张 PNG 放进剪贴板。右键「复制图片」用。"""
    if not png:
        return False
    try:
        from AppKit import NSPasteboard, NSPasteboardTypePNG
        from Foundation import NSData

        data = NSData.dataWithBytes_length_(png, len(png))
        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        board.declareTypes_owner_([NSPasteboardTypePNG], None)
        return bool(board.setData_forType_(data, NSPasteboardTypePNG))
    except Exception:
        logger.exception("palette: 复制图片失败")
        return False


def _apply_edit(owner, span, piece):
    """在面板输入框里做一次**可撤销**的替换。piece 是 str 或 NSAttributedString。

    为什么所有程序化编辑都要走这里：NSTextView 的撤销登记挂在
    `shouldChangeTextInRange:replacementString:` 上，直接改 textStorage
    不经过它，⌘Z 就撤不掉；更糟的是，撤销栈里的旧记录仍按旧位置记账，
    下一次 ⌘Z 会改到已经变短的正文上，直接抛 NSRangeException。
    早先片段展开、插入图片、接受补全各写各的，全都绕过了这一层。

    放在模块级而不是 Palette 的方法里：PyObjC 会把下划线开头、不含其它
    下划线的名字当成 0 参数 selector，带参数的会直接让类体处理失败。

    返回 False 表示被骨架守卫拦下（模板里的固定文字）。
    """
    slip = owner.slip
    if slip is None:
        return False
    storage = slip.textStorage()
    if storage is None:
        return False
    text = piece.string() if hasattr(piece, "string") else str(piece or "")
    if not slip.shouldChangeTextInRange_replacementString_(span, text):
        return False
    # 断开上一条连续键入的合并：程序化编辑应当自成一步。
    try:
        slip.breakUndoCoalescing()
    except Exception:
        logger.debug("palette: break undo failed", exc_info=True)
    try:
        if isinstance(piece, str):
            storage.replaceCharactersInRange_withString_(span, text)
        else:
            storage.replaceCharactersInRange_withAttributedString_(span, piece)
    finally:
        slip.setTypingAttributes_(owner._typing)
    slip.didChangeText()
    return True


def _slot_index_at(slots, offset: int, total: int = 0):
    """偏移落在哪个插值位的管辖区间里。区间是 [本插值位, 下一个插值位)。"""
    for index, (start, _name) in enumerate(slots):
        limit = slots[index + 1][0] if index + 1 < len(slots) else total or 10**9
        if int(start) <= offset <= limit:
            return index
    return None
