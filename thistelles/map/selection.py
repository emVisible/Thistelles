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
        """开始框选。

        两步，顺序不能换：

        1. **先抓一张全屏图当底**——这样框选时看到的是凝固的那一瞬，
           而不是活的桌面。少了这步，用户拖动时底下的视频/动画还在动，
           既看不清边界，也让「我截的是这一帧」变得不成立。
        2. 再把这张图铺满全屏当背景，上面盖半透明遮罩。

        抓图失败时退回纯遮罩（仍可框选，只是背景是活的）。
        """
        AppKit = _appkit()
        self._frozen = self._freeze_screen()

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
        window_cls = _selection_window_class()
        for screen in screens:
            win = window_cls.alloc().initWithContentRect_styleMask_backing_defer_(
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
            # 无边框 NSWindow 默认 canBecomeKey=False；不显式成为 key，
            # Esc 会留给原来的前台应用，遮罩看得见却退不出去。
            win.makeKeyAndOrderFront_(None)
            # 必须让 view 成为第一响应者，否则 keyDown_ 收不到——
            # 这就是「按 Esc 退不出去」的根因：遮罩看得见，但键盘事件
            # 全被传给了原来的前台应用。
            win.makeFirstResponder_(view)
            self._windows.append(win)
            self._views.append(view)
        # 让所有屏都重画一次，避免第一帧是黑的
        for view in self._views:
            view.setNeedsDisplay_(True)

    def _freeze_screen(self):
        """抓一张全屏截图作为冻结底图。失败返回 None。

        **必须重试一次**：实测 ScreenCaptureKit 在同一进程里第一次调用必然
        返回 None（管线冷启动），第二次才拿到图。这不是偶发失败，
        是稳定行为——不重试就等于「画面永远不凝固」。
        """
        image = self._grab_once()
        if image is not None:
            return image
        logger.debug("selection: 冻结第一次失败，重试")
        return self._grab_once()

    def _grab_once(self):
        try:
            from . import capture

            content = capture._shareable_sync()
            if content is None:
                return None
            import ScreenCaptureKit  # type: ignore

            displays = list(content.displays())
            if not displays:
                return None
            display = displays[0]
            filter_ = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(
                display, []
            )
            cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
            cfg.setWidth_(int(display.width()))
            cfg.setHeight_(int(display.height()))
            sem, wait = capture._wait(3.0)
            lib = capture._dispatch()
            box = {}

            def on_image(image, error):
                box["image"] = image
                box["error"] = error
                lib.dispatch_semaphore_signal(sem)

            ScreenCaptureKit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
                filter_, cfg, on_image
            )
            if not wait():
                return None
            image = box.get("image")
            if image is None:
                return None
            from AppKit import NSImage
            from Foundation import NSData

            png = capture._png_bytes(image)
            if png is None:
                return None
            data = NSData.dataWithBytes_length_(png, len(png))
            return NSImage.alloc().initWithData_(data)
        except Exception:
            logger.debug("selection: 冻结底图失败", exc_info=True)
            return None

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


def overlay_has_frozen(overlay) -> bool:
    if overlay is None:
        return False
    return getattr(overlay, "_frozen", None) is not None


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

        def becomeFirstResponder(self):
            return True

        def isOpaque(self):
            # 有冻结底图时必须声明不透明，否则底图会被按 alpha 混合，画面发灰
            return overlay_has_frozen(getattr(self, "_overlay", None))

        def drawRect_(self, rect):
            overlay = getattr(self, "_overlay", None)
            if overlay is None:
                return
            # 先把冻结的那一帧铺满：这就是「画面凝固」的效果。
            frozen = getattr(overlay, "_frozen", None)
            if frozen is not None:
                frozen.drawInRect_(self.bounds())
            # 再压一层暗色。框选区域会被挖出来，露出下面这帧原色。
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

        def performKeyEquivalent_(self, event):
            """Esc 取消。

            两条路都铺：keyDown_ 在 view 是 firstResponder 时触发，
            performKeyEquivalent_ 在窗口层面拦。实测只靠 keyDown_ 不够——
            焦点偶尔还留在原应用上，Esc 会被那个应用吃掉。
            """
            if int(event.keyCode()) == 53:
                overlay = getattr(self, "_overlay", None)
                if overlay is not None:
                    overlay.cancel()
                return True
            return False

        def keyDown_(self, event):
            if int(event.keyCode()) == 53:
                overlay = getattr(self, "_overlay", None)
                if overlay is not None:
                    overlay.cancel()
                return
            AppKit.NSView.keyDown_(self, event)

    return _SelectionView


_WINDOW_CLASS = None


def _selection_window_class():
    """能成为 key 的无边框窗口。

    NSWindow 的 canBecomeKeyWindow 默认由 styleMask 决定；borderless 时是 False。
    截图遮罩必须在任何焦点状态下接住 Esc，所以子类化并明确返回 True。
    PyObjC 对返回值签名敏感，和 palette.KeyPanel 一样显式声明。
    """
    global _WINDOW_CLASS
    if _WINDOW_CLASS is not None:
        return _WINDOW_CLASS
    import objc
    from AppKit import NSWindow

    class _SelectionWindow(NSWindow):
        def canBecomeKeyWindow(self):
            return True

        def canBecomeMainWindow(self):
            return True

    _SelectionWindow.canBecomeKeyWindow = objc.selector(
        _SelectionWindow.canBecomeKeyWindow, signature=b"B@:"
    )
    _SelectionWindow.canBecomeMainWindow = objc.selector(
        _SelectionWindow.canBecomeMainWindow, signature=b"B@:"
    )
    _WINDOW_CLASS = _SelectionWindow
    return _SelectionWindow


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
