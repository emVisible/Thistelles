"""能力模型：把「面板能做什么」拆成可叠加的独立单元。

## 为什么需要这个

原来的写法是「模式 + 排除」：一堆布尔量（`_template`、`_snippet_edit` …）
各自决定关掉什么，键位分发表是一串 if/elif，每段开头先判断「现在是不是
某个模式，不是才继续」。

这种写法有三个必然的毛病，都实际发生过：

1. **新能力要改 N 处**。加一个能力，得在键位分发、候选生成、标题渲染
   各加一个判断；漏一处就静默失效。
2. **能力无法组合**。模板里不能用片段，就是因为模板模式那一段把片段
   整段排除掉了。而「模板 + 片段」本来是正当的组合——模板给结构，
   片段给内容。
3. **没人能回答「现在能用什么」**。只能通读一百多行 if 去数。

## 现在的模型

每个能力是一个对象，自己声明三件事：

- `available(when)` —— 在当前状态下能不能用
- `handle(key, when)` —— 这个键归不归它，归它就处理并返回结果
- `rows(when)` —— 往候选列表贡献什么（可选）

面板只负责：**按优先级把可用的能力跑一遍**。不再有模式分支。

于是「模板里用片段」不需要任何特殊照顾——模板能力与片段能力同时
`available`，两个都在跑，自然就能用。

## 纯逻辑

本模块不导入 AppKit。所有状态通过 `When` 这个快照对象传进来，
副作用通过返回值交给调用方执行。这样能力之间的组合规则可以
用普通单元测试钉死，不需要起窗口。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 键位分发的结果：能力说自己「管了这个键」时，用它说明接下来做什么。
# 用字符串而不是异常，是为了让「没管」和「管了但什么都不做」能区分开。
HANDLED = "handled"          # 吃掉了，调用方不要再处理
PASS = "pass"                # 不归我管，交给下一个能力


@dataclass(frozen=True)
class When:
    """某一刻的面板状态快照。

    能力只读这个对象，不直接碰面板。这样：
    - 组合规则能用纯逻辑测试
    - 能力之间不会互相偷改状态
    """

    plain: str = ""              # 正文全文
    cursor: int = 0              # 光标位置
    has_selection: bool = False
    has_marked: bool = False     # 输入法有未上屏文本
    rows: tuple = ()             # 当前候选行（只读）
    pick: int | None = None      # 候选高亮序号
    in_template: bool = False    # 在某个模板里
    slot_index: int = 0
    slot_count: int = 0
    snippet_edit: bool = False   # 正在编辑一条已有片段
    template_names: tuple = ()
    template_pick: int | None = None
    suffix: str = ""             # 补全的灰色后缀

    @property
    def board_blank(self) -> bool:
        """面板上有没有实字——**只管正文，不管选择状态**。

        这是「普通左右键可不可以切模板」的判据。两条纪律：

        1. **不能用 `rows` 是否为空判断。** 补全在空输入框时也会给出
           历史建议，那样判据永远为假。
        2. **不能因为 `pick` 有值就返回 False。** 正在用 ↑↓ 浏览候选项时，
           正文依然是空的，这时按左右键切模板完全合理。早先加了这条，
           结果是：空面板 → 按 ↓ 进候选 → 左右键从此切不动模板。
           纵向选择与横向切换是两回事，不该互相排斥。

        片段编辑会话仍算「不是空面板」：那时正文被换成片段原文，有实字。
        """
        if self.snippet_edit:
            return False
        return not self.plain.strip()


class Capability:
    """一个能力。

    子类只需要实现自己关心的部分；默认实现是「不参与」。
    """

    name = "capability"
    # 数字越小越先拿到键。小的优先，因为「正在编辑某样东西」
    # 应当先于「处理普通输入」。
    order = 100

    def available(self, when: When) -> bool:
        """当前状态下这个能力存在吗。"""
        return True

    def handle(self, key, when: When):
        """处理一个键。

        返回：
        - `PASS` 表示不归我管
        - `HANDLED` 表示我吃了
        - 其它任何值（比如描述动作的字符串）都表示「我吃了，这是要做的动作」，
          调用方据此执行副作用
        """
        return PASS

    def rows(self, when: When) -> list:
        """往候选列表贡献行。默认不贡献。"""
        return []

    def note(self, when: When) -> str:
        """候选被截断时想告诉人的一句话。默认没有。

        为什么不做成「列表末尾多一条说明行」：列表高度是固定的
        （`_LIST_CAP * _ROW_H`），第 5 行起根本不画，说明行照样看不见。
        提示走标题栏那一行，那里永远可见。
        """
        return ""


# ── 键位描述 ────────────────────────────────────────────────────


@dataclass(frozen=True)
class Key:
    """一个按键。把「键码 + 修饰键」收拢成一个值对象。

    用值对象而不是散着传 4 个 bool，是因为判断逻辑里要反复比
    「是不是 cmd+←」这种组合，散着传很容易把 shift 和 cmd 弄反。
    """

    code: int
    shift: bool = False
    ctrl: bool = False
    alt: bool = False
    cmd: bool = False
    repeat: bool = False
    marked: bool = False         # 输入法有未上屏文本

    def is_(self, code: int, *, shift=None, ctrl=None, alt=None, cmd=None) -> bool:
        """是不是某个键。修饰键传 None 表示「不关心」。"""
        if self.code != code:
            return False
        for flag, want in (
            (self.shift, shift),
            (self.ctrl, ctrl),
            (self.alt, alt),
            (self.cmd, cmd),
        ):
            if want is not None and flag != want:
                return False
        return True

    @property
    def bare(self) -> bool:
        """没有任何修饰键。"""
        return not (self.shift or self.ctrl or self.alt or self.cmd)


# 键码：与 macOS 的 Carbon 虚拟键码一致
KEY_LEFT = 123
KEY_RIGHT = 124
KEY_DOWN = 125
KEY_UP = 126
KEY_TAB = 48
KEY_ESCAPE = 53
KEY_RETURN = 36
KEY_RETURN_KEYPAD = 76
KEY_SPACE = 49
KEY_BACKSPACE = 51
KEY_DELETE = 117


# ── 注册表 ──────────────────────────────────────────────────────


class Registry:
    """一组能力，按键时按优先级依次问过去。

    这是整个模型的执行者。它**不知道有哪几种「模式」**——
    只问每个能力「你现在可用吗」「这个键归你吗」。
    """

    def __init__(self, capabilities: list[Capability] | None = None):
        self._items: list[Capability] = sorted(
            capabilities or [], key=lambda c: c.order
        )

    def add(self, capability: Capability) -> None:
        self._items.append(capability)
        self._items.sort(key=lambda c: c.order)

    def items(self) -> list[Capability]:
        return list(self._items)

    def active(self, when: When) -> list[Capability]:
        """此刻可用的能力，按优先级。"""
        return [c for c in self._items if c.available(when)]

    def dispatch(self, key: Key, when: When):
        """把键交给第一个认领它的可用能力。

        返回 (能力名, 结果)；没人认领返回 (None, PASS)。
        """
        for capability in self._items:
            if not capability.available(when):
                continue
            result = capability.handle(key, when)
            if result != PASS:
                return capability.name, result
        return None, PASS

    def collect_rows(self, when: When) -> list:
        """把所有可用能力贡献的候选行合并。

        顺序 = 能力优先级。这是「组合」的落点：模板能力与片段能力
        同时可用，两边的行都会进来。
        """
        out: list = []
        for capability in self._items:
            if not capability.available(when):
                continue
            out.extend(capability.rows(when))
        return out

    def collect_notes(self, when: When) -> list[str]:
        """所有可用能力想说的提示，按优先级。

        与 `collect_rows` 分开：行是「能选的东西」，提示是「关于这些行的
        一句话」。混进 rows 会让导航按 ↓ 走到一条不可选的行上。
        """
        out: list[str] = []
        for capability in self._items:
            if not capability.available(when):
                continue
            try:
                text = capability.note(when)
            except Exception:
                continue
            if text:
                out.append(text)
        return out


def describe(when: When, registry: Registry) -> dict:
    """此刻有哪些能力可用（名字列表）。

    这是「可观测」的入口：以前要通读 if/elif 才能知道现在能用什么，
    现在直接问它。测试也用它断言组合关系。
    """
    return {
        "active": [c.name for c in registry.active(when)],
        "all": [c.name for c in registry.items()],
    }
