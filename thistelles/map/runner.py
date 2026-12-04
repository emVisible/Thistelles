"""一次完整的 Map：选窗口 → 抓图 → Vision → 区域 → DSL + 落盘。

这是 `main.py` 唯一需要调用的入口。失败一律返回 `MapOutcome` 而不是抛异常，
因为 Map 不该让整个应用因为「这次读不到屏幕」而崩。

顺序上有一处刻意的安排：**先落盘再到 DSL**。截图是用户可见的产物（后续富文本
要用），DSL 是给 AI 的；如果 DSL 生成失败，图还在，人仍能拿到截图。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from .. import paths
from . import cache, capture, dsl, runtime, vision

logger = logging.getLogger(__name__)


def _has_ax_permission() -> bool:
    """复用 inserter 的判定，不重复申请权限。"""
    try:
        from .. import inserter

        return bool(inserter.accessibility_trusted(prompt=False))
    except Exception:
        return False


def _regions_from_rows(rows: list[Any], width: int, height: int) -> list[tuple[str, int, int, int, int]]:
    """把文本行切成区域。

    第一版用的是「按 y 间隔断开」，实测不成立：MangoDisk 窗口 32 行，最大间隔
    只有中位行距的 1.7 倍，全部被归成一个区域。密集文本界面上根本没有
    「明显的空白带」。

    改用**按内容分段**：先按 y 排序，再按「每段最多 N 行」等分。这不是语义
    切分，是「把读到的内容切成可管理的块」，块数上限由 §5.2 的预算决定。

    不做语义命名——区域名用序号，因为猜错的语义名比没有更糟（§6.3）。
    """
    if not rows:
        return []
    ordered = sorted(rows, key=lambda r: r.y)
    total = len(ordered)
    # 目标：3–6 个区域，每段不超过 12 行。
    per_region = max(1, min(12, -(-total // 4)))  # ceil(total/4)，上限 12
    chunks = [ordered[i:i + per_region] for i in range(0, total, per_region)]

    out: list[tuple[str, int, int, int, int]] = []
    for index, chunk in enumerate(chunks[:6]):  # 最多 6 个区域
        top = max(r.y for r in chunk)        # y 越大越靠上
        bottom = min(r.y for r in chunk)
        block_h = max(r.blocks[0].height for r in chunk if r.blocks) if chunk else 0.02
        y_top_px = int((1.0 - top) * height)
        y_bottom_px = int((1.0 - bottom) * height)
        box_h = max(1, y_bottom_px - y_top_px + int(block_h * height))
        out.append((f"r{index}", 0, max(0, y_top_px), width, box_h))
    return out


def run(
    *,
    self_pid: int,
    invoked_by: str = "human",
    configured_mode: str = runtime.MODE_HUMAN,
    vision_level: str = runtime.VISION_FAST,
    cache_max_bytes: int = cache.DEFAULT_MAX_BYTES,
    rect: tuple[float, float, float, float] | None = None,
    app: str | None = None,
    quality: str = "screen",
) -> runtime.MapOutcome:
    """跑一次 Map。

    两种模式的产物根本不同：

    - `human`：**不跑 OCR**，直接给图（用户会拿它去框选、贴图）。
      少一次 300–700 ms 的识别，按键到出图是「抓一张图」的成本。
    - `ai`：整窗 + Vision + DSL。AI 要的是结构，不是像素。

    `rect` 给了就只截那块（框选），不再按窗口抓。
    """
    started = time.perf_counter()

    def elapsed_ms() -> int:
        return int((time.perf_counter() - started) * 1000)

    mode = runtime.resolve_mode(configured_mode, invoked_by)

    if not capture.has_screen_permission():
        return runtime.failure_status(runtime.REASON_NO_SCREEN_PERMISSION)

    # 框选：人已经指明了范围，不再按窗口抓。
    if rect is not None:
        grabbed = capture.grab_rect(rect)
        window = runtime.WindowInfo(
            pid=0, app="selection", title="",
            x=rect[0], y=rect[1], width=rect[2], height=rect[3],
        )
    else:
        windows = capture.list_windows()
        if app:
            # 按名字挑指定的应用。找不到就退回到正常选窗，而不是报错——
            # 名字是模糊的（"Chrome" vs "Google Chrome"），硬失败会很烦。
            wanted = app.strip().lower()
            matched = [w for w in windows if wanted in w.app.lower()]
            window = runtime.pick_window(
                matched, self_pid=self_pid, mouse=None
            ) if matched else None
            if window is None:
                window = runtime.pick_window(
                    windows, self_pid=self_pid, mouse=capture.mouse_location()
                )
        else:
            window = runtime.pick_window(
                windows, self_pid=self_pid, mouse=capture.mouse_location()
            )
        if window is None:
            outcome = runtime.failure_status(runtime.REASON_NO_WINDOW)
            outcome.elapsed_ms = elapsed_ms()
            return outcome
        grabbed = capture.grab_window(
            window, scale=capture.quality_scale(quality)
        )
    if grabbed is None:
        outcome = runtime.failure_status(runtime.REASON_NO_SCREEN_PERMISSION)
        outcome.elapsed_ms = elapsed_ms()
        return outcome

    png, visible_ratio = grabbed

    # 先落盘：图是人可见的产物，先保住它。
    entry = cache.record(
        png,
        app=window.app,
        window_title=window.title,
        width=int(window.width),
        height=int(window.height),
        source="pending",
        kind=mode,
    )
    try:
        cache.prune(cache_max_bytes)
    except Exception:
        logger.debug("map: prune failed", exc_info=True)

    # ── human 模式到此为止 ──
    # 人只要图。跑 OCR 只会让一次按键慢 300–700 ms，而他根本不看文字。
    level = runtime.vision_level_for(mode, vision_level)
    if level == "skip":
        return runtime.MapOutcome(
            ok=True,
            mode=mode,
            source="image",
            regions=0,
            text_rows=0,
            elapsed_ms=elapsed_ms(),
            shot_path=str(entry.path()) if entry else "",
            visible_ratio=visible_ratio,
        )

    # ── ai 模式：读文字、出结构 ──
    # Vision：把 PNG 解回 CGImage 再 OCR（Vision 要 CGImage，不是 bytes）。
    image = _decode_png(png)
    result = None
    if image is not None:
        try:
            result = vision.ocr(image, mode="full" if level == "full" else "fast")
        except Exception:
            logger.warning("map: vision 失败", exc_info=True)

    ax_ok = _has_ax_permission()
    has_text = result is not None and result.row_count > 0
    source = runtime.combine_source(has_text, ax_ok)

    if not has_text:
        outcome = runtime.failure_status(runtime.REASON_EMPTY)
        outcome.elapsed_ms = elapsed_ms()
        outcome.shot_path = str(entry.path()) if entry else ""
        outcome.source = source
        outcome.visible_ratio = visible_ratio
        return outcome

    regions = _regions_from_rows(result.rows, int(window.width), int(window.height))
    text = dsl.render_vision(
        result,
        app=window.app,
        window_title=window.title,
        display=(int(window.width), int(window.height)),
        mode=level,
    )

    outcome = runtime.MapOutcome(
        ok=True,
        mode=mode,
        source=source,
        regions=len(regions),
        text_rows=result.row_count,
        elapsed_ms=elapsed_ms(),
        dsl=text,
        shot_path=str(entry.path()) if entry else "",
        visible_ratio=visible_ratio,
    )

    # 回填索引里的统计，下次列「最近的截图」时能显示读到了多少
    if entry is not None:
        _backfill(entry, regions=len(regions), text_rows=result.row_count, source=source)
    return outcome


def _decode_png(png: bytes) -> Any:
    try:
        import Quartz  # type: ignore
        from Foundation import NSData  # type: ignore
    except ImportError:
        return None
    try:
        data = NSData.dataWithBytes_length_(png, len(png))
        source = Quartz.CGImageSourceCreateWithData(data, None)
        if source is None:
            return None
        return Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    except Exception:
        logger.debug("map: png decode failed", exc_info=True)
        return None


def _backfill(entry: cache.ShotEntry, *, regions: int, text_rows: int, source: str) -> None:
    """把统计写回索引。失败不影响本次结果。"""
    try:
        index = cache.load_index()
        for item in index:
            if item.filename == entry.filename:
                item.regions = regions
                item.text_rows = text_rows
                item.source = source
                break
        cache.save_index(index)
    except Exception:
        logger.debug("map: backfill failed", exc_info=True)
