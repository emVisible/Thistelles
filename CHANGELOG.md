Changelog

## [Unreleased]

### Added（面板里 `#` 选技能，插入路径）

面板里打 `#根因` 浮出候选，↑↓ 选、↩ 把该技能 `SKILL.md` 的**绝对路径**
写进正文，后面留一个空格；人接着说自己的话，agent 收到的就是带路径的一段。

- 与片段的 `;查询词` **共用触发扫描**，但数据源不同：片段读 sqlite，
  技能读 `~/.agents/skills/*/SKILL.md` 的 frontmatter 与 Axis 生成的
  `skill-keywords.json`。同一技能两边都有时**以挂载目录为准**（那是在用的版本）
- 一个串里只认**离光标最近**的触发符：`;ad#根` 只出技能，`#根;ad` 只出片段
- 索引里的 `path` 要求**绝对路径**——Thistelles 可能在任意工作目录运行，
  相对路径插进去没有意义，这类行直接跳过
- 读不到挂载目录或索引文件时**静默不给候选**：新机器、没装 Axis 都属正常状态
- 插入的路径**不打 tag 底色**：tag 表示「这段是片段展开的」，路径是普通文字
- 候选行按 `技能名  一句话说明` 渲染；片段行仍在技能行之前
- 空查询只列前 7 个（`ROW_CAP`），被截断时标题栏提示「还有 N 个，继续
  输入缩小范围」。提示不做成列表里的一行：列表高度固定 4 行，第 5 行起
  根本不画，那条说明也看不见
- `.axis/tag-hits.log` 式的命中记录不在 Thistelles 做，归 Axis

### Added（Map 的 MCP server 与配套 skill）

- `thistelles-map` 命令：MCP server，JSON-RPC 2.0 over stdio。三个工具：
  `map_screen`（读界面文字）、`map_capture`（返回 PNG）、`map_recent`（列缓存）
- **工具失败走 `isError: true` 而不是 JSON-RPC 错误**——模型能看见原因并自行
  修正；协议错误（未知工具/方法）才走 error 码。这两类混了会让模型只收到一个
  异常、什么都学不到
- stdio 协议要点：通知不回包（回 `initialized` 是经典 bug）；坏 JSON 行跳过
  不中断；stdout 只走协议，日志一律 stderr
- `skills/thistelles-map/SKILL.md`：告诉模型**什么时候该调**。只装 MCP 不装
  skill，工具会挂在列表里没人用
- 接入说明与权限排查：`docs/map-mcp.md`

### 权限的现实约束（写在这里免得下次重踩）

MCP server 是客户端启动的**独立进程**，它的屏幕录制权限属于那个客户端
（终端 / Claude Code），不一定和 Thistelles 应用一样。所以客户端没权限时，
工具会返回「读不到屏幕」——那是权限问题，不是 bug。排查顺序写在
`docs/map-mcp.md`。


### Added（Map 接进应用主体）

- 新增快捷键 `cmd+shift+.`（可在设置里改）：抓当前窗口截图落盘 + 屏幕上一行状态。
  与听写 `cmd+shift+'`、面板 `cmd+shift+;` 三键相邻，形成一组肌肉记忆
- 状态行长这样：`Map · both · 4 区 · 19 文本 · 438ms`。**来源标记最重要**——
  `vision` 说明这个应用 AX 读不到，人据此判断结果该不该信
- `thistelles/map/capture.py`：窗口列表、鼠标定位、抓图、裁剪。三条实测约束：
  `CGDisplayCreateImage` 在 macOS 15 已废弃；`desktopIndependentWindow` 在没有完整
  AppKit 初始化的进程里会崩；没有屏幕录制权限时必须降级而不是崩
- `thistelles/map/runtime.py`：纯逻辑（选窗口/裁决档位/来源标记/状态行文案），
  脱环境可测。选窗口按「鼠标所在 > 面积最大」，并排除自己与浮层
- `thistelles/map/runner.py`：编排一次完整 Map。**先落盘再到 DSL**——图是人可见的
  产物，DSL 生成失败时图还在
- 设置面板新增「截图快捷键」与「截图精度」；三个热键的捕获逻辑改成查表，
  加键只动一张表

### Fixed（这轮实测抓到的四个真问题）

- **必须边等边转 run loop**：单纯 `dispatch_semaphore_wait` 等 ScreenCaptureKit
  的 completion 会一直超时（返回 49 = EAGAIN）。转 run loop 后同一个调用 20 ms 返回
- **裁剪用的是建议不是裁剪**：`CGImageForProposedRect` 实测返回整张全屏图
  （2560x1440，而窗口只有 920x492）。改用 `CGImageCreateWithImageInRect`
