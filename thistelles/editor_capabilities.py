"""具体能力：把面板原有的各项功能搬进能力模型。

每个能力只关心自己那一件事，可用性由自己声明。这样「模板里能不能用
片段」这种问题不再需要特殊判断——片段能力看的是「有没有 `;查询词`」，
跟是不是在模板里无关，自然就可用。

分工：

| 能力 | 管什么 | 什么时候可用 |
| --- | --- | --- |
| 模板 | Tab 跳插值位、Esc 退出 | 在某个模板里 |
| 片段 | `;查询词` 的候选与插入 | 永远（含模板内） |
| 技能 | `#查询词` 的候选与插入路径 | 不在模板里 |
| 补全 | 灰色后缀、Tab 接受 | 不在模板里（模板里是半成品正文，猜不准） |
| 候选导航 | ↑↓ 在候选间移动 | 有候选行 |
| 发送 | 回车送出 | 永远 |
| 存片段 | ⌘S | 正文非空 |

排序（order）的道理：**先处理「局部状态」，再处理「全局动作」**。
在模板里按 Tab 应当跳插值位（局部），而不是接受补全（全局）。
"""

from __future__ import annotations

from . import capabilities as cap

KEY_LEFT = cap.KEY_LEFT
KEY_RIGHT = cap.KEY_RIGHT
KEY_DOWN = cap.KEY_DOWN
KEY_UP = cap.KEY_UP
KEY_TAB = cap.KEY_TAB
KEY_ESCAPE = cap.KEY_ESCAPE
KEY_RETURN = cap.KEY_RETURN
KEY_RETURN_KEYPAD = cap.KEY_RETURN_KEYPAD
KEY_SPACE = cap.KEY_SPACE

HANDLED = cap.HANDLED
PASS = cap.PASS


# 返回给面板执行的动作名。用字符串常量而不是直接调方法，
# 是为了让能力保持纯逻辑、可测。
ACT_NEXT_SLOT = "next_slot"
ACT_PREV_SLOT = "prev_slot"
ACT_EXIT_TEMPLATE = "exit_template"
ACT_TAKE_PICK = "take_pick"
ACT_NAV = "nav"
ACT_NAV_ENTER = "nav_enter"
ACT_NAV_EXIT = "nav_exit"
ACT_NAV_STAY = "nav_stay"
ACT_SEND = "send"
ACT_NEWLINE = "newline"
ACT_ACCEPT_SUFFIX = "accept_suffix"
ACT_ACCEPT_NEXT_UNIT = "accept_next_unit"
ACT_SAVE_SNIPPET = "save_snippet"
ACT_DELETE_SPAN = "delete_span"
ACT_ENTER_TEMPLATE = "enter_template"
ACT_CLOSE_PREVIEW = "close_preview"
ACT_CLOSE = "close"


# 触发符：`;` 出片段，`#` 出技能。两者共用一套「光标前连续串」扫描，
# 但各管各的——一个串里只认离光标最近的那一个。
SNIPPET_TRIGGERS = (";", "；")
SKILL_TRIGGERS = ("#", "＃")
_ALL_TRIGGERS = SNIPPET_TRIGGERS + SKILL_TRIGGERS


class PreviewCapability(cap.Capability):
    """Esc 关掉 tag 预览浮层。

    **优先级最高**：浮层只是看一眼，Esc 应当先收它，面板留着。
    没有这一条的话，Esc 会直接关掉面板，人刚想继续写的东西就没了。

    这是「局部优先于全局」的一个实例：预览是局部状态，
    关闭面板是全局动作，局部应当先被处理。
    """

    name = "tag_preview"
    order = 5

    def __init__(self, is_open=None):
        self._is_open = is_open

    def available(self, when: cap.When) -> bool:
        if self._is_open is None:
            return False
        try:
            return bool(self._is_open())
        except Exception:
            return False

    def handle(self, key, when):
        if key.is_(cap.KEY_ESCAPE):
            return ACT_CLOSE_PREVIEW
        return PASS


class TemplateCapability(cap.Capability):
    """在模板里工作：Tab 跳插值位，Esc 退出。

    可用性只看「在不在模板里」。它不排斥其它能力——片段照样能用。
    """

    name = "template"
    order = 10

    def available(self, when: cap.When) -> bool:
        return when.in_template

    def handle(self, key, when):
        if key.is_(KEY_ESCAPE):
            return ACT_EXIT_TEMPLATE
        # Tab 跳插值位。输入法在拼写时让给输入法。
        if key.is_(KEY_TAB, cmd=False) and not key.marked:
            return ACT_PREV_SLOT if key.shift else ACT_NEXT_SLOT
        return PASS

    def rows(self, when):
        # 模板自己不产生候选行。但**也不清空别人的**——
        # 早先的实现是「模板模式下 _rows = []」，把片段一起关掉了。
        return []


