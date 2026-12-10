# 下一阶段：把现有投递收紧

源：2026-11-30 对仓库调用链的核对，加上 Wispr Flow / Superwhisper / Aqua Voice / espanso / Raycast / 本机 AppKit 的平行调研。

不新开 launcher、静默键盘、眼动、分词或 LLM 重写。这一阶段只补已经在跑的链路：听写或面板 → 纠正 → 灰色后缀 → 路由 → `deliver` → 账本。

## 已核对的链路

听写且面板关着：

`transcriber.transcribe` → `vocab.apply_corrections` → `VoiceInputApp._output_text` → `history.add` → `pipe.record` → `config.route_for` → 后台线程 `inserter.deliver`。

听写且面板开着：纠正后只入队 `palette_text`，不记账、不投递。用户在面板里改，Enter 才 `commit_palette`。

面板送出：`Palette.send` 先把焦点还给打开面板时记下的目标并清空正文，再 `commit_palette` → `_output_text(..., origin="slip", min_delay=200)`。手打文字不经过 `apply_corrections`。

`deliver` 的三种模式：

- `clipboard`：只写入剪贴板，不发 Cmd+V。
- `paste`：写入、发 Cmd+V，0.6 秒后若原剪贴板非空则写回。
- `both`：写入并粘贴，剪贴板留下新文本。
- 没有辅助功能：改走剪贴板，不读原剪贴板。

灰色后缀来自 `pipe.complete`：短语优先于账本，只接已经送出过的整段前缀。`corrections.md` 不参与补全。Tab 接 `tok.next_unit` 一段，Shift+Tab 接完。`⌥⌫` 走 `tok.delete_span`，只作用于文末。

预置路由：Terminal 与 iTerm 为 `clipboard`，VS Code 为 `paste`。精确匹配 bundle id。面板标题只读全局 `output_mode`，不读 `route_for`。

## 调研后明确不做

中文按词删除不做。本机 macOS 26.6.1 上，同一句有三套边界：

| 句子 | 现在的 `delete_span` | `NSTextView.deleteWordBackward:` | `NLTokenizer` `.word` |
|---|---|---|---|
| 你好世界 | 你好世 | 你好 | 你｜好｜世界 |
| 我喜欢编程 | 一次一个字 | 我｜喜欢｜编｜程 | 我｜喜欢｜编程 |
| foo_bar | 整段 | 整段 | foo｜bar |

`StandardKeyBinding.dict` 里 `~\x7f` 是 `deleteWordBackward:`，`^\x7f` 是分解字符，不是按词。系统拼音的快捷键表没有 Option-Delete。`CFStringTokenizer` 与文本系统对「编程」也不一致。换任一系统分词器都会拆掉 `tests/test_tok.py` 锁住的「一字」和「标识符整段」，又对不齐 AppKit。

也不做：

- BPE 或外加词表。
- espanso 式占位符。现行语法是每条一个 `$|$`，多个会被忽略；`$|$` 靠注入后再按左箭头，官方撤销遇到它就作废。
- 展开后立刻 Backspace 撤回整段。espanso 自己写明并非所有平台可用，且只覆盖下一次按键。
- 再造 Raycast 的 Enter / ⌘Enter。投递方式已经是 `route_for`。历史晋升已经是 `pipe.ripen`。
- 转写后再加一步 LLM 确认。面板开着时，现有路径已经是「先改再送」。
- 拆 `main.py`。`commit_palette` 只是 strip 之后调用 `_output_text`，挡不住下面三刀。

撤销已贴上的字，用目标应用自己的 Cmd+Z。Wispr Flow 的帮助中心就是这么写的：Mac 上 Cmd+Z 撤刚贴的那段。我们的粘贴是合成 Cmd+V，撤销在对方的 undo 栈上。不在 `deliver` 里数 Backspace。

## 这一阶段要补的三个缺口

1. `paste` 失败时不写回原剪贴板。只有「事件已发出」才启动 0.6 秒写回。Superwhisper 文档写过同一类事故：写回太早或失败路径没写回，目标应用会贴出旧内容，或者用户的旧剪贴板丢了。
2. 投递线程抛错时，通知文案是「未识别到语音」。`history.add` 和 `pipe.record` 发生在 `deliver` 返回之前，失败也不撤回。
3. 历史菜单项只 `pyperclip.copy`。没有一条路能把 `_last_text` 再送进 `deliver` 且不第二次记账。Wispr 的再贴是 Ctrl+Cmd+V，不新开一条注入。