- **区域切分在密集文本上失效**：按「y 间隔断开」时，32 行的最大间隔只有中位行距
  的 1.7 倍，2.5 倍阈值永远达不到，全部归成一个区域。改成按内容分段（3–6 块，
  每块 ≤ 12 行）
- **`DEFAULTS` 不能含表达式**：写成 `200 * 1024 * 1024` 会让仓库原有的
  「DEFAULTS 必须是字面量」守卫（`ast.literal_eval`）直接报错，改成 `209715200`

### Measured（本机，macOS 26.6.1）

- 完整 Map（抓图 + OCR full + 区域 + DSL + 落盘）：**首次 993 ms，之后 438 ms**
- 抓图 189–235 ms；OCR full 604 ms；OCR fast 35 ms
- 裁剪正确性：Finder 窗口 920x492 → PNG 920x492，130 KB（全屏是 998 KB）


### Changed（数据目录收敛成单一来源）

数据目录原先硬编码在 8 个模块、11 处（`os.path.expanduser("~/.voice-input")`）。
在这种状态下加「位置可配」必然改一处漏九处，所以先还债再加功能。

- 新增 `thistelles/paths.py`：根目录的**唯一来源**，运行时解析而非 import 时定死
- 11 处硬编码全部改为 `paths.xxx()`；`config.py` / `history.py` / `log.py` /
  `pipe.py` / `vocab.py` / `snippets.py` / `recorder.py` / `profile_pack.py` /
  `main.py` / `settings_window.py` 都不再自己算路径
- 新增配置项 `data_dir`（默认空 = 用 `~/.voice-input`）。改目录后下一次写文件即生效，无需重启
- **`config.json` 永远留在默认目录**：它是发现配置的锚点，跟着配置走会变成循环依赖，
  用户也会找不到配置在哪。其余数据（历史、账本、截图缓存）跟随 `data_dir`
- 设置面板底部「数据目录」改成打开目录本身（原先打开的是词典文件）；
  新增「更换目录」，只改配置**不搬已有数据**——静默搬文件容易丢东西
- 测试改用 `paths.set_root(tmp)` 隔离，不再替换模块常量；新增 13 条路径测试
- 修一个真 bug：`cache.record()` 的 `created_at` 原先取当前时间，与文件名里的时间戳
  可能差几毫秒，导致排序和「按名字找文件」对不上

### Added（Map 截图缓存）

- `thistelles/map/cache.py`：截图落盘 + `index.json` 索引 + 按**总大小**清理
- 为什么按总大小不按条数：截图体积差异太大（纯色窗口 20 KB，图表窗口 2 MB），
  按条数会让上限不可预测
- 索引原子写入（先写 `.tmp` 再 `os.replace`），写一半崩不会留下半个 JSON
- 索引损坏时当空处理，Map 仍能工作；写盘失败返回 None 不抛——截图是附加产物，DSL 才是主产物
- 文件名带时间戳与应用名、保留中文（用拼音 slug 会让中文窗口名变成无意义字符串）
- 19 条缓存测试，含「清理按总大小」「写盘失败不抛」「索引损坏仍可工作」三条关键回归

### Added（Map 的 Vision 通道与 DSL）

- `thistelles/map/vision.py`：截图 → 文本块 → 行。AX 读不到的自绘应用（Warp 实测
  只有 7 个 AX 节点）靠它读出 120 块、33 行
- `thistelles/map/dsl.py`：行 → 给 AI 读的 DSL。内容去重（同一条命令重复 11 行只留一行，
  省略数计入 `more=N` 不静默截断）、长行按块拆分（`t7a`/`t7b`，不按字符硬折以免切断单词）
- `thistelles/map/labels.py`：标签生成，同批等长 + 无前缀冲突 + 超 81 抛错
- 实测成本：OCR accurate 中英 329 ms、仅英文 135 ms；局部 OCR（中间 1/4）72 ms；
  **缩图反而更慢更差**（415 ms / 1 块），所以不做缩放


### Added（片段进输入面板）

- 片段出现在输入面板列表里，Command-S 可存，中文记号可以保存
- 面板列表前几条给片段，输入 `;地址`、`地址` 或正文片段都能命中；点选或回车把展开后的正文放进输入框，光标落在模板的 `|` 上，一次撤销回到选中前
- 面板里按 ⌘S 用当前输入框起个记号存成片段；同一记号覆盖，存完列表立刻出现
- 记号半角 `;` 与全角 `；` 都认，存成半角 `;`；正文 1~32 字，汉字、字母、数字、下划线、连字符均可；空、含空白、超长、含分号的不写入
- 「片段…」窗口保存/删除前先结束输入框编辑，失败分开提示「正文是空的」或「记号无效」

### Added（片段搬进 sqlite）

