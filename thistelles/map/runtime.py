"""Map 的运行时编排：抓窗口 → 两个通道 → 产物。

设计上分两半：
- **纯逻辑**（本文件大部分）：选窗口、决定档位、算状态行文案。不碰 AppKit/SCK，
  所以能在任何环境测。
- **采集与 UI**（`capture.py` / `overlay.py`）：真正调 ScreenCaptureKit 与 Vision，
  只在 macOS 且前台应用里跑。

为什么要这么分：采集那半边在 CI 里跑不起来（需要屏幕录制权限），而「该抓哪个窗口」
「状态行该说什么」这些判断恰恰最容易出错，必须能单测。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

# 两个人的两种用法，不是同一个功能的两个速度档。
#
# 早先把它俩当成「fast / full」两档，是错的：它们要的东西根本不同。
#
#   human：人是自己动手 → 要**框选**（只截我圈的那块）、要**贴图**（钉在屏幕上
#          随时对照）、不用读文字。产物是图片。
#   ai   ：AI 要理解 → 要**整窗**结构、要文本、要稳定引用。产物是 DSL。
#
# 同一个人按快捷键时，默认走 human；被 MCP 调用时走 ai。
MODE_HUMAN = "human"
MODE_AI = "ai"
MODES = (MODE_HUMAN, MODE_AI)

# Vision 识别档位（只影响 ai 模式读多少字），与上面的「模式」是两件事。
VISION_FAST = "fast"
VISION_FULL = "full"


@dataclass(frozen=True)
class WindowInfo:
    """一个候选窗口。坐标是屏幕点（左上原点），与 AX/CGEvent 一致。"""

    pid: int
    app: str
    title: str
    x: float
    y: float
    width: float
    height: float
    layer: int = 0
    # kCGWindowIsOnscreen。隐藏或最小化的窗口为 False——它们仍会出现在
    # 窗口列表里，但用户看不见，不该被选中。
    is_on_screen: bool = True

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class MapOutcome:
    """一次 Map 的结果。字段与状态行一一对应。"""

    ok: bool
    mode: str
    source: str        # vision | both | ax | none
    regions: int = 0
    text_rows: int = 0
    elapsed_ms: int = 0
    reason: str = ""   # 失败原因（内部用）
    dsl: str = ""
    shot_path: str = ""
    # 窗口落在屏幕内的比例。< 1 表示有一部分在屏幕外，截图必然缺一截。
    visible_ratio: float = 1.0

    def status_line(self) -> str:
        """人看的那一行。字段都有含义，不是装饰。"""
        if not self.ok:
            return f"Map · {self.reason}"
        # 两种模式说不同的话：人只关心「图存哪了、多快」，
        # 对他报「0 区 · 0 文本」是噪音——他本来就不读文字。
        if self.mode == MODE_HUMAN:
            line = f"截图 · {self.elapsed_ms}ms"
        else:
            line = (
                f"Map · {self.source} · {self.regions} 区 · "
                f"{self.text_rows} 文本 · {self.elapsed_ms}ms"
            )
        # 缺一截必须说出来，否则人看截图会以为截全了。
        if self.visible_ratio < 0.999:
            line += f" · 仅屏幕内 {int(self.visible_ratio * 100)}%"
        return line


def pick_window(
    windows: Sequence[WindowInfo],
    *,
    self_pid: int,
    mouse: tuple[float, float] | None = None,
) -> WindowInfo | None:
    """选出这次要抓的窗口。

    **`windows` 的顺序就是 z-order**（CGWindowListCopyWindowInfo 的返回值
    前面 = 更靠上）。这是判断「用户此刻在看哪个」的唯一可靠依据。

    规则（按优先级）：
    1. 排除自己（否则截到 Map 自己的浮层）。
    2. 排除隐藏 / 最小化的窗口（`is_on_screen` 为假）。
    3. 排除 layer != 0（菜单栏、Dock、输入法候选框）。
    4. 面积过小的排除（提示条、悬浮球）。
    5. **鼠标下的窗口优先**——人指哪看哪。
    6. 否则取 **z-order 最靠前的**那个。

    第 6 条曾经写成「面积最大」，那是错的：实测开着 Clash Verge 时去截
    Chrome，Clash Verge 的面积更大，于是截到了后台的它。用户不得不先把
    Clash Verge 最小化才能截对。**z-order 才是「前台」的定义，面积不是。**
    """
    candidates = [
        w for w in windows
        if w.pid != self_pid
        and w.layer == 0
        and w.width > 200 and w.height > 150
        and w.is_on_screen
    ]
    if not candidates:
        return None
    if mouse is not None:
        mx, my = mouse
        under = [
            w for w in candidates
            if w.x <= mx <= w.x + w.width and w.y <= my <= w.y + w.height
        ]
        if under:
            # 鼠标下有多个时取 z-order 最前的（列表顺序）= 视觉上最上层
            return under[0]
    return candidates[0]


def resolve_mode(configured: str, invoked_by: str = "human") -> str:
    """裁决这次用哪个模式。

    - 被 AI 调用 → `ai`（要结构，不要框选）
    - 人按键 → 跟随配置；配置非法时回落 `human`

    `human` 是人的默认：框选 + 贴图。它不是「AI 模式的快速版」。
    """
    if invoked_by == "ai":
        return MODE_AI
    return configured if configured in MODES else MODE_HUMAN


def vision_level_for(mode: str, configured: str = VISION_FAST) -> str:
    """这个模式要不要读文字。

    human 模式不读文字：人只要图，OCR 只会让一次按键慢 300–700 ms。
    这是「模式不同」落到成本上的具体差别。
    """
    if mode == MODE_HUMAN:
        return "skip"
    return configured if configured in (VISION_FAST, VISION_FULL) else VISION_FULL


def combine_source(has_vision: bool, has_ax: bool) -> str:
    """双通道来源标记。给 AI 判断可信度用。"""
    if has_vision and has_ax:
        return "both"
    if has_vision:
        return "vision"
    if has_ax:
        return "ax"
    return "none"


def failure_status(reason: str) -> MapOutcome:
    """三种失败，三句不同的话。具体到原因，不说含糊的「出错了」。"""
    return MapOutcome(ok=False, mode=MODE_HUMAN, source="none", reason=reason)


# 失败原因的标准说法。集中在这里，避免各处文案漂移。
REASON_NO_SCREEN_PERMISSION = "需要屏幕录制权限"
REASON_NO_WINDOW = "找不到可读的窗口"
REASON_EMPTY = "这个窗口读不到文本"
