"""Map 的区域/元素标签：同长、无前缀冲突、左右手交替优先。

为什么要有这一层：Vimium 的原始算法会产生 `j / ja / jb / jc` 这样的标签，
于是 `j` 永远无法单独选中——它总是别人标签的前缀。根因不是排序，是**混用了
不同长度的标签**。

所以本模块的不变式是：**同一批标签必须等长**。
- ≤ 9 个：全部一字符。
- 10..81 个：全部两字符，左右手交替的排前面（打字更快）。
- > 81 个：抛错，调用方必须降维。**不允许三字符**——三字符说明这次给的
  范围太大，该让人先选更小的区域。
"""

from __future__ import annotations

HOME_ROW = "asdfghjkl"
LEFT = "asdf"
RIGHT = "hjkl"
MAX_LABELS = len(HOME_ROW) * len(HOME_ROW)  # 81


class TooManyTargets(ValueError):
    """超过 81 个目标。调用方必须降维，而不是拉长标签。"""


def _two_char_labels() -> list[str]:
    """两字符标签的优先序：先左右手交替（32 个），再同手组合。

    交替优先是打字效率考虑：`ah` 比 `aa` 快，因为两只手可以并行。
    """
    alternating = [l + r for l in LEFT for r in RIGHT]
    alternating += [r + l for r in RIGHT for l in LEFT]
    seen = set(alternating)
    rest = [a + b for a in HOME_ROW for b in HOME_ROW if a + b not in seen]
    return alternating + rest


def labels(count: int) -> list[str]:
    """给 count 个目标分配标签。

    同一批内所有标签等长，因此天然没有前缀冲突——不需要额外去重，
    不变式本身保证了这一点（`labels()` 的测试里锁住了这条）。
    """
    if count < 0:
        raise ValueError("count 不能是负数")
    if count == 0:
        return []
    if count <= len(HOME_ROW):
        return list(HOME_ROW[:count])
    if count > MAX_LABELS:
        raise TooManyTargets(
            f"{count} 个目标超过 {MAX_LABELS} 个上限；请先缩小范围，不要用三字符标签"
        )
    return _two_char_labels()[:count]


def has_prefix_conflict(names: list[str]) -> bool:
    """任一标签是另一个的前缀就算冲突。给测试与运行时自检用。"""
    for a in names:
        for b in names:
            if a != b and b.startswith(a):
                return True
    return False


def all_equal_length(names: list[str]) -> bool:
    return len({len(n) for n in names}) <= 1