- 片段改为在软件里添加、修改、删除，存进 `~/.voice-input/snippets.db`（标准库 sqlite3）。不再让用户手建 `snippets.md`
- 菜单栏新增「片段…」窗口（中英文），可看已有片段、填记号和多行正文、保存、删除选中。保存后下一次在面板里按空格即生效，无需重启
- 记号只填 `addr` 时存成 `;addr`；已带半角分号的不再加；空记号、空正文、形状不对的不写入。同名再存即修改
- 正文存原文，真正的换行在展开时原样保留；`|`、`||`、`\n`、`\\` 规则不变
- 库为空且存在旧 `snippets.md` 时导入一次，不再创建、也不写回 `snippets.md`
- 资料包允许名单加入 `snippets.db`；导入 zip 里有 db 就覆盖本地，只有旧 md 时把条目导入库、不删用户其它文件
- 历史记录仍是 `history.json`，未改成数据库

### Added（面板这一轮）

- 面板里 ⌘C / ⌘X / ⌘V / ⌘A / ⌘Z 可用。普通回车按住 0.4 秒才送出；有未上屏的标记文本时把回车还给输入法
- 光标在全文末尾时，下键进入历史第一条；第一条按上键回到输入框；历史里下键不环绕
- `;记号` 后按空格，在面板里展开 `~/.voice-input/snippets.md` 里的模板。语音转写不展开
- 面板和录音条的出现、消失改为短的 ease-out。焦点不等待动画
- 灰色后缀只预测下一个词或下一个字。同一搭配至少出现两次才优先；只出现过一次、下一个单位也不常见的不显示。不再把整句剩下的部分一次接上

业务代码换进正在运行的程序，没有重建 `/Applications/Thistelles.app`。cdhash 仍是 `abf6dcc138aeb9989ab0ad48cf6f365d1d47a5b4`。

### Fixed（Cmd+V 定向发给记下的 pid）

- **按键跟着新前台走**。`CGEventPost(kCGHIDEventTap, ...)` 是全局投递：
  听写结束时用户若已切到别的应用，Cmd+V 就进了新前台，原来的目标反而没收到。
  面板已经把焦点还给 pid，按键却还不认它
- `paste_at_cursor(pid=0)`：`pid > 0` 时按下与抬起都用 `CGEventPostToPid(pid, event)`，
  不再调用 `CGEventPost`；`pid == 0` 或系统没有 `CGEventPostToPid` 时保持
  `kCGHIDEventTap`。`PostToPid` 抛错返回 `False`——**绝不改投 HID**，那会打进别的应用
- `deliver(text, mode, delay_ms, pid=0)` 把 `pid` 传给 `paste_at_cursor`；
  clipboard 模式仍不触发粘贴
- `main._output_text` 在起线程之前记下 pid：面板送出用打开面板时捕获的
  `_target_pid`，其余场景用此刻的 `front_app_pid()`；拿不到为 0。
  `_on_history_reinsert` 在点菜单时记 `front_app_pid()`。线程里不再重取前台
- 未改 `_RESTORE_DELAY_S`（仍 0.6）、代序号与「剪贴板仍是刚贴出的那句才写回」、
  `reverted` / `landed` / `pipe.record` 的时机，以及 `tok.py`
- 测试：`test_inserter` 11 → 20（Quartz 符号用 mock 注入，宿主机没 pyobjc 也能跑），
  `test_routing` 31 → 34。验证改回「不传 pid」会红

### Fixed（没贴上的句子不再进账本）

- **`deliver` 分不清「写回了」和「留在剪贴板上」**。`paste` 模式事件没发出去、
  上一份剪贴板已写回的路径，和 clipboard 模式、无辅助功能降级一样返回
  `(False, "clipboard")`，但那时新文本已经不在剪贴板里了。调用方无从分辨，
  于是没贴上的句子在 `deliver` 返回前就被 `pipe.record` 记进账本，
  短语 `uses` 跟着涨、结刺次数也算上
- 该路径改为返回 `(False, "reverted")`；上一份为空、没写回时保持
  `(False, "clipboard")`（文字还在剪贴板上，仍算送达）。clipboard / both /
  无辅助功能 / paste 成功返回值不变
- 新增 `inserter.landed(eff)` 作为唯一判据：`clipboard` / `paste` / `both` 为真，
  `reverted` 为假。不碰 AppKit，可纯值测试
- `main._output_text`：`hist.add` 与 `_last_text` 仍在线程前（历史和「再次插入」
  要留），`pipe.record` 挪到 `deliver` 之后，只在 `landed(eff)` 为真时调用；
  线程抛错不记。`_on_history_reinsert` 仍不记
