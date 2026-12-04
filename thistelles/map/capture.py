"""采集：拿窗口列表、抓窗口图、跑 Vision。只在 macOS 上可用。

三条实战约束（都来自本机实测）：

1. `CGDisplayCreateImage` 在 macOS 15 已废弃，必须用 ScreenCaptureKit。
   首次截图 140 ms、热路径 40–44 ms，所以不能每次 Map 都重连。
2. `SCContentFilter(desktopIndependentWindow:)` 在**没有完整 AppKit 初始化**的
   进程里会崩（实测 `CGS_REQUIRE_INIT` 断言失败）。所以默认走「全屏抓 + 裁剪」。
3. 没有屏幕录制权限时 `SCShareableContent` 会抛，必须降级而不是崩。

本模块所有函数在失败时返回 None/空，不抛给调用方——Map 的主产物是 DSL，
采集失败只该让状态行变一句话。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Sequence

from .runtime import WindowInfo

logger = logging.getLogger(__name__)


def _quartz() -> Any:
    import Quartz  # type: ignore
    return Quartz


def list_windows() -> list[WindowInfo]:
    """列出屏幕上的窗口。只读，不需要屏幕录制权限。

    实测：`CGWindowListCopyWindowInfo` 在无权限时也能拿到窗口的几何信息，
    只有 `kCGWindowName`（标题）可能为空。标题为空不影响选窗口。
    """
    try:
        Quartz = _quartz()
    except ImportError:
        return []
    try:
        options = (
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements
        )
        raw = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
    except Exception:
        logger.debug("capture: window list failed", exc_info=True)
        return []
    out: list[WindowInfo] = []
    for w in raw or []:
        try:
            bounds = w.get("kCGWindowBounds") or {}
            out.append(
                WindowInfo(
                    pid=int(w.get("kCGWindowOwnerPID", -1)),
                    app=str(w.get("kCGWindowOwnerName") or ""),
                    title=str(w.get("kCGWindowName") or ""),
                    x=float(bounds.get("X", 0)),
                    y=float(bounds.get("Y", 0)),
                    width=float(bounds.get("Width", 0)),
                    height=float(bounds.get("Height", 0)),
                    layer=int(w.get("kCGWindowLayer", 0)),
                    is_on_screen=bool(w.get("kCGWindowIsOnscreen", False)),
                )
            )
        except (TypeError, ValueError):
            continue
    return out


def mouse_location() -> tuple[float, float] | None:
    """鼠标位置，**左上原点**（与 AX / CGEvent 一致，不需要翻转）。

    取不到时返回 None 而不是 (0,0)——(0,0) 会把「不知道」当成「在左上角」，
    导致选错窗口。
    """
    try:
        Quartz = _quartz()
        event = Quartz.CGEventCreate(None)
        if event is None:
            return None
        loc = Quartz.CGEventGetLocation(event)
        return (float(loc.x), float(loc.y))
    except Exception:
        return None


def has_screen_permission() -> bool:
    """能不能抓屏。

    两层判断，**顺序很重要**：

    1. 先问系统 `CGPreflightScreenCaptureAccess`。它直接读 TCC，不依赖
       ScreenCaptureKit 的 pyobjc 绑定在不在。
    2. 再用一次 SCShareableContent 实测。

    为什么不能只用第 2 层：如果运行环境没装
    `pyobjc-framework-ScreenCaptureKit`，`_shareable_sync` 会静默返回 None，
    于是「依赖缺了」被误报成「用户没授权」——而系统设置里明明勾着，
    人会被指去一个已经勾好的面板来回看。本仓的 memory 里记过同类
    「看起来覆盖了，实际没覆盖」。
    """
    try:
        import Quartz  # type: ignore

        if hasattr(Quartz, "CGPreflightScreenCaptureAccess"):
            if not bool(Quartz.CGPreflightScreenCaptureAccess()):
                return False
    except ImportError:
        pass

    try:
        import ScreenCaptureKit  # type: ignore  # noqa: F401
    except ImportError:
        # 依赖缺失 ≠ 没授权。但 Map 确实用不了，所以对外仍报 False。
        logger.debug("capture: ScreenCaptureKit 未安装，无法抓屏")
        return False

    # 不再额外调一次 _shareable_sync 做实测：它要枚举全部窗口，实测 190 ms，
    # 而 preflight 已经给出答案。真正的失败会在 grab_window 里暴露。
    return True


_DISPATCH = None


def _dispatch() -> Any:
    """libdispatch 的函数。

    PyObjC 不暴露 `dispatch_semaphore_*`（实测 Foundation 里没有），但 dylib 里有，
    所以用 ctypes 直接调。比「靠子线程 + sleep 轮询」可靠，也没有 busy-wait。
    """
    global _DISPATCH
    if _DISPATCH is not None:
        return _DISPATCH
    import ctypes
    import ctypes.util

    path = ctypes.util.find_library("dispatch")
    lib = ctypes.CDLL(path)
    lib.dispatch_semaphore_create.restype = ctypes.c_void_p
    lib.dispatch_semaphore_create.argtypes = [ctypes.c_long]
    lib.dispatch_semaphore_signal.restype = ctypes.c_long
    lib.dispatch_semaphore_signal.argtypes = [ctypes.c_void_p]
    lib.dispatch_semaphore_wait.restype = ctypes.c_long
    lib.dispatch_semaphore_wait.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    _DISPATCH = lib
    return lib


def _wait(seconds: float) -> tuple[Any, Any]:
    """返回 (semaphore, 等待函数)，等待函数返回 True 表示信号到了。

    关键：**必须边等边转 run loop**。实测单纯 `dispatch_semaphore_wait`
    会一直等到超时（返回 49 = EAGAIN），因为 ScreenCaptureKit 的 completion
    是靠主 run loop 派发的。转 run loop 后同一个调用 20 ms 就返回。

    这个坑在本仓的 memory 里记过同类（导航工具没有 run loop），这里复现了一次。
    """
    lib = _dispatch()
    sem = lib.dispatch_semaphore_create(0)
    timeout = int(seconds * 1e9)

    def wait() -> bool:
        try:
            from Foundation import NSDate, NSRunLoop
        except ImportError:
            return lib.dispatch_semaphore_wait(sem, timeout) == 0
        deadline = time.monotonic() + seconds
        step = 0.02
        while lib.dispatch_semaphore_wait(sem, 0) != 0:  # 非阻塞探一下
            if time.monotonic() >= deadline:
                return False
            NSRunLoop.currentRunLoop().runUntilDate_(
                NSDate.dateWithTimeIntervalSinceNow_(step)
            )
        return True

    return sem, wait


def _shareable_sync():
    """同步拿 SCShareableContent。

    ScreenCaptureKit 的 API 是 async，这里用信号量桥接。超时返回 None，
    避免没有权限时界面卡住（没权限时 completion 可能永远不来）。
    """
    try:
        import ScreenCaptureKit  # type: ignore
    except ImportError:
        return None

    sem, wait = _wait(3.0)
    lib = _dispatch()
    box: dict[str, Any] = {}

    def on_done(content, error):
        box["content"] = content
        box["error"] = error
        lib.dispatch_semaphore_signal(sem)

    ScreenCaptureKit.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
        False, True, on_done
    )
    if not wait():
        logger.debug("capture: SCShareableContent 超时（多半是没屏幕录制权限）")
        return None
    return box.get("content")


def grab_window_png(window: WindowInfo, *, timeout_s: float = 3.0) -> bytes | None:
    """只要字节的旧接口。完整度请用 grab_window。"""
    got = grab_window(window, timeout_s=timeout_s)
    return got[0] if got else None


def _screen_scale() -> float:
    """主屏的物理倍率（Retina 通常是 2）。

    拿不到时返回 1，宁可少一层清晰度也不要猜 2 导致图被放大失真。
    """
    try:
        from AppKit import NSScreen

        screen = NSScreen.mainScreen()
        if screen is None:
            return 1.0
        return float(screen.backingScaleFactor() or 1.0)
    except Exception:
        return 1.0


# 清晰度档位。值是相对于屏幕点的倍率：
# screen → 乘 backingScaleFactor（Retina 上 2x）
# point  → 1x
# half   → 0.5x
QUALITY_SCREEN = "screen"
QUALITY_POINT = "point"
QUALITY_HALF = "half"
QUALITIES = (QUALITY_SCREEN, QUALITY_POINT, QUALITY_HALF)


def quality_scale(quality: str) -> float:
    """清晰度档 → 相对屏幕点的倍率。"""
    if quality == QUALITY_POINT:
        return 1.0
    if quality == QUALITY_HALF:
        return 0.5
    return _screen_scale()  # screen


def _pixel_size(window: WindowInfo, scale: float | None = None) -> tuple[int, int]:
    """窗口的点尺寸 → 截图像素尺寸。"""
    s = _screen_scale() if scale is None else scale
    return (max(1, int(round(window.width * s))), max(1, int(round(window.height * s))))


def _match_scwindow(content: Any, window: WindowInfo) -> Any | None:
    """把我们的 WindowInfo 对应到 ScreenCaptureKit 的 SCWindow。

    按「同一应用 + 相同几何」匹配。几何是屏幕点，SCWindow 的 frame 也是点，
    所以不需要换算。
    """
    if content is None:
        return None
    try:
        sc_windows = list(content.windows())
    except Exception:
        return None
    for sw in sc_windows:
        try:
            app = sw.owningApplication()
            name = app.applicationName() if app else None
            if name != window.app:
                continue
            f = sw.frame()
            if (
                abs(f.origin.x - window.x) < 2
                and abs(f.origin.y - window.y) < 2
                and abs(f.size.width - window.width) < 2
                and abs(f.size.height - window.height) < 2
            ):
                return sw
        except Exception:
            continue
    return None


def _grab_independent(window: WindowInfo, content: Any, timeout_s: float,
                      scale: float | None = None) -> tuple[bytes, float] | None:
    """只抓这一个窗口的图层，不受遮挡影响。

    这是**首选**做法。之前用「全屏抓 + 裁剪」，实测被挡住的窗口有 100% 的
    情况截到的是遮挡者的画面——那才是「截不全」的真正原因。
    """
    try:
        import ScreenCaptureKit  # type: ignore
    except ImportError:
        return None
    sw = _match_scwindow(content, window)
    if sw is None:
        return None
    try:
        filter_ = ScreenCaptureKit.SCContentFilter.alloc().initWithDesktopIndependentWindow_(sw)
    except Exception:
        logger.debug("capture: independent filter failed", exc_info=True)
        return None
    cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
    # 关键：width/height 是**像素**，而 window.width 是**点**。
    # Retina 屏 1 点 = 2 像素，直接传点只抓到一半分辨率——贴出来的图发虚。
    # 乘上屏幕的 backingScaleFactor 才是原生像素。
    pixel_w, pixel_h = _pixel_size(window, scale)
    cfg.setWidth_(pixel_w)
    cfg.setHeight_(pixel_h)

    sem, wait = _wait(timeout_s)
    lib = _dispatch()
    box: dict[str, Any] = {}

    def on_image(image, error):
        box["image"] = image
        box["error"] = error
        lib.dispatch_semaphore_signal(sem)

    ScreenCaptureKit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        filter_, cfg, on_image
    )
    if not wait():
        logger.warning("capture: 独立窗口抓图超时")
        return None
    image = box.get("image")
    if image is None:
        logger.debug("capture: 独立窗口抓图失败 %s", box.get("error"))
        return None
    png = _png_bytes(image)
    if png is None:
        return None
    # 独立窗口抓的是窗口本身，不受屏幕边界影响，所以完整度是 1。
    return png, 1.0


def grab_window(window: WindowInfo, *, timeout_s: float = 3.0,
                content: Any | None = None,
                scale: float | None = None) -> tuple[bytes, float] | None:
    """抓一个窗口，返回 (PNG 字节, 完整度 0..1)。

    两段式：
    1. **独立窗口模式**（首选）：只抓这个窗口的图层，被挡住也能拿到完整内容。
    2. **全屏抓 + 裁剪**（退路）：独立模式不可用时。这时被挡住的窗口会截到
       遮挡者，且窗口超出屏幕会缺边——完整度如实返回。
    """
    if content is None:
        content = _shareable_sync()
    if content is None:
        return None

    independent = _grab_independent(window, content, timeout_s, scale)
    if independent is not None:
        return independent

    logger.debug("capture: 独立窗口模式不可用，退回全屏裁剪")
    try:
        import ScreenCaptureKit  # type: ignore
    except ImportError:
        return None
    displays = list(content.displays())
    if not displays:
        return None
    display = displays[0]
    # display.width() 已经是像素（SCDisplay 报的是像素），不需要再乘倍率。
    full_w, full_h = int(display.width()), int(display.height())

    filter_ = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
    cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
    cfg.setWidth_(full_w)
    cfg.setHeight_(full_h)

    sem, wait = _wait(timeout_s)
    lib = _dispatch()
    box: dict[str, Any] = {}

    def on_image(image, error):
        box["image"] = image
        box["error"] = error
        lib.dispatch_semaphore_signal(sem)

    ScreenCaptureKit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(
        filter_, cfg, on_image
    )
    if not wait():
        logger.warning("capture: 抓屏超时")
        return None
    image = box.get("image")
    if image is None:
        logger.warning("capture: 抓屏失败 %s", box.get("error"))
        return None

    ratio = clipped_ratio(window, full_w, full_h)
    cropped = _crop(image, window)
    if cropped is None:
        return None
    png = _png_bytes(cropped)
    if png is None:
        return None
    return png, ratio


def grab_rect(rect: tuple[float, float, float, float], *, timeout_s: float = 3.0) -> tuple[bytes, float] | None:
    """只截屏幕上的这一块（框选用）。

    `rect` 是 `(x, y, w, h)`，屏幕点、左上原点——与框选层给出的坐标一致。

    为什么不复用 `grab_window`：那条路要么抓整个窗口（会多截），要么走
    全屏裁剪。框选要的是「我圈哪儿就截哪儿」，与窗口边界无关。
    """
    content = _shareable_sync()
    if content is None:
        return None
    try:
        import ScreenCaptureKit  # type: ignore
    except ImportError:
        return None
    displays = list(content.displays())
    if not displays:
        return None
    display = displays[0]
    full_w, full_h = int(display.width()), int(display.height())

    filter_ = ScreenCaptureKit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
    cfg = ScreenCaptureKit.SCStreamConfiguration.alloc().init()
    cfg.setWidth_(full_w)
    cfg.setHeight_(full_h)

    sem, wait = _wait(timeout_s)
    lib = _dispatch()
    box: dict[str, Any] = {}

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

    try:
        import Quartz  # type: ignore
    except ImportError:
        return None
    x, y, w, h = rect
    x0 = max(0.0, float(x))
    y0 = max(0.0, float(y))
    x1 = min(float(full_w), float(x) + float(w))
    y1 = min(float(full_h), float(y) + float(h))
    if x1 <= x0 or y1 <= y0:
        return None
    crop = Quartz.CGRectMake(x0, y0, x1 - x0, y1 - y0)
    cropped = Quartz.CGImageCreateWithImageInRect(image, crop)
    if cropped is None:
        return None
    png = _png_bytes(cropped)
    if png is None:
        return None
    ratio = ((x1 - x0) * (y1 - y0)) / max(1.0, float(w) * float(h))
    return png, ratio


def clipped_ratio(window: WindowInfo, full_w: int, full_h: int) -> float:
    """窗口落在屏幕内的比例（0..1）。

    只有**全屏裁剪那条退路**才需要它：窗口可能有一部分在屏幕外（实测
    Finder 右边界 2770 > 屏幕 2560，Clash Verge 左边界 -15），这时裁剪必然
    丢掉一截。独立窗口模式不受此限，完整度恒为 1。
    """
    x0 = max(0.0, float(window.x))
    y0 = max(0.0, float(window.y))
    x1 = min(float(full_w), float(window.x) + float(window.width))
    y1 = min(float(full_h), float(window.y) + float(window.height))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    visible = (x1 - x0) * (y1 - y0)
    total = max(1.0, float(window.width) * float(window.height))
    return visible / total


def _crop(image: Any, window: WindowInfo) -> Any:
    """从全屏图里裁出窗口区域。

    用 `CGImageCreateWithImageInRect`（真正的裁剪），不是
    `CGImageForProposedRect`——后者只是给「按尺寸渲染」的建议，实测返回整张图
    （2560x1440，而窗口只有 920x492）。

    CGImage 的坐标原点在左上，与窗口坐标一致，所以不需要翻转 Y。
    """
    try:
        import Quartz  # type: ignore
    except ImportError:
        return None
    full_w = float(Quartz.CGImageGetWidth(image))
    full_h = float(Quartz.CGImageGetHeight(image))
    x = max(0.0, min(float(window.x), full_w - 1))
    y = max(0.0, min(float(window.y), full_h - 1))
    w = max(1.0, min(float(window.width), full_w - x))
    h = max(1.0, min(float(window.height), full_h - y))
    rect = Quartz.CGRectMake(x, y, w, h)
    try:
        cropped = Quartz.CGImageCreateWithImageInRect(image, rect)
        return cropped if cropped is not None else image
    except Exception:
        logger.debug("capture: crop failed", exc_info=True)
        return image


def _png_bytes(cgimage: Any) -> bytes | None:
    """CGImage → PNG。用原生表示，避免引入 Pillow。"""
    try:
        import Quartz  # type: ignore
        import Foundation  # type: ignore
    except ImportError:
        return None
    try:
        data = Foundation.NSMutableData.data()
        dest = Quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        if dest is None:
            return None
        Quartz.CGImageDestinationAddImage(dest, cgimage, None)
        if not Quartz.CGImageDestinationFinalize(dest):
            return None
        return bytes(data)
    except Exception:
        logger.debug("capture: png encode failed", exc_info=True)
        return None
