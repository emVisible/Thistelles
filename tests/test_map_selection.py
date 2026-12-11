"""框选层：两个真实的坑，都会表现为「按了快捷键没反应」。

1. **应用没激活**：accessory 应用不 active 时，自己的 NSWindow 收不到鼠标。
   遮罩会出现，但拖不动。
2. **属性遮蔽方法**：`view.overlay = self` 会覆盖同名的 `def overlay`，
   事件回调里再 `self.overlay()` 就抛 "object is not callable"，异常被
   AppKit 吞掉，症状同样是「没反应」。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _have_appkit() -> bool:
    try:
        import AppKit  # noqa: F401

        return True
    except ImportError:
        return False


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SelectionOverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def _overlay(self):
        from thistelles.map import selection

        got = {}
        ov = selection.SelectionOverlay(on_done=lambda r: got.setdefault("rect", r))
        ov.begin()
        self.addCleanup(lambda: [w.orderOut_(None) for w in ov._windows])
        return ov, got

    def test_activate_is_called(self):
        """必须激活应用，否则遮罩拖不动。

        **这条测试有已知盲区**：测试进程本身通常是 active 的，所以把
        `activateIgnoringOtherApps_` 删掉这条仍然会过（实测过）。
        它只能锁住「调用了激活」这个事实，锁不住「不激活真的会失败」。
        后者属于真机验证，没法在 CI 里做。
        """
        from thistelles.map import selection

        called = []
        original = selection._appkit

        def spy():
            AppKit = original()

            class _Spy:
                def __getattr__(self, name):
                    if name == "NSApplication":
                        real = AppKit.NSApplication

                        class _AppProxy:
                            @staticmethod
                            def sharedApplication():
                                app = real.sharedApplication()

                                class _Proxy:
                                    def __getattr__(self, attr):
                                        if attr == "activateIgnoringOtherApps_":
                                            def _rec(v):
                                                called.append(v)
                                                return app.activateIgnoringOtherApps_(v)

                                            return _rec
                                        return getattr(app, attr)

                                return _Proxy()

                        return _AppProxy
                    return getattr(AppKit, name)

            return _Spy()

        got = {}
        selection._appkit = spy
        try:
            ov = selection.SelectionOverlay(on_done=lambda r: got.setdefault("r", r))
            ov.begin()
            for w in ov._windows:
                w.orderOut_(None)
        finally:
            selection._appkit = original
        self.assertTrue(called, "打开框选层时必须激活应用")

    def test_overlay_covers_screen_and_accepts_mouse(self):
        ov, _ = self._overlay()
        self.assertTrue(ov._windows)
        for w in ov._windows:
            self.assertFalse(w.ignoresMouseEvents(), "遮罩不收鼠标就拖不动")
            frame = w.frame()
            # 必须盖住整块屏，否则边缘露出桌面
            self.assertGreater(frame.size.width, 100)
            self.assertGreater(frame.size.height, 100)

    def test_mouse_events_produce_a_rect(self):
        """这是「没反应」的核心回归：事件进来必须能走到回调。"""
        from AppKit import (
            NSEvent,
            NSEventTypeLeftMouseDown,
            NSEventTypeLeftMouseDragged,
            NSEventTypeLeftMouseUp,
            NSMakePoint,
        )

        ov, got = self._overlay()
        win, view = ov._windows[0], ov._views[0]

        def ev(t, x, y):
            return NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                t, NSMakePoint(x, y), 0, 0, win.windowNumber(), None, 0, 1, 1.0
            )

        view.mouseDown_(ev(NSEventTypeLeftMouseDown, 100, 1200))
        view.mouseDragged_(ev(NSEventTypeLeftMouseDragged, 500, 900))
        view.mouseUp_(ev(NSEventTypeLeftMouseUp, 500, 900))

        rect = got.get("rect")
        self.assertIsNotNone(rect, "鼠标事件没有走到回调（遮罩拖不动的老 bug）")
        x, y, w, h = rect
        self.assertGreater(w, 0)
        self.assertGreater(h, 0)

    def test_tiny_drag_cancels(self):
        from AppKit import (
            NSEvent,
            NSEventTypeLeftMouseDown,
            NSEventTypeLeftMouseUp,
            NSMakePoint,
        )

        ov, got = self._overlay()
        win, view = ov._windows[0], ov._views[0]

        def ev(t, x, y):
            return NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                t, NSMakePoint(x, y), 0, 0, win.windowNumber(), None, 0, 1, 1.0
            )

        view.mouseDown_(ev(NSEventTypeLeftMouseDown, 100, 1000))
        view.mouseUp_(ev(NSEventTypeLeftMouseUp, 102, 1002))
        self.assertIsNone(got.get("rect"), "误触应当视为取消")

    def test_windows_closed_after_done(self):
        ov, _ = self._overlay()
        ov.cancel()
        self.assertEqual(ov._windows, [])
    def test_esc_cancels(self):
        """按 Esc 必须能退出。曾经退不出——view 不是 firstResponder。"""
        from AppKit import (
            NSEvent,
            NSEventTypeKeyDown,
            NSMakePoint,
        )

        ov, got = self._overlay()
        win, view = ov._windows[0], ov._views[0]
        self.assertIs(win.firstResponder(), view, "view 必须是 firstResponder，否则收不到键盘")

        ev = NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            NSEventTypeKeyDown, NSMakePoint(0, 0), 0, 0,
            win.windowNumber(), None, "\x1b", "\x1b", False, 53
        )
        self.assertTrue(view.performKeyEquivalent_(ev), "Esc 必须被处理")
        self.assertEqual(ov._windows, [], "Esc 后遮罩应当关闭")
        self.assertIsNone(got.get("rect"), "Esc 是取消，不该产生选区")

    def test_screen_is_frozen(self):
        """框选时底图要凝固。否则拖动时底下的视频还在动。

        ScreenCaptureKit 同进程首次调用必然返回 None（管线冷启动），
        所以 _freeze_screen 必须重试一次——这条锁住那个重试。
        """
        ov, _ = self._overlay()
        self.assertIsNotNone(ov._frozen, "必须有冻结底图（内部已重试过）")
        size = ov._frozen.size()
        self.assertGreater(size.width, 100)
        self.assertGreater(size.height, 100)



@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class PinTest(unittest.TestCase):
    """贴图：拖动会累积误差、缩放会变形，都值得锁住。"""

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def _png(self):
        # 生成 40x30 的纯色 PNG，避免依赖外部文件
        import Quartz
        from Foundation import NSMutableData

        space = Quartz.CGColorSpaceCreateDeviceRGB()
        ctx = Quartz.CGBitmapContextCreate(None, 40, 30, 8, 0, space, 2)
        Quartz.CGContextSetRGBFillColor(ctx, 1, 0, 0, 1)
        Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, 40, 30))
        img = Quartz.CGBitmapContextCreateImage(ctx)
        data = NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        Quartz.CGImageDestinationAddImage(dest, img, None)
        Quartz.CGImageDestinationFinalize(dest)
        return bytes(data)

    def test_show_creates_a_floating_window(self):
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        self.assertIsNotNone(p.window)
        self.assertGreater(p.window.frame().size.width, 0)

    def test_close_marks_closed(self):
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        p.show()
        p.close()
        self.assertTrue(p.closed)
        self.assertIsNone(p.window)


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class PinBehavior(unittest.TestCase):
    """贴图的三条硬要求：置顶、能复制、停在原位置。"""

    @classmethod
    def setUpClass(cls):
        from AppKit import NSApplication

        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def _png(self, w=40, h=30):
        import Quartz
        from Foundation import NSMutableData

        space = Quartz.CGColorSpaceCreateDeviceRGB()
        ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, 0, space, 2)
        Quartz.CGContextSetRGBFillColor(ctx, 1, 0, 0, 1)
        Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, w, h))
        img = Quartz.CGBitmapContextCreateImage(ctx)
        data = NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        Quartz.CGImageDestinationAddImage(dest, img, None)
        Quartz.CGImageDestinationFinalize(dest)
        return bytes(data)

    def test_pinned_above_normal_windows(self):
        """置顶：层级必须是 status window（25），不是普通 floating（3）。

        floating 会被全屏应用和部分面板盖住；「截图后一直看着它」需要更高层。
        """
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        self.assertEqual(p.window.level(), pin.PIN_LEVEL)
        self.assertGreaterEqual(pin.PIN_LEVEL, 25)

    def test_stays_at_selection_position(self):
        """停在原位置：框选矩形 → AppKit 左下坐标的换算必须正确。

        这是最容易错的一处：换算错就上下翻转到屏幕另一半。
        """
        from AppKit import NSScreen
        from thistelles.map import pin

        screen_h = NSScreen.mainScreen().frame().size.height
        rect = (300.0, 200.0, 200.0, 150.0)  # 左上原点
        p = pin.PinnedImage(self._png(), rect=rect)
        x, y = p._window_origin((200, 150))
        self.assertAlmostEqual(x, 300.0, places=1)
        self.assertAlmostEqual(y, screen_h - 350.0, places=1)

    def test_copy_puts_png_on_clipboard(self):
        from AppKit import NSPasteboard, NSPasteboardTypePNG
        from thistelles.map import pin

        png = self._png()
        self.assertTrue(pin.copy_png_to_clipboard(png))
        board = NSPasteboard.generalPasteboard()
        self.assertIn(NSPasteboardTypePNG, board.types())
        data = board.dataForType_(NSPasteboardTypePNG)
        self.assertEqual(len(bytes(data)), len(png))

    def test_click_copies(self):
        """单击贴图 = 复制。不用 ⌘C，因为贴图常常连着复制好几张。"""
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        self.assertTrue(p.copy_to_clipboard())


    def test_right_click_copies_then_closes_with_animation(self):
        """右键 = 复制 + 带过渡删除。

        不能瞬间消失：人要看得出「这张被拿走了」；也不能复制失败还删。
        """
        from AppKit import NSPasteboard, NSPasteboardTypePNG
        from Foundation import NSDate, NSRunLoop
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        view = p.window.contentView()
        view.rightMouseDown_(None)

        board = NSPasteboard.generalPasteboard()
        self.assertIn(NSPasteboardTypePNG, board.types(), "右键必须先复制")
        self.assertTrue(p._closing, "删除要经过动画，不是瞬间 orderOut")
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(0.5)
        )
        self.assertTrue(p.closed)
        self.assertIsNone(p.window)

    def test_right_click_keeps_pin_when_copy_fails(self):
        """剪贴板写失败时保留贴图——不能让人以为复制成功。"""
        from Foundation import NSDate, NSRunLoop
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        original = pin.copy_png_to_clipboard
        pin.copy_png_to_clipboard = lambda _png: False
        self.addCleanup(lambda: setattr(pin, "copy_png_to_clipboard", original))

        p.window.contentView().rightMouseDown_(None)
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(0.1)
        )
        self.assertFalse(p._closing)
        self.assertFalse(p.closed)

    def test_pin_window_can_become_key(self):
        """看得到图但点不动 = 窗口不能成 key。Borderless 默认就是 False。"""
        from thistelles.map import pin

        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        self.assertTrue(p.window.canBecomeKeyWindow(), "贴图必须能接收点击")
        self.assertTrue(p.window.canBecomeMainWindow())

    def test_pin_level_above_normal_apps(self):
        # 25（status window）实测会被全屏应用盖住；999 才压得住绝大多数窗口
        from thistelles.map import pin

        self.assertGreaterEqual(pin.PIN_LEVEL, 25)
        p = pin.PinnedImage(self._png())
        self.assertTrue(p.show())
        self.addCleanup(p.close)
        self.assertEqual(p.window.level(), pin.PIN_LEVEL)


@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class CaptureSharpness(unittest.TestCase):
    """Retina 屏上「点」和「像素」是两回事，混了图就发虚。"""

    def test_quality_scale(self):
        from thistelles.map import capture

        self.assertEqual(capture.quality_scale("point"), 1.0)
        self.assertEqual(capture.quality_scale("half"), 0.5)
        # screen 跟随屏幕倍率，本机 Retina 是 2
        self.assertGreaterEqual(capture.quality_scale("screen"), 1.0)

    def test_pixel_size_multiplies_by_scale(self):
        from thistelles.map import capture
        from thistelles.map.runtime import WindowInfo

        w = WindowInfo(pid=1, app="x", title="", x=0, y=0, width=1000, height=600)
        self.assertEqual(capture._pixel_size(w, 1.0), (1000, 600))
        self.assertEqual(capture._pixel_size(w, 2.0), (2000, 1200))
        self.assertEqual(capture._pixel_size(w, 0.5), (500, 300))



@unittest.skipUnless(_have_appkit(), "需要 AppKit")
class SelectionWindowKey(unittest.TestCase):
    """截图遮罩必须能接住 Esc。

    无边框 NSWindow 默认 canBecomeKey=False；只 makeFirstResponder 不够，
    Esc 会留给原来的前台应用，表现就是「按了没反应」。
    """

    @classmethod
    def setUpClass(cls):
        from thistelles.testing import init_test_app
        cls.app = init_test_app()

    def test_borderless_window_can_become_key(self):
        from AppKit import NSBackingStoreBuffered, NSMakeRect
        from thistelles.map import selection

        cls = selection._selection_window_class()
        win = cls.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 10, 10), 0, NSBackingStoreBuffered, False
        )
        self.assertTrue(win.canBecomeKeyWindow())
        self.assertTrue(win.canBecomeMainWindow())