- 通知按 `eff` 判断：只有 `reverted` 或线程抛错才说「没能插入到光标处」；
  无辅助功能降级、both 粘贴失败但文字仍在剪贴板、clipboard 模式都回到
  「已复制到剪贴板」
- 测试：`test_inserter` 8 → 11，`test_routing` 23 → 31。后者真正执行
  `_output_text` 的源码（不导入 rumps）观察账本与通知，并把两处重新变回
  旧写法都验证会红

### Fixed（投递收紧：失败写回剪贴板，通知说真话，再次插入不二次记账）

- **粘贴失败会把上一份剪贴板永久弄丢**。`inserter.deliver` 在 `paste` 模式下
  先写新文本进剪贴板、再发 Cmd+V；事件没发出去时原来只 `return False`，
  新文本就留在剪贴板里，用户复制过的东西没了。现在**立刻同步写回**上一份
  （不再走 0.6 秒线程——根本没人会来消费这次粘贴）。上一份为空则不动
- **投递线程抛错时弹「未识别到语音」**，等于让人以为要重说一遍。这条文案
  现在只留给听写真的没识别到语音。粘贴失败（`pasted` 为 False 且本该粘贴）
  和线程异常改用新文案「没能插入到光标处」/ “Could Not Insert at Cursor”
- **历史菜单加「再次插入」**：复用 `_last_text`，按当前前台应用的 bundle id
  走 `route_for` 再 `inserter.deliver`，**不写历史、不记账**——点两下不会多两条。
  没有上一段文字时置灰（`set_callback(None)`）。不加全局热键
- **面板标题只读全局 `output_mode`**，改成读本次目标的 `route_for` 结果：
  Terminal 显示「仅复制」，没有路由的 bundle 才退回全局模式。标题与投递
  从此同一处判断，不再说一套做一套。路由仍是 bundle id 精确匹配，不做模糊匹配
- 测试：`test_inserter` 5 → 8，`test_routing` 12 → 23

### Fixed（重建指纹含路径 → 每次 install 都换 cdhash）

- **`.build-stamp` 里放了解析后的解释器路径**。uv 升级 patch 版会多出一个目录
  （`cpython-3.10-macos-...` → `cpython-3.10.22-macos-...`），同一份二进制、
  路径却变了 → 指纹永远对不上 → **每次 `install` 都重建 → cdhash 每次变
  → 辅助功能授权每次失效**。这是「授权完又失效」的最后一块
- 改为对**二进制内容**取 sha256，不含路径：`版本|解释器sha|sitecustomize sha`。
  实测连跑三次 install，cdhash 稳定在同一值
- 补 4 条断言锁住不变量：必须 `shasum "$py_src"`、不得拼路径、必须含
  sitecustomize、不得含 `guide.sh`（那会让每次改脚本都换 cdhash）
- 需强制重建时用 `THISTELLES_REBUILD=1`，不靠改指纹间接达成
- 测试 167 → 174

### Fixed（辅助功能授权"开了也不生效"的根因）

- **`guide.sh install` 每次 `rm -rf` 整个 `.app`** → 新 cdhash → 系统设置里那条
  辅助功能授权立刻失效。用户「移除再添加」多少次都没用，下次 install 又废掉。
  而 `.app` 里**不含业务代码**（代码在 site-packages，包外），只有 Python 运行时 +
  图标 + 静态 sitecustomize，内容本可不重建。
  已改为**幂等**：只有运行时路径/版本变了、或签名损坏才重建。实测连跑两次
  install，cdhash 稳定不变
- **doctor 用子进程查 AX**：那是 doctor 从当前 shell 起的进程，会继承宿主终端
  （Orca / Warp）的辅助功能授权，于是在应用自己没权限时也报 True。
  现在只信 TCC 的 csreq + 应用自己的 hotkey 日志
- **「下一步」对授权问题给错指令**：原先一律说 `bash guide.sh install`，
  但重装只会在重建时换 cdhash，让授权再失配一次。现在按失败类型分流
- **hotkey ready 后仍报失败**：`ax_trusted` 只在失败分支写，用它判断当前状态会
  永远停在 False。改以 `hotkey: ready` 为准
- 测试 161 → 167

### Fixed（`.app` 启动即退出，回归）

- **`.app` 从 LaunchServices 启动时立刻退出**，stderr 是
  「thistelles: 没有找到 /Applications/Thistelles.app」——`.app` 明明在磁盘上。
  根因是上一版加的守卫把「**已经在 bundle 内**」和「**没有 .app**」混成一个 bool：
  `_forward_to_bundle()` 在已有 bundle 身份时返回 False，守卫就当没装，`return 1`，
  `main()` 从不执行，菜单栏与热键代码走不到
