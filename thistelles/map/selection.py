"""框选：全屏半透明遮罩上拖一个矩形。

这是 human 模式与 ai 模式的根本区别所在——人要**指定**截哪块，AI 要**整窗**。
把它做成独立模块而不是塞进 palette，因为两者的生命周期不同：palette 是
输入框，这是抓图工具。

三条实现约束（都是 AppKit 的坑）：

1. 遮罩必须覆盖**所有屏幕**且无边无框，否则边缘会露出桌面。
2. 必须是 `NSScreenSaverWindowLevel`——比普通浮动窗高，才盖得住菜单栏。
   但**不能**进全屏空间（`canJoinAllSpaces` 要开，否则切换空间时消失）。
3. 鼠标事件用 `mouseDown/mouseDragged/mouseUp` 三个方法，不要用 local monitor：
   monitor 在别的应用是前台时收不到。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _appkit():
    import AppKit  # type: ignore

    return AppKit


class SelectionOverlay:
    """一个全屏框选层。用法：

        overlay = SelectionOverlay(on_done=callback)
        overlay.begin()

    回调收到 `(x, y, w, h)`（屏幕点，左上原点），取消时收到 `None`。
    坐标已经换算到**主屏左上原点**，可直接给 ScreenCaptureKit 用。
    """

    def __init__(self, on_done):
        self._on_done = on_done
        self._windows: list = []
        self._views: list = []
        self._origin = None      # 起点（全局坐标）
        self._current = None     # 当前点
        self._active = None      # 起始所在的那个 view
        self.min_size = 8        # 小于这个就当误触，视为取消
        self._previous_policy = None

    def begin(self):
        AppKit = _appkit()

        # 关键：必须先把应用激活。
        # 本应用是 accessory（菜单栏型），平时不 active。不激活的话，
        # 我们自己的 NSWindow 收不到 mouseDown/mouseDragged——遮罩会出现，
        # 但拖不动，表现为「按了快捷键没反应」。
        app = AppKit.NSApplication.sharedApplication()
        previous_policy = int(app.activationPolicy())
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        app.activateIgnoringOtherApps_(True)
        self._previous_policy = previous_policy

        screens = AppKit.NSScreen.screens()
        for screen in screens:
            win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                screen.frame(),
                AppKit.NSWindowStyleMaskBorderless,
                AppKit.NSBackingStoreBuffered,
                False,
            )
            win.setLevel_(AppKit.NSScreenSaverWindowLevel)
            win.setOpaque_(False)
            win.setBackgroundColor_(AppKit.NSColor.clearColor())
            win.setIgnoresMouseEvents_(False)
            win.setCollectionBehavior_(
                AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                | AppKit.NSWindowCollectionBehaviorStationary
                | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            )
            view = _SelectionView.alloc().initWithFrame_(
                AppKit.NSMakeRect(0, 0, screen.frame().size.width, screen.frame().size.height)
            )
            view.setOverlay_(self)
            win.setContentView_(view)
            win.orderFrontRegardless()
            self._windows.append(win)
            self._views.append(view)
        # 让所有屏都重画一次，避免第一帧是黑的
        for view in self._views:
            view.setNeedsDisplay_(True)

    def _screen_origin(self):
        """全局坐标的原点。

        AppKit 的窗口坐标是「左下原点」，而截图与 AX 用「左上原点」。
        各屏的 frame 已经带全局偏移，所以这里只做一次 Y 翻转，
        以**主屏高度**为基准——不是每块屏各自的高度。
        """
        AppKit = _appkit()
        main = AppKit.NSScreen.screens()[0]
        return main.frame().size.height

    def to_screen_point(self, window, view_point):
        """view 内坐标（左下原点）→ 全局屏幕坐标（左上原点）。

        推导：view 点的全局左下级是 `win.origin + view_point`；主屏高 H 时，
        左上坐标 = H − 左下级 y。但窗口本身也可能不在 y=0，所以要用
        「窗口顶边」而不是主屏高：

            y_top = (win.origin.y + win.height) − view_point.y

        这与 `_SelectionView.drawRect_` 里的反算互为逆运算，两处必须一致。
        """
        win_frame = window.frame()
        gx = win_frame.origin.x + view_point.x
        gy_top = (win_frame.origin.y + win_frame.size.height) - view_point.y
        return (gx, gy_top)

    def mouse_down(self, window, view, event):
        self._active = view
        self._origin = self.to_screen_point(window, event.locationInWindow())
        self._current = self._origin
        view.setNeedsDisplay_(True)

    def mouse_dragged(self, window, view, event):
        if self._origin is None:
            return
        self._current = self.to_screen_point(window, event.locationInWindow())
        for v in self._views:
            v.setNeedsDisplay_(True)

    def mouse_up(self, window, view, event):
        if self._origin is None:
            self._finish(None)
            return
        self._current = self.to_screen_point(window, event.locationInWindow())
        x0, y0 = self._origin
        x1, y1 = self._current
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        rect = (left, top, right - left, bottom - top)
        if rect[2] < self.min_size or rect[3] < self.min_size:
            self._finish(None)
            return
        self._finish(rect)

    def cancel(self):
        self._finish(None)

    def _finish(self, rect):
        for win in self._windows:
            win.orderOut_(None)
        self._windows = []
        self._views = []
        callback = self._on_done
        self._on_done = None
        if callback is not None:
            callback(rect)

    def selection_rect(self):
        """当前选择框（全局左上原点），给 view 画那个亮框用。"""
        if self._origin is None or self._current is None:
            return None
        x0, y0 = self._origin
        x1, y1 = self._current
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        return (left, top, right - left, bottom - top)


def _make_view_class():
    AppKit = _appkit()
    ObjectiveC = __import__("objc")

    class _SelectionView(AppKit.NSView):
        """半透明遮罩 + 选择框。

        `drawRect_` 里画两层：整体压暗 40%，选中的那块挖出来（用
        `NSCompositingOperationCopy` 擦掉），再描一圈 1px 亮边。
        """

        # 注意：这里**不能**写 `def overlay(self)`。Python 里实例属性会遮蔽
        # 同名方法，而 `view.overlay = x` 一赋值，方法就没了——事件回调里
        # 再调 `self.overlay()` 会抛 "object is not callable"，异常被 AppKit
        # 吞掉，表现为「遮罩出现但拖不动」。统一走属性 + setter。
        def setOverlay_(self, value):
            self._overlay = value

        def acceptsFirstResponder(self):
            return True

        def drawRect_(self, rect):
            overlay = getattr(self, "_overlay", None)
            if overlay is None:
                return
            AppKit.NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.40).set()
            AppKit.NSBezierPath.fillRect_(self.bounds())

            selection = overlay.selection_rect()
            if selection is None:
                return
            left, top, width, height = selection
            # 全局左上坐标 → 本 view 的左下坐标
            win_frame = self.window().frame()
            local_x = left - win_frame.origin.x
            local_y = (win_frame.origin.y + win_frame.size.height) - top - height
            box = AppKit.NSMakeRect(local_x, local_y, width, height)
            # 挖洞：用 Copy 合成把这块变透明
            AppKit.NSGraphicsContext.currentContext().setCompositingOperation_(
                AppKit.NSCompositingOperationCopy
            )
            AppKit.NSColor.clearColor().set()
            AppKit.NSBezierPath.fillRect_(box)
            AppKit.NSGraphicsContext.currentContext().setCompositingOperation_(
                AppKit.NSCompositingOperationSourceOver
            )
            AppKit.NSColor.whiteColor().set()
            path = AppKit.NSBezierPath.bezierPathWithRect_(box)
            path.setLineWidth_(1.0)
            path.stroke()

        # ── 鼠标 ──
        def mouseDown_(self, event):
            overlay = getattr(self, "_overlay", None)
            if overlay is not None:
                overlay.mouse_down(self.window(), self, event)

        def mouseDragged_(self, event):
            overlay = getattr(self, "_overlay", None)
            if overlay is not None:
                overlay.mouse_dragged(self.window(), self, event)

        def mouseUp_(self, event):
            overlay = getattr(self, "_overlay", None)
            if overlay is not None:
                overlay.mouse_up(self.window(), self, event)

        def keyDown_(self, event):
            # Esc 取消
            if event.keyCode() == 53:
                overlay = getattr(self, "_overlay", None)
                if overlay is not None:
                    overlay.cancel()
                return
            AppKit.NSView.keyDown_(self, event)

    return _SelectionView


_VIEW_CLASS = None


def _selection_view_class():
    global _VIEW_CLASS
    if _VIEW_CLASS is None:
        _VIEW_CLASS = _make_view_class()
    return _VIEW_CLASS


def _install_view_alias():
    """把动态类挂到模块上，供 begin() 使用。"""
    global _SelectionView
    _SelectionView = _selection_view_class()


try:
    _install_view_alias()
except Exception:  # 非 macOS 或没有 AppKit
    _SelectionView = None
