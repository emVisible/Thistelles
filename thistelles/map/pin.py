"""贴图：把一张截图钉在屏幕上，可拖动、可缩放、可关闭。

这是 human 模式和 AI 模式之外的**第三种**产物形态——不是「截了给人看」，
是「截了留在桌上」。Snipaste 把它做成 F3，我们跟随同样的心智。

三条实现约束：

1. **层级要高但不能抢焦点**：`NSFloatingWindowLevel` 之上、`NSPanel` 且
   `nonactivatingPanel`，这样贴图不打断你正在写的字。
2. **缩放要跟着屏幕点走**：图片有自己的像素尺寸，窗口用点。混了就变形。
3. **多个贴图要能叠**：每次贴图开一个新窗口，靠窗口 manager 管生命周期。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# 缩放上下限：太小的贴图看不清，太大会挡住整块屏。
MIN_SCALE = 0.1
MAX_SCALE = 4.0

# 贴图层级。
#
# 实测 25（NSStatusWindowLevel）不够：切到全屏应用时会被盖住。
# 1000 是 NSScreenSaverWindowLevel，那是系统弹窗的层，太高。
# 取 999：在绝大多数应用窗口之上，又不越到系统弹窗那一层。
PIN_LEVEL = 999


class PinnedImage:
    """一张贴在屏幕上的图。

    生命周期由调用方持有；关掉窗口后 `closed` 为真，可以从列表里摘掉。
    """

    def __init__(self, png: bytes, *, origin: tuple[float, float] | None = None,
                 rect: tuple[float, float, float, float] | None = None):
        self.png = png
        self.window = None
        self.closed = False
        self._closing = False
        self._origin = origin
        # 框选的屏幕矩形（左上原点）。给了就按它定位，保证「停在原位置」。
        self.rect = rect

    def show(self):
        try:
            from AppKit import (
                NSImage,
                NSMakeRect,
                NSBackingStoreBuffered,
                NSWindow,
                NSWindowStyleMaskBorderless,
            )
        except ImportError:
            logger.debug("pin: AppKit 不可用")
            return False

        image = NSImage.alloc().initWithData_(self.png)
        if image is None:
            return False
        size = image.size()
        if size.width <= 0 or size.height <= 0:
            return False

        x, y = self._window_origin(size)
        # 用 NSWindow 而不是 NSPanel，且 styleMask 给 Borderless。
        # NSPanel + styleMask 0 实测 canBecomeKey=False，会被系统当成「非交互窗」，
        # 层级再高也可能被别的应用压住；Borderless 的 NSWindow 行为更可预测。
        win = _pin_window_class().alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, size.width, size.height),
            NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered,
            False,
        )
        # 置顶：用 NSStatusWindowLevel（25）而不是 floating（3）。
        # 3 只是「浮在普通窗口上」，会被全屏应用和部分面板盖住；
        # 25 与菜单栏同层，切到别的应用、甚至全屏时都还在最上面——
        # 这才是「截图后一直看着它」需要的层级。
        win.setLevel_(PIN_LEVEL)
        win.setOpaque_(False)
        win.setHasShadow_(True)
        win.setCollectionBehavior_(
            1 | 256  # canJoinAllSpaces | fullScreenAuxiliary
        )

        # 必须让窗口能成为 key/main，否则鼠标点击和拖动都进不来。
        # Borderless 的 NSWindow 默认两者都是 False（实测），
        # 结果是「看得到图但点不动」——和早先遮罩拖不动是同一类症状。
        win.setAcceptsMouseMovedEvents_(True)
        view = _pin_view_class().alloc().initWithFrame_(((0, 0), size))
        if view is None:
            return False
        view.bindImage_owner_(image, self)
        win.setContentView_(view)
        win.orderFrontRegardless()
        self.window = win
        # 进场动效：边缘亮一下再淡回去，提示「图在这一块，已经就位了」。
        self._glow_in()
        return True

    def _glow_in(self):
        """边缘发光：亮起 → 停一下 → 淡出。

        用 Core Animation 做真过渡，不是「等 0.55 秒然后一下切到 0」。
        三段参数：

        - 起：0.14s 从全透明升到亮（easeOut，快速到位）
        - 停：0.35s 保持亮（人来得及看清是哪一块）
        - 落：0.65s 淡到 0（easeInEaseOut，收得柔和）

        为什么选边缘而不是整窗淡入：人刚框完那块地方，需要的是确认
        「就是这里」——一圈亮边正好指认位置，也不遮住图本身。
        """
        win = self.window
        if win is None:
            return
        try:
            from AppKit import NSColor
            from Quartz import (
                CABasicAnimation,
                CAMediaTimingFunction,
                kCAMediaTimingFunctionEaseInEaseOut,
                kCAMediaTimingFunctionEaseOut,
            )

            view = win.contentView()
            if view is None:
                return
            view.setWantsLayer_(True)
            layer = view.layer()
            if layer is None:
                return

            color = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.61, 0.56, 0.94, 0.95
            ).CGColor()
            clear = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.61, 0.56, 0.94, 0.0
            ).CGColor()

            layer.setBorderWidth_(2.0)
            layer.setCornerRadius_(2.0)
            layer.setBorderColor_(clear)

            fade_in = CABasicAnimation.animationWithKeyPath_("borderColor")
            fade_in.setFromValue_(clear)
            fade_in.setToValue_(color)
            fade_in.setDuration_(0.14)
            fade_in.setTimingFunction_(
                CAMediaTimingFunction.functionWithName_(kCAMediaTimingFunctionEaseOut)
            )
            fade_in.setFillMode_("forwards")
            fade_in.setRemovedOnCompletion_(False)
            layer.addAnimation_forKey_(fade_in, "ttGlowIn")

            fade_out = CABasicAnimation.animationWithKeyPath_("borderColor")
            fade_out.setFromValue_(color)
            fade_out.setToValue_(clear)
            fade_out.setDuration_(0.65)
            fade_out.setBeginTime_(
                __import__("Quartz").CACurrentMediaTime() + 0.49
            )
            fade_out.setTimingFunction_(
                CAMediaTimingFunction.functionWithName_(
                    kCAMediaTimingFunctionEaseInEaseOut
                )
            )
            fade_out.setFillMode_("forwards")
            fade_out.setRemovedOnCompletion_(False)
            layer.addAnimation_forKey_(fade_out, "ttGlowOut")
        except Exception:
            logger.debug("pin: glow failed", exc_info=True)

    def image_size(self):
        """原图像素尺寸。给缩放设上限用（不超过原始像素，避免放大后糊）。"""
        try:
            from AppKit import NSImage
            from Foundation import NSData

            data = NSData.dataWithBytes_length_(self.png, len(self.png))
            image = NSImage.alloc().initWithData_(data)
            if image is None:
                return None
            size = image.size()
            return (float(size.width), float(size.height))
        except Exception:
            return None

    def copy_to_clipboard(self) -> bool:
        """复制当前这张图。成功时边缘再亮一下作反馈。"""
        ok = copy_png_to_clipboard(self.png)
        if ok:
            self._glow_in()
        return ok

    def _window_origin(self, size) -> tuple[float, float]:
        """窗口该摆在哪。

        优先级：框选矩形（停在原位置）> 显式 origin > 鼠标附近。
        """
        if self.rect is not None:
            return _appkit_origin_from_rect(self.rect)
        if self._origin is not None:
            return self._origin
        return _default_origin(size)

    def close_animated(self, duration: float = 0.18):
        """淡出 + 轻微缩小后关掉。

        右键「复制并删除」不能瞬间消失：人需要看见「这张确实被拿走了」。
        动画只改 alpha 与 frame，不碰图片本身；复制失败时调用方不该走这里。
        """
        if self._closing:
            return
        win = self.window
        if win is None:
            self.closed = True
            return
        self._closing = True
        try:
            from AppKit import NSAnimationContext
        except ImportError:
            self.close()
            self._closing = False
            return

        frame = win.frame()
        inset = 0.03
        target = (
            (
                frame.origin.x + frame.size.width * inset,
                frame.origin.y + frame.size.height * inset,
            ),
            (
                frame.size.width * (1 - 2 * inset),
                frame.size.height * (1 - 2 * inset),
            ),
        )

        def run(ctx):
            ctx.setDuration_(duration)
            win.animator().setAlphaValue_(0.0)
            win.animator().setFrame_display_(target, True)

        def done():
            self.close()
            self._closing = False

        NSAnimationContext.runAnimationGroup_completionHandler_(run, done)

    def close(self):
        if self.window is not None:
            self.window.orderOut_(None)
            self.window = None
        self.closed = True


def _appkit_origin_from_rect(rect: tuple[float, float, float, float]) -> tuple[float, float]:
    """把「屏幕左上原点的框选矩形」换成 NSWindow 需要的左下原点坐标。

    AppKit 的窗口 frame 是左下原点；框选给的是左上原点。不换算会上下翻转，
    表现是「贴图跑到了屏幕另一半」。

    换算用主屏高度：
        appkit_y = screen_h − (rect_y + rect_h)
    """
    try:
        from AppKit import NSScreen

        screen_h = NSScreen.mainScreen().frame().size.height
    except Exception:
        return (rect[0], rect[1])
    return (rect[0], screen_h - (rect[1] + rect[3]))


def copy_png_to_clipboard(png: bytes) -> bool:
    """把 PNG 放进系统剪贴板（图片类型，不是文本）。

    为什么不用 pbcopy：它只收文本。图片要用 NSPasteboard + NSPasteboardTypePNG，
    这样在微信、Keynote、Figma 里都能直接 ⌘V 粘出来。
    """
    try:
        from AppKit import NSPasteboard, NSPasteboardTypePNG
        from Foundation import NSData
    except ImportError:
        return False
    try:
        data = NSData.dataWithBytes_length_(png, len(png))
        if data is None:
            return False
        board = NSPasteboard.generalPasteboard()
        board.clearContents()
        ok = board.setData_forType_(data, NSPasteboardTypePNG)
        return bool(ok)
    except Exception:
        logger.debug("pin: clipboard write failed", exc_info=True)
        return False


def _default_origin(size) -> tuple[float, float]:
    """默认摆在鼠标附近而不是屏幕中心——中心会挡住你正在看的东西。"""
    try:
        import Quartz  # type: ignore
        from AppKit import NSScreen

        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        screen_h = NSScreen.mainScreen().frame().size.height
        # CGEvent 是左上原点，AppKit 是左下；这里要换成左下给窗口用
        x = loc.x + 20
        y = screen_h - loc.y - size.height - 20
        return (max(0.0, min(x, 2560 - size.width)), max(0.0, min(y, screen_h - size.height)))
    except Exception:
        return (200.0, 200.0)


_PIN_WINDOW_CLASS = None


def _pin_window_class():
    """能成为 key 的无边框窗口。

    Borderless 的 NSWindow 默认 `canBecomeKeyWindow` 是 False（实测），
    于是鼠标点击/拖动进不来——「看得到图但点不动」。
    子类化并返回 True 是最小且可靠的修法。
    """
    global _PIN_WINDOW_CLASS
    if _PIN_WINDOW_CLASS is not None:
        return _PIN_WINDOW_CLASS
    import objc
    from AppKit import NSWindow

    class _PinWindow(NSWindow):
        def canBecomeKeyWindow(self):
            return True

        def canBecomeMainWindow(self):
            return True

    _PIN_WINDOW_CLASS = _PinWindow
    return _PinWindow


_PIN_VIEW_CLASS = None


def _pin_view_class():
    """延迟构建 NSView 子类。

    不能写在函数体内每次新建：PyObjC 会给每个类名注册一次，重复注册
    会抛「class already exists」。也不能在模块顶层直接建：没有 AppKit
    的环境（测试、CI）import 就崩。所以用「首次使用时建一次」。
    """
    global _PIN_VIEW_CLASS
    if _PIN_VIEW_CLASS is not None:
        return _PIN_VIEW_CLASS
    import objc
    from AppKit import NSView

    class _PinView(NSView):
        """只做三件事：画图、拖动移动窗口、滚轮缩放。"""

        def initWithFrame_(self, frame):
            self = objc.super(_PinView, self).initWithFrame_(frame)
            if self is None:
                return None
            self._image = None
            self._owner = None
            self._drag_origin = None
            return self

        def bindImage_owner_(self, image, owner):
            self._image = image
            self._owner = owner

        def isOpaque(self):
            return False

        def drawRect_(self, rect):
            if self._image is not None:
                self._image.drawInRect_(self.bounds())

        def rightMouseDown_(self, event):
            """右键 = 复制到剪贴板，然后带着过渡删掉这张贴图。

            和 Snipaste 的「拿走」一致：右键不是菜单，是一次完成的动作。
            复制失败就不删——不能让人以为图拿走了，实际上剪贴板里没有。
            """
            if self._owner is None:
                return
            if self._owner.copy_to_clipboard():
                self._owner.close_animated()

        def mouseDown_(self, event):
            if self._owner is None:
                return
            if event.clickCount() == 2:
                self._owner.close()
                return
            # 单击 = 复制这张图。这与 Snipaste 的手感一致：
            # 贴图既是「看着」，也是「随时拿走」。
            self._owner.copy_to_clipboard()
            self._drag_origin = event.locationInWindow()

        def mouseDragged_(self, event):
            if self._drag_origin is None or self._owner is None or self._owner.window is None:
                return
            win = self._owner.window
            f = win.frame()
            # 用「当前点 − 按下点」的 delta，避免累积误差把窗口甩飞
            cur = event.locationInWindow()
            dx = cur.x - self._drag_origin.x
            dy = cur.y - self._drag_origin.y
            win.setFrameOrigin_((f.origin.x + dx, f.origin.y + dy))

        def mouseUp_(self, event):
            self._drag_origin = None

        def scrollWheel_(self, event):
            """滚轮缩放，**锁死宽高比**。

            早先宽高各自乘 factor 再各自 max() 钳位：多次缩放后比例会漂，
            一张方图能缩成长条。现在只算一个比例，宽高都由它推出来，
            再按「不超出原始像素」封顶。
            """
            if self._owner is None or self._owner.window is None:
                return
            delta = event.scrollingDeltaY()
            if delta == 0:
                return
            win = self._owner.window
            f = win.frame()
            ratio = f.size.width / f.size.height if f.size.height else 1.0

            factor = 1.05 if delta > 0 else 0.95
            new_w = f.size.width * factor
            # 按比例推高度，不用各自乘——这是修比例漂移的关键
            new_h = new_w / ratio if ratio else f.size.height * factor

            # 最小/最大都按宽度钳，再推回高度，保证钳位也不破坏比例
            native = self._owner.image_size()
            if native and native[0] > 0:
                max_w = max(native[0], 40.0)
            else:
                max_w = 8000.0
            new_w = max(40.0, min(new_w, max_w))
            new_h = new_w / ratio if ratio else f.size.height

            new_x = f.origin.x - (new_w - f.size.width) / 2
            new_y = f.origin.y - (new_h - f.size.height) / 2
            win.setFrame_display_(((new_x, new_y), (new_w, new_h)), True)

        def keyDown_(self, event):
            if self._owner is None:
                return
            if event.keyCode() in (53, 51):  # Esc / Delete
                self._owner.close()

    _PIN_VIEW_CLASS = _PinView
    return _PinView