- 拆成 `_in_bundle()` 独立判断；已在 bundle 内直接进 `main()`
- 补 3 条测试。其中 `test_bundle_path_reaches_main` 验证「bundle 分支先于没装报错」，
  删掉该分支会立刻转红
- doctor 增加输出：签名完整时额外提示 TCC 的 csreq 可能仍指向旧 cdhash
  （用户库 TCC.db 不含 Accessibility，读不到就明说，不静默）

### Added（按词/字边界编辑）

- **⌥⌫ 按词或字删一段**（`thistelles/tok.py`）：中文按字、英文按词、
  标识符整段、运算符和标点各自成段。**没用 BPE 分词器**——中文无空格，
  BPE 会把一个词切成 1-3 个 token，删一次留半截字；英文会切成 run+ning，
  删一半得到 run。判据是「删完剩下的是不是一个人会写出来的东西」。
  普通 ⌫ 仍交回 NSTextView（光标位置与选区行为不能坏）
- **Tab 逐段接受补全**：Tab 一次接一个词/字，连按逐个接；**Shift+Tab 一次接完**
  （原来的行为）。逐段接受时 `_suffix` 会跟着重算，所以连按是连续的
- 测试 142 → 158。Tab 那条第一版只检查 `tok.next_unit` 出现在源码里，
  把 `full[:cut]` 改成 `full` 时照样绿；改成 AST 检查「存在只接前 cut 个字符的切片」
  后能抓住了（两个方向都用变异验证过）

### Fixed

- **`guide.sh doctor` 在未安装时跑不完**：`set -e` 让它在「依赖检查」后中断，
  而那正是用户最需要结论的时刻。三处 `$(...)` 缺 `|| true`（辅助功能、热键日志、
  麦克风状态），现在每条检查独立失败、互不连坐
- **`doctor` 缺 uv 时裸报 `uv: command not found`**：bash 错误与体检结论混在一起，
  用户会以为应用坏了。现在识别为一条明确 ❌ 并给出安装命令
- **未安装时把「没装」误报成「缺依赖」/「未授权」**：`_tpython` 必然失败，
  逐个 import 只会指向错误的下一步（去装依赖、去系统设置找一个不存在的应用）。
  现在这两项在未安装时跳过并标注
- **`doctor` 打出 `安装=da39a3ee`**：未安装时 `_stamp_pkg` 读到不存在的路径，
  `shasum` 收到空输入，吐出空串的 SHA1 前缀——那看起来像真版本号。现在跳过对比
- **`doctor` 有 fail 却不给下一步**：现在按顺序列出「先做什么」，
  且 uv 缺失时把它排在 `install` 之前（否则用户会白跑一次）
- **装完 `.app` 启动即崩**（`init_fs_encoding` / `No module named 'encodings'`）：
  `_make_app` 只拷了解释器二进制，没拷标准库——uv 的 standalone CPython 靠
  **相对 `sys.executable`** 定位 `lib/python3.x/`，离开原目录就找不到。
  `__PYVENV_LAUNCHER__` 救不了：它在解释器初始化**之后**才生效，
  而崩溃发生在 `init_fs_encoding`，比它更早。修法：连标准库一起拷进
  `Contents/lib/`，体积 0 → 约 30MB，换来 bundle 自包含
- **`set -e` 陷阱**：`$(ls -d ... | head -1)` 在管道提前关闭时返回非零，
  会让整个命令替换失败；改为 for 循环逐个探测

- **装完 `.app` 启动即崩**：`Fatal Python error: init_fs_encoding` /
  `ModuleNotFoundError: No module named 'encodings'`。根因是 `_make_app` 只拷了
  解释器二进制，没拷标准库——uv 的 standalone CPython 靠**相对 `sys.executable`**
  定位 `lib/python3.x/`，二进制一离开原运行时目录就找不到。
  `__PYVENV_LAUNCHER__` 救不了：它在解释器初始化**之后**才生效，
  而崩溃发生在 `init_fs_encoding` 阶段，比它更早
- 修法：连 `lib/python3.x` 一起拷进 `Contents/lib/`，让相对路径重新成立。
  体积从 0 增到约 30MB（二进制 14MB + 标准库 30MB），换来 bundle 自包含
- 顺手修一个 `set -e` 陷阱：`$(ls -d ... | head -1)` 在管道提前关闭时返回非零，
  会让整个命令替换失败；改为 for 循环逐个探测

### Added（投递路由与焦点恢复）

- **按前台应用覆盖投递方式**：`config.app_routes` 用 bundle id 精确匹配，
  查到就覆盖全局 `output_mode`，查不到退回默认。预置三条依据是「粘错了会出事」：
  终端只复制不粘贴（自动回车有风险）、VSCode 走粘贴。
  `config.route_for()` 是唯一判据，不做模糊匹配——把话粘进密码框的代价太大