class SnippetCapability(cap.Capability):
    """片段：`;查询词` 触发候选，Enter 插入为 tag。

    可用性**与模板无关**。这是这一轮修的核心问题：
    模板给结构、片段给内容，两者本来就该能嵌套。
    """

    name = "snippet"
    order = 20

    def __init__(self, lookup=None):
        # lookup: 可注入的片段表读取函数，便于测试
        self._lookup = lookup

    def available(self, when: cap.When) -> bool:
        return not when.snippet_edit   # 编辑片段本身时走另一套

    def rows(self, when):
        from . import snippets

        found = query_range(when.plain, when.cursor)
        if found is None:
            return []
        _start, query = found
        table = self._lookup() if self._lookup else snippets.load_snippets()
        return snippets.match_rows(query, table)


class SkillTagCapability(cap.Capability):
    """技能：`#查询词` 触发候选，Enter 插入该技能 SKILL.md 的绝对路径。

    与片段共用同一套触发扫描（`trigger_range`），但**数据源不同**：片段读
    sqlite，技能读挂载目录 + 索引文件。两者都打在同一个候选列表里，
    由 `kind` 区分。

    为什么不在模板里：模板插的是「给人看的半成品正文」，而技能路径是
    给 agent 的指令，混进模板正文会被当成正文送出。

    `order` 放在片段之后、候选导航之前：片段是人主动要的更明确的操作，
    两者同时可用时先列片段行。
    """

    name = "skill"
    order = 25

    def __init__(self, lookup=None, tr=None):
        # lookup: 可注入的技能表读取函数，便于测试
        # tr: 可注入的翻译函数，默认直出 key（测试与无界面场景够用）
        self._lookup = lookup
        self._tr = tr or (lambda key: key)

    def available(self, when: cap.When) -> bool:
        if when.in_template or when.snippet_edit:
            return False
        found = trigger_range(when.plain, when.cursor, SKILL_TRIGGERS)
        return found is not None

    def rows(self, when):
        from . import skills_index

        found = trigger_range(when.plain, when.cursor, SKILL_TRIGGERS)
        if found is None:
            return []
        _start, query = found
        table = self._lookup() if self._lookup else skills_index.load_skills()
        return skills_index.match_rows(query, table)

    def note(self, when):
        """空查询截断时提示还剩几个。

        只有空查询会截断：一打字就是筛，筛出来的通常不足 limit。
        也只在真截断时说——一句话提示，别让它常驻。
        """
        from . import skills_index

        found = trigger_range(when.plain, when.cursor, SKILL_TRIGGERS)
        if found is None:
            return ""
        _start, query = found
        if (query or "").strip():
            return ""
        table = self._lookup() if self._lookup else skills_index.load_skills()
        _rows, more = skills_index.match_rows_with_more(query, table)
        if more <= 0:
            return ""
        # 文案走翻译层：面板是中英双语的，硬编码中文在英文界面里会漏出来。
        # 参数用 `{}` + .format，与 main.py 里 notify_export_done 的写法一致。
        return self._tr("palette_skill_more").format(more)


class CompletionCapability(cap.Capability):
    """补全：灰色后缀 + Tab 接受。

    **模板里不可用**。理由不是「会挡住排版」，而是语义：补全基于整段
    历史句预测「下一句写什么」，而模板正文是半成品（`地址：`、`备注：`），
    在这种文本上匹配出来的历史句与眼前这个字段无关，纯属干扰。

    这是内容判断，不是模式排除——换成「预算表」这类有正文的模板，
    如果哪天想让补全回来，只需改这里的条件。
    """

    name = "completion"
    order = 40

    def available(self, when: cap.When) -> bool:
        """补全能力在不在场。

        **不能拿 suffix 是否非空当判据**——那样空输入框时整个能力都不在场，
        连它贡献的历史建议行也会一起消失。而「按 Tab 接后缀」和
        「显示历史建议」是两件事，前者才需要 suffix。

        早先我把两者混在 available() 里，结果候选列表在空面板时整片空掉，
        还连带让「列表非空时左右键仍要能切模板」那条回归测试失去前提。
        """
        if when.in_template:
            return False
        if when.snippet_edit:
            return False
        return True

    def handle(self, key, when):
        if not key.is_(KEY_TAB, cmd=False):
            return PASS
        if when.pick is not None:
            return PASS          # 有候选时 Tab 归候选
        if not when.suffix:
            return PASS          # 没有可接的后缀，Tab 交回去
        if key.shift:
            return ACT_ACCEPT_SUFFIX
        return ACT_ACCEPT_NEXT_UNIT

    def rows(self, when):
        """补全建议也进候选列表——人能直接看到、用 ↑↓ 选。

        注意这里的可用性判据与 `available()` **不一样**：
        - `available()` 管的是「Tab 能不能接受后缀」，那需要 suffix 非空
        - 这里管的是「要不要显示历史建议」，空输入框也有建议

        两者分开是对的：历史建议（suggest）与行内补全（complete）
        本来就不是一回事。早先混在同一个 if 分支里，才会出现
        「判据用候选列表是否为空」这种错。
        """
        if when.in_template or when.snippet_edit:
            return []
        from . import pipe

        return pipe.suggest(when.plain, "")[: pipe.ROW_CAP]


