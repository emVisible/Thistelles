# 面板片段：记号按空格展开

源：2026-12-01 定下的规则。展开发生在面板里、送出之前。对方应用只收到展开后的正文。

不从 `main` 做。正在运行的程序在 `history-nav` 的 `fe3a254`（长按回车和上下键都在这上面）。新分支从这里开。不推送，不开 PR，不跑 `guide.sh`，不重建 `/Applications/Thistelles.app`。换程序仍是 `uv build` 加 `uv tool install --reinstall`，然后重启进程。cdhash 必须仍是 `abf6dcc138aeb9989ab0ad48cf6f365d1d47a5b4`。

## 已核对的现状

空格现在从 `Palette.handleKey_` 落到底，交给 `NSTextView`。键码 49 已在 `keymap.VK_TO_CHAR`。`_set_text` 会换掉整段正文，并把光标放在全文末尾，然后 `_refresh_rows`。灰色后缀只在「选区长度 0 且光标在全文末尾」时出现。`textDidChange_` 在 `hasMarkedText` 时不刷新列表。普通回车仍是按住 0.4 秒才送出；已进历史时回车是选中。

纠正词典是 `~/.voice-input/corrections.md`，只给语音转写用。常用短语在 `phrases.json`，是整句。这两处都不放片段。

## 规则

只认光标紧前面的一个记号：前面是开头或空白，形状是 `;` 加 1 到 32 个英文、数字、下划线或连字符。例如 `;addr`。再按没有修饰键的空格。

- 表里有这个记号：用模板换掉记号，空格不留在正文里。同一次按键不连环展开。
- 表里没有、形状不对、光标不在记号末尾、选区不是空的、已经进了历史、或者带 Shift / Ctrl / Option / Cmd：空格照旧交给输入框。
- `hasMarkedText` 时空格交给输入法，用来上屏。
- 没按空格就送出：正文里的 `;addr` 原样送出。送出路径不调用展开。
- 语音转写不展开。`apply_corrections` 不读片段文件。
- 大小写敏感。`;Addr` 对不上 `;addr`。
- 全角 `；` 不是记号。

模板正文是纯文本。文件里的 `\n` 是换行，`\\` 是一个反斜杠。第一个单独的 `|` 是光标，写进面板后去掉。`||` 是一条真正的竖线。没有 `|` 时光标在替换文字的末尾。

展开用文本存储替换记号那一段，不用 `_set_text` 重写整段。替换后把光标设到算出的位置，再 `_refresh_rows`，灰色后缀才跟得上真实光标。面板里按一次撤销应回到 `;addr`。

## 文件

`~/.voice-input/snippets.md`，第一次真的要查表时才创建。内容只有注释，没有会生效的条目。注释写明：`;记号 → 正文`、`|`、`||`、`\n`、保存后下一次空格即生效、语音不展开。

条目沿用纠正词典的一行一个箭头：`- ;addr → 正文`，也接受 `->`。记号形状不对、正文空、或同一记号再次出现，都跳过；先出现的那条有效。

## 明确不做

日期、剪贴板、多个空位来回跳、目标应用里的 `$|$`、展开后再用退格撤回、把片段并进常用短语或纠正词典、下一段概率、中文按词删除、改 0.6 秒写回、改回车和上下键。

## 任务

### Task 1：解析和展开是纯函数

新模块 `thistelles/snippets.py`。`parse_snippets(md_text) -> dict` 管文件语法。`expand_at(text, cursor, table) -> (text, cursor) | None` 管光标处的一次替换。`None` 表示这一下空格不该被吃掉。

验收：

- `;addr` 在光标处、表里有，换成正文，返回的光标在 `|` 去掉后的位置；没有 `|` 就在末尾。
- `||` 留下一条竖线，`\n` 变成换行。
- 记号后面还有字、光标在记号中间、前面贴着别的字、表里没有、正文为空，都返回 `None`。
- 换进去的正文里再出现别的记号，这次不展开。
- 重复记号用第一条。注释和空行跳过。

验证：`/tmp/tt-venv/bin/python -m unittest tests.test_snippets`。系统 Python 是 3.9，不能用。

依赖：无。

文件：`thistelles/snippets.py`，`tests/test_snippets.py`。

规模：S。

### Task 2：面板上空格调用它

`Palette.handleKey_` 在方向键之后、删除和 Tab 之前看空格（键码 49）。先排除修饰键、未上屏、非空选区、已进历史。形状不像记号就返回 `False`，不去碰文件。像记号才读表。命中则替换那一段、摆好光标、刷新列表，返回 `True`。未命中返回 `False`。

缺文件时写出只有注释的 `snippets.md`，然后这一下空格仍插入。

`send`、`return_key_action`、`nav_key_action`、`apply_corrections`、`pipe.complete` 不改。

验收：

- 纯函数测试仍绿，既有 `tests.test_keymap tests.test_inserter tests.test_routing tests.test_tok tests.test_pipe` 仍绿。
- 手动：`;addr` 后按空格换成模板；再按一次撤销回到 `;addr`。
- 手动：中文输入法还在组字时空格仍是上屏，面板不抢。
- 手动：没按空格，长按回车，送出的是 `;addr` 原文。
- 手动：光标在展开结果末尾时，灰色后缀仍按整段前缀接；光标停在模板中间时不出现灰色后缀。

依赖：Task 1。

文件：`thistelles/palette.py`。缺文件的创建放在 `snippets.py`。

规模：S。

### Checkpoint

- 上面两组测试一起绿。
- `uv build`，`uv tool install --reinstall` 新 wheel，停掉旧的 PythonRuntime 再 `open -n`。
- `codesign` 的 CDHash 仍是 `abf6dcc138aeb9989ab0ad48cf6f365d1d47a5b4`。
- `~/.voice-input/app.log` 里新的一行是 `hotkey: ready`。
- 不推送，不开 PR，不跑 `guide.sh`。

## 风险

| 风险 | 影响 | 处理 |
|---|---|---|
| 空格被用来上屏 | 组字被面板吃掉 | 有标记文本就返回 `False` |
| `_set_text` 把光标拉到末尾 | 模板中间的光标是假的，灰色后缀也错 | 不用它做这次替换；摆完光标再刷新 |
| 整段 `setString_` 清掉撤销 | 面板里撤不回 `;addr` | 只替换记号那一段，并走文本视图的正常编辑通知 |
| 从 `main` 开分支 | 长按回车和上下键丢失 | 基线是 `fe3a254` |
| 全角分号 | 中文模式下按 `;` 不会触发 | 记号只认半角 `;`。要展开先打英文字母 |

## 未决

无。触发就是半角 `;` 加名字，再按空格。