- **焦点恢复改为 pid 优先**：`_capture_target` 额外记 `front_app_pid()`，
  `_activate_target` 先按 pid 精确找，pid 死了才降级到 bundle。
  旧实现只按 bundle 遍历，同应用多实例时会激活错的窗口，且失败只 `logger.debug`
  —— 用户看到的是「投递没了」却查不到原因。现在失败打 `logger.warning`
- 测试 130 → 142。焦点那两条用 AST 而非文本匹配：
  `if False and pid:` 这类短路能让字符串检查照样通过（实测过）

### Fixed

- `config.py` 里 `OUTPUT_MODES` / `HOTKEY_MODES` 各定义了两次，删掉重复

### Added

- **README 补 uv 安装命令**：此前只写「需要 uv」而不给命令，用户卡在第一步。
  中英两份都补了 Homebrew 与官方脚本两种方式，并写明 Python ≥ 3.10 由 uv 管理
- **`guide.sh install` 的缺 uv 提示可执行**：从一行 URL 改为带安装命令与验证步骤的多行说明
- **`tests/test_guide.py`（12 条）**：此前 `guide.sh` 零测试，这是它反复出问题的原因。
  覆盖语法、缺 uv 时的 doctor 行为、install 提示、README 必含项

## [0.12.0] - 2026-08-23

### Fixed

- **Hotkey press crashed the whole app (SIGTRAP)**: pynput's darwin backend
  calls TSM/HIToolbox APIs from its listener thread, which newer macOS
  enforces as main-thread-only (`dispatch_assert_queue_fail`). Replaced with
  a Quartz CGEventTap layer (`hotkeys.py`) that only touches CGEvent fields
- **Toggle mode behaved like push-to-talk**: the release callback was wired
  unconditionally, so key-up queued `ptt_up` and stopped the recording right
  after key-down started it; now wired only in ptt mode, with consumer-side
  mode gating as defense in depth (dispatch regression tests added)
- Hotkey stopped working entirely after repeated settings changes: the tap
  was destroyed/recreated per change until macOS refused creation; replaced
  by one persistent tap updated in place (`update_hotkey`)
- Settings popup selection never matched stored values for float-normalized
  keys (silence auto-stop / idle unload displayed defaults while behaving
  differently): numeric-tolerant matching via `config.values_match`
- Idle-unload changes took effect only after the next transcription:
  `apply_config` now reschedules the timer immediately (`apply_idle_unload`)
- History pin dialog raised `NameError` on leftover dead code
- Settings window opened behind other apps: temporary activation-policy
  promotion + floating window level + `orderFrontRegardless`
- Hotkey re-record capture required window focus and leaked keystrokes;
  capture now runs through a global swallowing event tap (focus-independent)
- Second launch could reuse freed window state (`releasedWhenClosed=false`);
  stale `_capture_listener` cleanup removed from `_cleanup`
- Startup progress-bar noise from huggingface_hub/mlx suppressed
  (`HF_HUB_DISABLE_PROGRESS_BARS` / `TQDM_DISABLE`); real downloads still
  show progress
- Accessibility check silently degraded on missing ApplicationServices
  binding: dependency declared explicitly, failures logged loudly

### Added

- Custom dictionary: hotwords merged into `corrections.md` - `- wrong -> right`
  deterministic replacement plus bare terms injected as recognition context;
  Settings exposes a single entry point (legacy hotwords files no longer read)
- Display language setting - UI text Chinese/English independent of
  recognition language, applies immediately
- Launch-at-login checkbox in Settings (replaces guide.sh login command)
- Accessibility status row in Settings with one-click authorization jump;
  formal AX permission request at startup so the app registers in the list
- "Restore default" button for the record hotkey
- Build fingerprint in startup log (`build=xxxxxxxx`) to verify running code
- CLI to .app forwarding when launched without bundle identity
  (`THISTELLES_FORCE_CLI=1` opts out)
- `guide.sh doctor` self-diagnosis command: version drift, process/instance
  count, dependency integrity, accessibility grant, hotkey registration state,
  microphone permission, bundle identity and icon declaration - each historical
  incident class is now a checkable item
- Structural wiring tests (pure AST, platform-neutral): i18n key parity,
  popup value-table registration, apply_config branch coverage against
  DEFAULTS, and settings action-selector existence

- App icon composed at build time from the mic glyph onto a rounded plate;
  interpreter binary copied into the bundle (with its libpython) so TCC
  prompts show Thistelles instead of Python3.12

### Changed

- guide.sh overhauled: arrow-key hierarchical TUI (up/down move,
  right/Enter enter, left/Esc back), commands consolidated to
  install/uninstall/models; uninstall distinguishes half (keep models & data)
  vs full wipe with confirmation; non-interactive calls default to half
