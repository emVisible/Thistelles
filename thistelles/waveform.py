import objc
from AppKit import (
    NSAnimationContext,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSFont,
    NSEvent,
    NSRectFill,
    NSScreen,
    NSView,
    NSWindow,
    NSWindowStyleMaskBorderless,
)
from Foundation import NSAttributedString

from . import motion


THORN_COUNT = 32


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


class _ThornView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(_ThornView, self).initWithFrame_(frame)
        if self:
            self.amplitudes = [0.0] * THORN_COUNT
            self._smoothed = 0.0
            self.elapsed_text = ""
            # 浮层要清成透明；嵌在输入面板里时不能清，否则会把卡片挖空。
            self.clears = True
        return self

    def _thorn_path_at(self, cx, baseline, half_w, height, lean):
        path = NSBezierPath.alloc().init()

        path.moveToPoint_((cx - half_w * 0.7, baseline))

        path.curveToPoint_controlPoint1_controlPoint2_(
            (cx + lean * 0.3, baseline + height),
            (cx - half_w * 1.5, baseline + height * 0.3),
            (cx - half_w * 0.4, baseline + height * 0.6),
        )

        path.lineToPoint_((cx + lean * 0.3, baseline + height * 0.98))

        path.curveToPoint_controlPoint1_controlPoint2_(
            (cx + half_w * 0.7, baseline),
            (cx + half_w * 0.4, baseline + height * 0.6),
            (cx + half_w * 1.5, baseline + height * 0.3),
        )

        path.closePath()
        return path

    def drawRect_(self, rect):
        if self.clears:
            NSColor.clearColor().set()
            NSRectFill(self.bounds())

        w = self.bounds().size.width
        h = self.bounds().size.height
        seg = w / THORN_COUNT
        baseline = h * 0.6

        for i, amp in enumerate(self.amplitudes):
            cx = i * seg + seg / 2
            peak = amp * h * 0.55
            if peak < 0.5:
                continue

            lean = seg * 0.25 * (1 if i % 2 == 0 else -1)

            glow_path = self._thorn_path_at(cx, baseline, seg * 0.7, peak * 1.6, lean)
            glow_alpha = 0.04 * amp
            if glow_alpha > 0.01:
                NSColor.colorWithCalibratedWhite_alpha_(1.0, glow_alpha).set()
                glow_path.fill()

            thorn_path = self._thorn_path_at(cx, baseline, seg * 0.45, peak, lean)
            alpha = 0.15 + 0.85 * amp
            NSColor.colorWithCalibratedWhite_alpha_(1.0, alpha).set()
            thorn_path.fill()

        vine = NSBezierPath.alloc().init()
        vine.moveToPoint_((0, baseline))
        for i in range(THORN_COUNT):
            cx = i * seg + seg / 2
            vine.curveToPoint_controlPoint1_controlPoint2_(
                (cx + seg / 2, baseline),
                (cx + seg * 0.25, baseline + self.amplitudes[i] * h * 0.04),
                (cx + seg * 0.25, baseline + self.amplitudes[i] * h * 0.04),
            )
        vine.lineToPoint_((w, baseline))
        quiet = max(self.amplitudes) < 0.04
        vine.setLineWidth_(1.2)
        NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.12 if quiet else 0.25).set()
        vine.stroke()

        if not quiet:
            vine_glow = vine.copy()
            vine_glow.setLineWidth_(4)
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.05).set()
            vine_glow.stroke()

        if self.elapsed_text:
            attrs = {
                "NSFont": NSFont.monospacedDigitSystemFontOfSize_weight_(11.0, 0.5),
                "NSColor": NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.8),
            }
            text = NSAttributedString.alloc().initWithString_attributes_(
                self.elapsed_text, attrs
            )
            size = text.size()
            text.drawAtPoint_((w - size.width - 10, baseline + 4))


def drive(view, amplitude: float, elapsed_text: str = ""):
    """把振幅推进一根荆棘藤。桌面浮层和输入面板共用。"""
    if view is None:
        return
    view._smoothed = view._smoothed * 0.6 + min(float(amplitude), 1.0) * 0.4
    view.amplitudes = view.amplitudes[1:] + [view._smoothed]
    view.elapsed_text = elapsed_text
    view.setNeedsDisplay_(True)


class WaveformOverlay:
    def __init__(self, config: dict | None = None):
        self._config = config or {}
        self._view = None
        self._window = None
        # 正在淡出的窗口。立刻从 _window 摘掉，show() 可以直接顶掉它。
        self._fading = None
        self._gen = 0

    def show(self):
        if self._window is not None:
            return
        # 上一次淡出还没结束就又要出现：直接顶掉，旧窗口立刻收起。
        old = self._fading
        self._fading = None
        if old is not None:
            old.orderOut_(None)
        screen = self._screen_under_mouse() or NSScreen.mainScreen().frame()
        if screen is None:
            return

        w = self._config.get("waveform_width", 280)
        h = self._config.get("waveform_height", 36)
        y_pos = self._config.get("waveform_y", "bottom")

        if y_pos == "bottom":
            y = 48
        elif y_pos == "top":
            y = screen.size.height - h - 48
        else:
            y = int(y_pos)

        x = (screen.size.width - w) / 2

        self._window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((x, y), (w, h)),
            NSWindowStyleMaskBorderless,
            NSBackingStoreBuffered,
            False,
        )
        self._window.setOpaque_(False)
        self._window.setBackgroundColor_(NSColor.clearColor())
        self._window.setLevel_(1000)
        self._window.setIgnoresMouseEvents_(True)

        self._view = _ThornView.alloc().initWithFrame_(((0, 0), (w, h)))
        self._window.setContentView_(self._view)

        self._gen = motion.next_generation(self._gen)
        win = self._window
        win.setAlphaValue_(0)
        win.orderFrontRegardless()
        _begin_anim(motion.WAVE_SHOW)
        win.animator().setAlphaValue_(1)
        NSAnimationContext.endGrouping()

    @staticmethod
    def _screen_under_mouse():
        """多显示器下跟随鼠标所在屏幕；失败回退主屏。"""
        try:
            mouse = NSEvent.mouseLocation()
            for scr in NSScreen.screens():
                f = scr.frame()
                if (
                    f.origin.x <= mouse.x <= f.origin.x + f.size.width
                    and f.origin.y <= mouse.y <= f.origin.y + f.size.height
                ):
                    return f
        except Exception:
            pass
        return None

    def update(self, amplitude: float, elapsed_text: str = ""):
        drive(self._view, amplitude, elapsed_text)

    def _fade_out(self):
        """0.14s ease-out 收到 0；立刻拆掉引用，振幅刷新打不到正在消失的窗口。"""
        win = self._window
        self._window = None
        self._view = None
        if win is None:
            return
        self._fading = win
        self._gen = motion.next_generation(self._gen)
        gen = self._gen

        def on_finish():
            # 期间又被顶掉/重新打开：不许收尾，更不能藏掉新窗口。
            if not motion.completion_may_settle(
                gen, self._gen, False, self._window is not None
            ):
                return
            if self._fading is win:
                self._fading = None
            win.orderOut_(None)

        _begin_anim(motion.WAVE_HIDE, on_finish)
        win.animator().setAlphaValue_(0)
        NSAnimationContext.endGrouping()

    def dismiss(self):
        """面板接管这根藤时也走同样的短淡出，不再硬切。"""
        self._fade_out()

    def hide(self):
        self._fade_out()