class PickCapability(cap.Capability):
    """候选导航：↑↓ 选择，Tab/Enter 接受。

    三条行为必须都在，少一条上下键就不能用：

    - **↓ 进入**：还没进选择（pick 为 None）时，光标在正文末尾且有候选，
      下键把高亮落到第一条。这条是入口——少了它 pick 永远是 None，
      后面两条也就永远不触发。旧实现里它叫 NAV_ENTER。
    - **不环绕**：已在最后一条时再按 ↓ 停住，不要跳回第一条。
    - **↑ 退出**：在第 0 条按 ↑ 回到输入框。

    只在**有候选行**时可用。它比补全优先，所以 Tab 先给候选。
    """

    name = "pick"
    order = 30

    def available(self, when: cap.When) -> bool:
        return bool(when.rows)

    def handle(self, key, when):
        if key.is_(KEY_TAB, cmd=False) and when.pick is not None:
            return ACT_TAKE_PICK

        if key.is_(KEY_DOWN):
            if when.pick is None:
                # 入口：光标必须在正文末尾，否则下键是在正文里移动
                if when.cursor >= len(when.plain):
                    return ACT_NAV_ENTER
                return PASS
            if when.pick >= len(when.rows) - 1:
                return ACT_NAV_STAY     # 最后一条停住，不环绕
            return (ACT_NAV, 1)

        if key.is_(KEY_UP):
            if when.pick is None:
                return PASS             # 没进选择时上键归正文
            if when.pick <= 0:
                return ACT_NAV_EXIT     # 第 0 条再上 → 退出选择
            return (ACT_NAV, -1)

        return PASS


class TemplatePickCapability(cap.Capability):
    """草稿态选模板：←→ 切高亮，Enter 进入。

    只在「面板是空的」时候接管方向键。正文有字时方向键是挪光标，
    这是正确行为，不该被抢。

    ⌘←/⌘→ 任何时候都能切：人从模板退出后想换一个，正文里是有字的，
    这时普通方向键不响应，会让人以为功能又坏了。
    """

    name = "template_pick"
    order = 15

    def available(self, when: cap.When) -> bool:
        """左右键归不归我。

        **不看 pick 是否有值。** 早先写了「有选中行就让出方向键」，
        结果是连锁失效：空面板本来就有补全历史（rows 非空），
        按一下 ↓ 进入候选后 pick 不再为 None，左右键从此再也切不动模板。

        正确的判据是「**横向的意图**」：左右是切模板（横向），
        上下是在列表里走（纵向），两者本来就不冲突，不需要互相让。
        """
        if when.in_template:
            return False
        return bool(when.template_names)

    def handle(self, key, when):
        if key.code not in (KEY_LEFT, KEY_RIGHT):
            return PASS
        step = 1 if key.code == KEY_RIGHT else -1
        if key.cmd:
            return ("cycle_template", step)   # ⌘←/⌘→ 任何时候都能用
        if key.bare and when.board_blank:
            # 普通左右键只在面板为空时接管；有正文时是挪光标
            return ("cycle_template", step)
        return PASS


class WordDeleteCapability(cap.Capability):
    """⌥⌫ / ⌥⌦：按「词或字」删一段（tok.delete_span）。

    为什么单独做成能力：它原先混在键位分发中间，重构时一不留神就没了。
    当时那几条测试是搜源码字符串（`assertIn("tok.delete_span", src)`），
    重构换了写法就失败——它测的是「代码长得像什么」，不是「行为对不对」。
    现在它在能力表里，测的是行为。
    """

    name = "word_delete"
    order = 35

    def available(self, when: cap.When) -> bool:
        return bool(when.plain)

    def handle(self, key, when):
        if key.code not in (cap.KEY_BACKSPACE, cap.KEY_DELETE):
            return PASS
        if key.cmd:
            return PASS
        if not key.alt:
            return PASS          # 普通退格交给 NSTextView 删一个字
        return ACT_DELETE_SPAN