- Main menu reduced to a three-state primary button (start / stop /
  transcribing-cancel) plus history, settings and quit
- pynput dependency removed in favor of pyobjc-framework-Quartz and
  pyobjc-framework-ApplicationServices

## [0.11.0] - 2026-08-22

### Fixed

- Settings window crashed on open (`objc.BadPrototypeError`): helper builders
  moved to module level so the NSObject subclass only exposes ObjC-conforming
  selectors; removed invalid `setValue_` calls on radio buttons
- Microphone popup now carries its value table (selection previously no-op)

### Changed

- Hotkey display symbols follow macOS HIG order (⇧⌃⌥⌘) regardless of how the
  combination was recorded

## [0.10.0] - 2026-08-22

### Added

- Native settings window (设置…): all configuration in one panel with
  immediate effect — hotkey recorder with live symbol feedback (Esc to cancel),
  output/language/precision/quantization/mic device/history/idle-unload/
  silence-stop controls; replaces the nested settings submenus
- Deterministic correction layer (`corrections.md`): `错误 → 正确` pairs applied
  after transcription — the reliable "improves with use" path identified by
  research (Whisper has no input-method-style model learning)
- Hotword file migrated from txt to Markdown (`hotwords.md`), auto-migrated
- Notification authorization requested at startup; delivery failures logged
  instead of silently dropped (root cause of "no popup" reports: the
  UserNotifications framework was never a dependency and requires bundle
  context + granted authorization)
- Recording prevents idle system sleep

### Changed

- Menu slimmed to actions only: 开始/停止、放弃本次录音(动态)、取消转写(动态)、
  历史记录、设置…、退出 — all configuration moved into the settings window
- GitHub link moved from menu into settings window

### Fixed

- Pin-by-number race when a recording completed while the pin dialog was open
  (dialog now carries a snapshot of the list it displayed)

## [0.9.1] - 2026-08-22

### Added

- Wheel metadata now embeds the full README as long description
  (PyPI / `pip show` / GitHub Release page render rich text)

## [0.9.0] - 2026-08-22

### Added

- Microphone device selection: Settings → 麦克风设备 lists input devices;
  selection persists and applies to the next recording (auto-fallback to the
  system default if the chosen device fails or is unplugged)
- Quantized Max model option (`model_variant: q4`, ~800MB vs 1.6GB fp16)
- Recognition languages beyond zh/en: auto, ja, ko, de, fr, es, ru, pt
  (UI text remains 中/English)
- First-run permission guidance: startup check for Accessibility/Microphone
  authorization with a guidance notification
- GitHub repository link in the menu
- History entries show full text as a hover tooltip
- `uv.lock` committed for reproducible builds

### Fixed

- Pin-by-number race: opening the pin dialog snapshots the list, so a recording
  completing while the dialog is open no longer shifts the numbering

### Changed

- Recording prevents idle system sleep (display may still turn off)

## [0.8.1] - 2026-08-22

### Added

- Metal warmup at startup: kernels compile during preload so the first real
  dictation hits the hot path
- Idle model unloading (`model_idle_unload_min`, default 30): releases ~1.6GB
  of weights plus Metal buffer cache after idle time; auto-reloads on next use
- Memory observability: metal cache size logged on unload

## [0.8.0] - 2026-08-22

### Changed (BREAKING)

- **Single-engine architecture**: MLX (Metal GPU) is now the sole transcription
  engine; removed CTranslate2/faster-whisper fallback and its dependency
- Requires Apple Silicon M1+ — Intel Macs are no longer supported
- Max precision mode uses large-v3-turbo (~1.6GB); full large-v3 fully retired
- `engine` config key removed; model prefetch shrunk from ~4.5GB to ~1.8GB

### Removed

- `beam_size` plumbing and ct2-only progress reporting
  (mlx has no incremental segment output)

### Fixed

- Cancel requested before transcription starts now short-circuits immediately

## [0.7.0] - 2026-08-22

### Added

- GitHub productization: bilingual README (中文 / English), CI test workflow,
  tag-triggered release workflow, issue templates, CONTRIBUTING guide,
  and ADR decision records
- Settings menu shows the running version (greyed row)
- CT2 engine reports transcription progress as a percentage in the menu title

### Changed

- Waveform overlay now appears on the display where the mouse is located
- History search filter auto-clears when a new recording lands, so fresh
  entries are never hidden by an active filter

### Fixed

- Search/pin dialogs no longer freeze the whole app while open — osascript
  moved to a background thread with results dispatched through the event queue

## [0.6.0] - 2026-08-22

### Added