面板在 Terminal 里仍显示全局的「粘贴」，实际路由是只进剪贴板。这是同一条链上的显示错误，跟第一刀一起改。

## 任务

### Task 1：粘贴失败时写回原剪贴板

`inserter.deliver` 在 `mode == "paste"` 且 `paste_at_cursor` 返回 False 时，立刻写回 `prev_clipboard`（空串则不动，与现有 `test_empty_prev_clipboard_restore_is_noop` 一致）。成功路径仍是 0.6 秒后写回。`clipboard` / `both` / 无辅助功能的现有行为不变。

验收：

- 失败的 paste 会写回非空的原剪贴板，且不启动那条 0.6 秒线程。
- `tests/test_inserter.py` 原有五条仍绿。

验证：`/tmp/tt-venv/bin/python -m unittest tests.test_inserter`。系统 python 是 3.9，不能用。

依赖：无。

文件：`thistelles/inserter.py`，`tests/test_inserter.py`。

规模：S。

### Task 2：投递失败不再说「未识别到语音」

`_output_text` 的工作线程在 `deliver` 抛错时，不要再放入 `notify_fail`。新增一条只表示投递失败的通知。`eff == "paste" and pasted` 仍是「已插入到光标处」；其余成功返回仍是「已复制到剪贴板」。

验收：

- 粘贴事件失败、以及线程异常，通知正文都不是「未识别到语音」/ `No Speech Detected`。
- 听写本身没识别到语音时，原来的 `notify_fail` 文案不变。

验证：看 `main.py` 里两条队列消息的调用点；有纯函数或可替换的通知出口就加一条测试，没有就不为这一条新造测试框架。`tests.test_inserter` 仍绿。

依赖：Task 1。

文件：`thistelles/main.py`（`_output_text` 的 worker，以及中英文字符串）。

规模：S。

### Task 3：再贴一次，不第二次记账

历史菜单在现有「复制」之外，给最近一条加「再次插入」。它调用同一条 `route_for` + `deliver`，不调用 `history.add`，也不调用 `pipe.record`。没有 `_last_text` 时这项不可用。

不新注册全局热键。Cmd+Z 仍交给目标应用，本任务不合成 Cmd+Z。

验收：

- 再次插入后，`ledger.json` 的条数和 `history` 的条数都不增加。
- 再次插入仍走 `route_for`：目标是 Terminal 时不发 Cmd+V。
- 面板标题在目标 bundle 有路由时显示路由结果，不再只显示全局 `output_mode`。Terminal 显示剪贴板，未知 bundle 显示全局模式。

验证：路由用现有 `tests.test_routing` 的精确匹配；再次插入的「不记账」抽一个不碰 AppKit 的测试，输入是假的 `record` 计数。面板标题若抽不出纯函数，就把「bundle → 模式文案」收成 `palette` 里一个无 UI 的函数再测。

依赖：Task 1。

文件：`thistelles/main.py`，`thistelles/palette.py`，必要时 `tests/test_routing.py` 或一条新的窄测试。

规模：M。

### Checkpoint

- `tests.test_inserter`、`tests.test_routing`、`tests.test_tok`、`tests.test_pipe` 全绿。`test_tok` 与 `test_pipe` 不应有行为差。
- 手动：向文本编辑投递一句，Cmd+Z 能撤掉这句；再从历史「再次插入」，同一句又出现，账本条数不增加。
- 手动：前台是 Terminal 时，面板标题不是「粘贴」，投递不把字打进终端。

## 风险

| 风险 | 影响 | 处理 |
|---|---|---|
| 合成 Cmd+V 在某些应用里不是单独的 undo 组 | Cmd+Z 会撤掉用户更早的编辑 | 不合成 Cmd+Z。手动检查文本编辑、VS Code、浏览器各一次，写进当次结果 |
| 0.6 秒写回与目标应用读剪贴板赛跑 | 贴出旧内容 | Task 1 只修失败路径。成功路径的延迟这次不动 |
| `record` 仍在 `deliver` 之前 | 没贴上的文本仍会计入结刺次数 | 这次不改记账时机。再次插入明确不记账，避免把问题放大 |

## 未决

无。中文按词删除已由本机测量关闭。第一刀是 Task 1，不需要再选方向。
