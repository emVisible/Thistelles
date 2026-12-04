"""Vision 通道：把截图变成「行」，这是 Map 的泛化地基。

为什么它必须独立可用：实测 Warp 的 AX 树只有 7 个节点（canvas 自绘，
连 AXManualAccessibility 都返回 -25205 不支持），而同一窗口的 OCR 能读出
120 个文本块、重建 33 行。任何依赖 AX 的方案在这种应用上完全失明。

实测成本（本机 1600×900，macOS 26.6.1）：
- accurate 中英：329 ms
- accurate 仅英文：135 ms
- fast 中英：15 ms，但只有 8 块高置信（不足以读正文）
- 局部 OCR（中间 1/4）：72 ms —— 按区域 OCR 是最大的优化
- 缩放 50% 再 OCR：415 ms 且只剩 1 块 —— 缩小反而更差，不要缩

本模块只做「像素 → 行」，不碰坐标系换算（那是 coords.py 的事），
也不决定区域怎么切（那是 region.py 的事）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Sequence

# 行聚簇阈值：归一化坐标，两块文字的 y 差小于它就算同一行。
# 0.015 是在 900px 高的截图上约 13px，实测能把 Warp 的 120 块压到 33 行。
ROW_TOLERANCE = 0.015

# 低于这个置信度的文本块直接丢。实测 fast 档大量 0.5 置信的噪声
# （"15P_ IPIKM16Pm.W)S*2"），留着只会污染行。
MIN_CONFIDENCE = 0.4

ZH = "zh-Hans"
EN = "en-US"


@dataclass(frozen=True)
class TextBlock:
    """一个 OCR 文本块。坐标是归一化的（0..1，左下原点，与 Vision 一致）。"""

    text: str
    x: float
    y: float
    width: float
    height: float
    confidence: float


@dataclass
class Row:
    """同一视觉行上的若干文本块，按 x 从左到右。"""

    blocks: list[TextBlock] = field(default_factory=list)

    @property
    def y(self) -> float:
        return min(b.y for b in self.blocks)

    @property
    def text(self) -> str:
        """
        行文本。同一行里的多个块用 ` ¦ ` 连接——保留「它们在视觉上是同一行」
        这个事实，AI 据此判断「这是同一句话被切开」还是「这是两栏」。
        """
        parts = [b.text.strip() for b in sorted(self.blocks, key=lambda b: b.x)]
        return " ¦ ".join(p for p in parts if p)


@dataclass
class VisionResult:
    rows: list[Row]
    block_count: int
    elapsed_ms: float
    level: str
    languages: Sequence[str]

    @property
    def row_count(self) -> int:
        return len(self.rows)


def languages_for(text_hint: str | None = None) -> list[str]:
    """选识别语种。

    实测「仅英文」比「中英」快得多（135 ms vs 329 ms），所以当调用方
    明确知道是英文界面时，少给一种语言是实打实的收益。
    """
    if text_hint == "en":
        return [EN]
    return [ZH, EN]


def level_for(mode: str) -> str:
    """把外部档位映射到 Vision 的识别级别。"""
    return "fast" if mode == "fast" else "accurate"


def _require_vision() -> Any:
    try:
        import Vision  # type: ignore
    except ImportError as exc:  # 非 macOS 或没装 pyobjc
        raise RuntimeError("Vision 不可用：需要 macOS + pyobjc-framework-Vision") from exc
    return Vision


def blocks_from_observations(observations: Sequence[Any], min_confidence: float = MIN_CONFIDENCE) -> list[TextBlock]:
    """把 VNRecognizedTextObservation 转成 TextBlock，丢掉低置信与空文本。

    单独拆出来是为了能在没有 Vision 的环境里测（用假对象）。
    """
    out: list[TextBlock] = []
    for obs in observations:
        candidates = obs.topCandidates_(1)
        if not candidates:
            continue
        best = candidates[0]
        conf = float(best.confidence())
        if conf < min_confidence:
            continue
        text = str(best.string()).strip()
        if not text:
            continue
        box = obs.boundingBox()
        origin, size = box.origin, box.size
        out.append(
            TextBlock(
                text=text,
                x=float(origin.x),
                y=float(origin.y),
                width=float(size.width),
                height=float(size.height),
                confidence=conf,
            )
        )
    return out


def group_rows(blocks: Sequence[TextBlock], tolerance: float = ROW_TOLERANCE) -> list[Row]:
    """按 y 把文本块聚成行，行内按 x 排序。

    Vision 的 boundingBox 是左下原点，所以 y 越大越靠上。这里按 y 从大到小
    排，保证输出的行序是从上到下（与人的阅读顺序一致）。
    """
    if not blocks:
        return []
    ordered = sorted(blocks, key=lambda b: -b.y)
    rows: list[Row] = []
    for block in ordered:
        if rows and abs(rows[-1].y - block.y) <= tolerance:
            rows[-1].blocks.append(block)
        else:
            rows.append(Row(blocks=[block]))
    for row in rows:
        row.blocks.sort(key=lambda b: b.x)
    return rows


def ocr(
    image: Any,
    *,
    mode: str = "full",
    text_hint: str | None = None,
    min_confidence: float = MIN_CONFIDENCE,
    tolerance: float = ROW_TOLERANCE,
) -> VisionResult:
    """对一张 CGImage 做 OCR 并聚成行。

    image 是 CGImage（ScreenCaptureKit 的产物）。
    mode: "full" → accurate；"fast" → fast（只够给区域与短标签）。
    text_hint: "en" 时只识别英文，实测快一倍多。
    """
    Vision = _require_vision()
    langs = languages_for(text_hint)
    level = level_for(mode)

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(
        Vision.VNRequestTextRecognitionLevelAccurate
        if level == "accurate"
        else Vision.VNRequestTextRecognitionLevelFast
    )
    request.setRecognitionLanguages_(langs)
    request.setUsesLanguageCorrection_(False)
    # 太小的字读不准，且会制造噪声。0.008 是实测能保留正文、丢掉像素噪点的值。
    request.setMinimumTextHeight_(0.008)

    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, {})
    start = time.perf_counter()
    handler.performRequests_error_([request], None)
    elapsed_ms = (time.perf_counter() - start) * 1000

    observations = list(request.results() or [])
    blocks = blocks_from_observations(observations, min_confidence)
    return VisionResult(
        rows=group_rows(blocks, tolerance),
        block_count=len(blocks),
        elapsed_ms=elapsed_ms,
        level=level,
        languages=langs,
    )