- History: keyword search via dialog, filtered menu view with one-click "Show All" reset
- History: pin/unpin by list number — pinned entries float to top and survive the history limit
- History: export all entries to a timestamped text file in ~/Downloads (revealed in Finder)
- App icon: multi-size icns generated from the microphone template asset
- Log rotation: app.log bounded at ~3MB (1MB × active + 2 backups)

### Changed

- History menu now lists entries numbered for pin reference

## [0.5.1] - 2026-08-22

### Added

- Model download dual-source redundancy: automatic hf-mirror fallback when the default
  HuggingFace endpoint fails; mirror path forces Xet off (CAS not proxied)
- `guide.sh prefetch` now fetches both engines' high-accuracy models
- Waveform overlay shows live recording duration
- Optional silence auto-stop (`auto_stop_silence_s`, 0 = off)
- Max recording duration cap (`max_record_s`, default 600s)
- Test suite: `bash guide.sh test` — 30 cases covering config validation,
  output-mode gating, engine dispatch/fallback, cancel short-circuit, silence trim

### Fixed

- Clipboard-only mode no longer pastes into the focused app (CGEvent fired before mode gating)
- Negative numeric config values fall back to defaults instead of clamping to 0
  (which would have silently enabled unlimited recording)

## [0.5.0] - 2026-08-22

### Added

- MLX transcription engine (Apple Metal GPU) alongside CTranslate2, selected by
  `engine` config (`auto` / `mlx` / `ct2`) with automatic fallback on failure
- Max precision mode uses large-v3-turbo under MLX (~8x faster than CPU large-v3)
- Silence trimming before MLX inference compensates its missing VAD filter

### Changed

- Engine swap contained in transcriber module; public API unchanged

### Fixed

- mlx-whisper rejects beam_size (greedy-only decoder) — parameter no longer forwarded
- Corrected MLX model repo ids (`whisper-base-mlx`, not `whisper-base`)

## [0.3.0] - 2026-08-22

### Added

- Transcription quality pack: VAD filter + `condition_on_previous_text=False`
- Push-to-talk mode: hold hotkey to record, release to transcribe
  (`_ComboListener` tracks full-combo press/release edges); switchable in Settings → 按键模式

## [0.2.0] - 2026-08-22

### Added

- Cancel from Settings menu: discards an active recording, or cancels a running
  transcription between whisper segments
- Automatic language detection (`Auto` in language menu) with zh simplified conversion
- Hotwords: editable `~/.voice-input/hotwords.txt` plus zero-maintenance context
  inheritance from the previous transcript's tail (whisper initial_prompt)

### Changed

- Starting a new recording is throttled while the previous clip is still transcribing

### Fixed

- `_start_hotkey` no longer crashes the app when pynput registration fails

## [0.1.x] - 2026-07-24 → 2026-08-22

### Added

- Custom global hotkey capture UI (Settings → 设置快捷键…), default changed to `⌘⇧'`
- Direct text insertion at cursor via synthetic ⌘V (inserter module), three output
  modes: paste / paste-and-keep / clipboard only
- `/Applications/Thistelles.app` bundle (`guide.sh app`) with stable Accessibility identity
- Launch-at-login management (`guide.sh login enable|disable|status`)
- Single-instance lock preventing duplicate hotkey listeners
- Startup exception guards with structured logging

### Fixed

- Ghost-process accumulation across reinstalls (`_kill_app` matches real process cmdline)
- Reinstall flow no longer exits early under `set -euo pipefail`

---

## 附 · 关键设计决策速览

> 原 `docs/adr/` 三篇决策记录的核心结论（v0.9.0 起并入本文档，独立文件已移除）。

### 单引擎 MLX（Metal GPU）

- CTranslate2 在 Apple Silicon 上仅 CPU 执行（无 Metal 支持），152s 录音需等 ~105s；
  MLX + large-v3-turbo 实测快约 8 倍且标点更完整 → 移除 CT2 兜底与 faster-whisper 依赖
- 代价：仅支持 Apple Silicon M1+；转写中途取消在完成后生效；mlx 仅贪心解码

### 输出三分法（paste / both / clipboard）

- 光标插入机制 = 写剪贴板 → 合成 ⌘V → 延迟还原原剪贴板，依赖辅助功能权限
- 粘贴动作必须先经模式门禁再执行；无权限时自动降级 clipboard，不丢文本
- 三种模式的触发矩阵由单元测试锁定（tests/test_inserter.py）

### 分发形态与权限身份

- `guide.sh app` 生成手工 .app bundle：系统授权绑定应用本体，一次授权跨重装有效
- 进程终止以安装路径为锚点匹配；应用内 flock 单实例锁双保险
- 已知取舍：.app 依赖 uv tool 环境存在；卸载脚本会同步清理 .app 与登录项