class EnterTemplateCapability(cap.Capability):
    """回车进入已高亮的模板。

    为什么要单独一个能力、而且 order 要小于 send：

    面板为空时按回车，人想要的通常是「进入我选的这个模板」，不是
    「送出一段空气」。send 永远可用、优先级又低，如果不等它先让，
    这个键就永远到不了这里。

    条件是三条同时成立：
    - 不在模板里（在模板里回车是送出）
    - 有高亮的模板（←→ 选过）
    - 正文没有实字（有字时回车是送出）

    早先这条逻辑整段丢在重构里：ACT_ENTER_TEMPLATE 常量定义了却
    没有任何能力返回它，于是「选中模板按回车没反应」。
    """

    name = "enter_template"
    order = 45

    def available(self, when: cap.When) -> bool:
        if when.in_template:
            return False
        if when.template_pick is None:
            return False
        if when.pick is not None:
            return False          # 有候选行时回车归候选
        return bool(when.template_names) and when.board_blank

    def handle(self, key, when):
        if key.code not in (KEY_RETURN, KEY_RETURN_KEYPAD):
            return PASS
        if key.shift or key.cmd:
            return PASS           # ⇧↩ 换行、⌘↩ 立刻送出
        if key.marked:
            return PASS           # 输入法确认未上屏字母
        return ACT_ENTER_TEMPLATE


class SendCapability(cap.Capability):
    """送出：回车 / ⌘回车。永远可用。"""

    name = "send"
    order = 50

    def available(self, when: cap.When) -> bool:
        return True

    def handle(self, key, when):
        if key.code not in (KEY_RETURN, KEY_RETURN_KEYPAD):
            return PASS
        if key.shift and not key.cmd:
            return ACT_NEWLINE
        if key.marked:
            return PASS          # 输入法确认未上屏字母
        if key.cmd:
            return ACT_SEND
        if when.pick is not None:
            return ACT_TAKE_PICK
        return ACT_SEND


class SaveSnippetCapability(cap.Capability):
    """⌘S 存片段。正文非空才可用。"""

    name = "save_snippet"
    order = 60

    def available(self, when: cap.When) -> bool:
        return bool(when.plain.strip())

    def handle(self, key, when):
        from .keymap import CHAR_TO_VK

        if key.code == CHAR_TO_VK["s"] and key.cmd and not (
            key.shift or key.alt or key.ctrl
        ):
            return ACT_SAVE_SNIPPET
        return PASS


# ── 辅助 ────────────────────────────────────────────────────────


def trigger_range(plain: str, cursor: int, markers: tuple[str, ...]):
    """光标前正在输入的触发串：(触发符位置, 查询词)；不归这几个触发符则 None。

    规则与旧的片段触发一致——往前找最近的触发符，中间不能有空白。
    **最近的触发符说了算**：`;ad#根` 里 `#` 更靠近光标，就只有技能候选，
    片段不该同时弹出来。

    返回的是最近触发符的**位置**（要替换的就是从这个位置到光标）。
    """
    if not plain:
        return None
    try:
        cursor = int(cursor)
    except (TypeError, ValueError):
        return None
    if cursor <= 0 or cursor > len(plain):
        return None
    i = cursor - 1
    while i >= 0 and not plain[i].isspace():
        if plain[i] in _ALL_TRIGGERS:
            if plain[i] not in markers:
                return None
            return (i, plain[i + 1 : cursor].strip())
        i -= 1
    return None


def query_range(plain: str, cursor: int):
    """光标前正在输入的片段查询：(起点, 查询词)；没有则 None。

    与旧实现同一规则，但作为纯函数放在这里，好测：
    往前找最近的 `;`，中间不能有空白。若 `#` 更靠近光标，片段让位。
    """
    return trigger_range(plain, cursor, SNIPPET_TRIGGERS)


class ClosePanelCapability(cap.Capability):
    """Esc 关闭面板。

    **优先级最低**：Esc 先给局部状态——预览浮层、模板。
    只有那些都不在场时，Esc 才关面板。

    早先这条整段丢了：`ACT_CLOSE` 常量定义了却没人返回，
    palette 里也没有处理分支，于是「Esc 关不了面板」。
    和 ACT_ENTER_TEMPLATE 是同一类问题——常量搬了过来，逻辑没搬。
    """

    name = "close_panel"
    order = 90

    def available(self, when: cap.When) -> bool:
        return True

    def handle(self, key, when):
        if key.is_(KEY_ESCAPE):
            return ACT_CLOSE
        return PASS


def build_default_registry(
    lookup=None, preview_open=None, skill_lookup=None, tr=None
) -> cap.Registry:
    """面板默认的能力组合。顺序由各能力的 order 决定。"""
    return cap.Registry(
        [
            PreviewCapability(preview_open),
            TemplateCapability(),
            TemplatePickCapability(),
            SnippetCapability(lookup),
            SkillTagCapability(skill_lookup, tr),
            PickCapability(),
            CompletionCapability(),
            WordDeleteCapability(),
            EnterTemplateCapability(),
            SendCapability(),
            ClosePanelCapability(),
            SaveSnippetCapability(),
        ]
    )
