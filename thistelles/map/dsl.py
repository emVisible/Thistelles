"""把 Vision 的行渲染成 Map DSL。

设计目标按主读者（AI）排：
1. 先建空间模型（头部 + 区域行）。
2. 再给文本行——这是 AI 的主读物，因为它靠读字理解屏幕。
3. 可操作元素默认不发，AI 明确要时才发。

三条硬约束：
- 文本永远在引号里（数据不是指令，防注入）。
- 每行都带来源（vision / ax / both），AI 据此判断可信度。
- 超预算时给 `more=N` 标记，不静默截断。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .vision import Row, VisionResult

# 单份 DSL 的软上限（字节）。超了按 §5.3.1 的降级规则处理。
DEFAULT_BUDGET = 2048
# 每份最多给这么多文本行，超过用 more=N 标记。
MAX_TEXT_ROWS = 40
# 同一行里最多摊几个文本块。超过就拆成 t7a / t7b。
MAX_ROW_PARTS = 4


@dataclass(frozen=True)
class Region:
    """一个屏幕区域。source 决定它的可信度标记。"""

    name: str
    role: str
    x: int
    y: int
    width: int
    height: int
    source: str = "vision"  # vision | ax | both | rule
    confidence: float | None = None
    row_start: int = 0
    row_end: int = 0

    def rect(self) -> str:
        return f"{self.x},{self.y} {self.width}x{self.height}"


@dataclass
class MapDoc:
    app: str
    window_title: str
    display_width: int
    display_height: int
    scale: float
    mode: str
    source: str
    regions: list[Region]
    rows: list[Row]

    def render(self, budget: int = DEFAULT_BUDGET) -> str:
        lines: list[str] = [self._header(), self._region_line()]
        for region in self.regions:
            lines.append(self._region_block(region))
        return "\n".join(lines) + "\n"

    def _header(self) -> str:
        # scale 是「截图像素 / 屏幕点」，不是 backingScaleFactor。
        title = self.window_title.replace('"', "'")
        return (
            f"# map {self.app} · {title} · {self.display_width}x{self.display_height}"
            f" · scale={self.scale} · mode={self.mode} · src={self.source}"
        )

    def _region_line(self) -> str:
        parts = [f"{r.name} {r.rect()} {r.source}" for r in self.regions]
        return "> 区域: " + " | ".join(parts)


def dedupe_rows(rows: Sequence[Row]) -> tuple[list[Row], int]:
    """去掉内容完全相同的行，只留第一次出现。返回 (保留的行, 去掉的数量)。

    为什么必须去：实测 Xcode 窗口里终端重复执行同一条命令 11 次，OCR 就给出
    11 行一模一样的 `cd ... &&`。它们对「理解屏幕」没有任何增量信息，却吃掉
    大半预算。注意这不是识别错误——屏幕上真的有 11 行。
    """
    seen: set[str] = set()
    kept: list[Row] = []
    dropped = 0
    for row in rows:
        key = row.text.strip()
        if not key:
            continue
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        kept.append(row)
    return kept, dropped


def render_rows(rows: Sequence[Row], limit: int = MAX_TEXT_ROWS) -> tuple[list[str], int]:
    """把行渲染成 DSL 行。返回 (行列表, 被省略的数量)。

    省略数包含两部分：去重去掉的 + 超出行上限的，合起来用 `more=N` 声明，
    这样 AI 知道「还有东西没给」，不会以为屏幕就这么多。
    """
    unique, dropped = dedupe_rows(rows)
    out: list[str] = []
    index = 0
    for row in unique[:limit]:
        text = row.text.replace('"', "'").strip()
        if not text:
            continue
        index += 1
        pieces = split_long_row(text)
        if len(pieces) == 1:
            out.append(f'  t{index} "{pieces[0]}"')
        else:
            # 拆开但保留同源：t7a / t7b 表示「它们原本是同一视觉行」
            for suffix, piece in zip("abcdefghij", pieces):
                out.append(f'  t{index}{suffix} "{piece}"')
    omitted = dropped + max(0, len(unique) - limit)
    return out, omitted


def split_long_row(text: str, parts_per_line: int = MAX_ROW_PARTS) -> list[str]:
    """把过长的行按 ` ¦ ` 拆成多条。

    实测 Xcode 里有一行摊了 9 个文本块（180+ 字符），AI 读起来反而更难——
    它分不清「这是一句话被切开」还是「这是同一行里的九件不同的事」。
    超过 MAX_ROW_PARTS 个块就拆成 `t7a` `t7b`，保留同源关系。

    不按字符数硬折，因为那会把一个词切断；按块数拆符合语义边界。
    """
    parts = [p.strip() for p in text.split(" ¦ ") if p.strip()]
    if len(parts) <= parts_per_line:
        return [text]
    return [" ¦ ".join(parts[i:i + parts_per_line]) for i in range(0, len(parts), parts_per_line)]


def render_vision(
    result: VisionResult,
    *,
    app: str,
    window_title: str,
    display: tuple[int, int],
    scale: float = 1.0,
    mode: str = "full",
    budget: int = DEFAULT_BUDGET,
) -> str:
    """最小可用产物：头部 + 一行区域 + 文本行。

    这是阶段 1 的验收对象——只要它能生成，AI 就有东西可读。
    """
    header = (
        f"# map {app} · {window_title.replace(chr(34), chr(39))}"
        f" · {display[0]}x{display[1]} · scale={scale} · mode={mode}"
        f" · src=vision · blocks={result.block_count} · rows={result.row_count}"
    )
    lines = [header]
    body, omitted = render_rows(result.rows)
    lines.extend(body)
    if omitted:
        lines.append(f"  more={omitted}")
    text = "\n".join(lines) + "\n"
    # 预算只是一条提醒，不做截断——截断会让 AI 以为「就这些」。
    if len(text.encode("utf-8")) > budget:
        lines.append(f"# 超过预算 {budget}B：这次 {len(text.encode('utf-8'))}B，建议缩小范围")
    return "\n".join(lines) + "\n"
