# 交接：Thistelles

写给接手者。**不要相信任何未经命令验证的结论**——这份文档存在的原因，是前一任（我）在诊断中反复给出过错误归因，每次都记在「我犯过的错」一节。

---

> **2026-12-10 稳定签名：** `.app` 现在用本地自签名证书 `Thistelles Local` 签（`~/.thistelles/signing/`，
> 登录钥匙串里有一条 codeSign 信任）。`codesign -d -r-` 的 designated requirement 是
> `identifier "com.thistelles.app" and certificate leaf = H"…"`，不再含 cdhash——**重建不会重置辅助功能授权，
> 也不会让 Keychain 每次弹窗**。`guide.sh install` 第二次起会跳过 bundle 重建。
> 如果证书丢了，`guide.sh install` 会重新生成一次，届时授权还会再重置一次。

## 表单填充（2026-12-10）

模板支持第二种交付：**表单**。

- 在模板编辑器里写 `密码：{{secret}}`，保存时自动生成 `fields`，菜单显示 `[表单]`
- 面板里 `{{secret}}` 渲染成 `••••••` 骨架；账号等 `{插值位}` 正常填
- 送出：文本 Cmd+V + Tab；密码合成键入，不走剪贴板；前台变了即停
- 密码只在 Keychain（service `com.thistelles.forms`）；⌥↩ 可重设；删表单会清密码
- 详细设计与任务：`docs/form-fill-system-design.md`、`docs/form-fill-blueprint.md`

**未做**：多账号、密码字段被目标拒绝时的 concealed 剪贴板退路、自定义字段类型（选择/勾选）。

> **2026-12-10 更新：** `main` 已到当天的提交（含 7 个交互修复与稳定签名）。uv 工具已重装（`uv tool install --reinstall .`），
> site-packages 与仓库逐文件一致（含 `style.py`）；重启应用后生效。
> 下面这一节写于 12-01，是当时的现状，不要当现在读；它后面的诊断记录同理。

## 一句话现状（2026-12-01）

**2026-12-01：`main` 在 `ac1c3b2`，和正在运行的程序一致。热键已经授权。** cdhash 是 `abf6dcc138aeb9989ab0ad48cf6f365d1d47a5b4`。不要再按下面的旧诊断去授权 `3718c06a` 或 `e174fbc6`。那一章在 11 月 30 日 22:59 结束，日志里是 `hotkey: ready`。

这版比投递收紧（`f7fc275`）多出来的，都在正在运行的应用里，没有重建 `.app`：面板里 ⌘C/⌘X/⌘V/⌘A/⌘Z、普通回车按住 0.4 秒才送出、全文末尾下键进历史、`;记号` 加空格展开片段、呼出和消失的短淡入淡出、灰色后缀只预测下一段。业务代码在 uv 工具的 site-packages 里，不在 `.app` 里。换行为用 `uv tool install --reinstall .`（在仓库根跑），不要跑会重签的安装。

下面从「唯一未完成的事：热键授权」起，是 11 月 30 日的诊断记录，不是现在的缺口。

```bash
$ git log --oneline -5
ac1c3b2 feat: 灰色后缀只预测下一个内容单位，不再接整句
7c6a3c2 Merge palette-motion into snippets: 空格展开 + 呼出/消失过渡
520e294 feat: 面板片段，分号记号按空格就地展开成模板
164634e feat: 面板与录音条的呼出/消失改成短 ease-out 过渡
fe3a254 feat: 上下键在全文末尾进历史，历史里不环绕
```

---

## 环境

| 项 | 值 |
|---|---|
| repo | `~/Self/Thistelles` |
| 分支 | `main` |
| 测试 | `cd ~/Self/Thistelles && /tmp/tt-venv/bin/python -m unittest discover -s tests` |
| venv | `/tmp/tt-venv`（临时，装了 numpy） |
| uv | `/opt/homebrew/bin/uv` |
| 应用 | `/Applications/Thistelles.app` |
| 数据 | `~/.voice-input/`（config.json / ledger.json / phrases.json / app.log） |

**系统 `python3` 是 3.9，跑不了这个项目**——源码用了 `str | None`，会直接语法错误。必须用 `/tmp/tt-venv/bin/python` 或 uv 环境的 python。

---

## 已结束的诊断：热键授权（2026-11-30，不是当前缺口）

### 症状

```
$ bash guide.sh doctor
✅ 已安装 thistelles 0.12.0
✅ 运行代码与源码一致
✅ 进程运行中
✅ 关键依赖完整
❌ 辅助功能授权指向旧 cdhash（当前 3718c06a6551）—— 开关是开的也不生效
❌ 热键注册失败（CGEventTapCreate 被拒）
```

系统设置里 Thistelles 的辅助功能开关**是开的**，但热键起不来。

### 原因（已定位到字节）

| | 值 |
|---|---|
| TCC 里授权的 cdhash | `e174fbc688f1a5793e0ddbd0904243b80577eec0`（2026-11-30 22:16:30 写入） |
| 当前二进制的 cdhash | `3718c06a655118c3c1d2832ce6fbe26a3dc5d3c2` |

**系统认为这是两个不同的应用。** 开关显示为开，但 csreq 不匹配。

### 为什么现在这只二进制是稳定的

之前 cdhash 每装一次就变，根因有四个（都已修，见下）。现在：

```bash
$ echo "N" | bash guide.sh install   # 第 1 次
==> Building /Applications/Thistelles.app (v0.12.0)
$ echo "N" | bash guide.sh install   # 第 2 次
==> Thistelles 无需重建（运行时与版本未变，cdhash 3718c06a 保持不变）
$ echo "N" | bash guide.sh install   # 第 3 次
==> 同上，仍是 3718c06a
```

**只要不改这三样，cdhash 就不会再变：**
- Python 解释器的字节
- `packaging/sitecustomize.py`
- `0.12.0` 这个版本号

### 需要 owner 做的（一步）

```
系统设置 → 隐私与安全性 → 辅助功能
1. 选中 Thistelles → 点 − 移除 → 确认列表里已没有它
2. ⌘Q 完全退出系统设置（不是关窗口）
3. 重新打开系统设置 → + 添加 /Applications/Thistelles.app → 打开开关
4. pkill -f Thistelles.app; open -n /Applications/Thistelles.app
```

做完后 `bash guide.sh doctor` 应显示 `✅ 辅助功能已授权（TCC 与运行进程一致）` 与 `✅ 热键已注册`。

**注意：不要在这之后重跑 `install` 的构建路径**（除非改了上面那三样）。重建会换 cdhash，授权又要重来。代码改动只影响 `site-packages`，不需要重建 `.app`。

---

## 本轮已修的问题（按根因，不是按症状）

### 1. 安装链路：`.app` 每次 install 都重建

```bash
# 原来是：rm -rf "$APP_BUNDLE"
```

而 `.app` 里**不含业务代码**（代码在 `site-packages`，包外）。内容本可不重建。

改为幂等：只有运行时/版本/sitecustomize 变了、或签名损坏才重建。强制重建用 `THISTELLES_REBUILD=1`。

### 2. 重建指纹含路径 → 每次都重建

指纹里放了**解析后的解释器路径**。uv 升级 patch 版会多一个目录：

```
cpython-3.10-macos-aarch64-none   ← 旧
cpython-3.10.22-macos-aarch64-none ← 新的，uv 自动建的
```

同一份二进制、路径变了 → 指纹永远对不上 → 每次 install 都重建。

改为对**二进制内容**取 SHA-256。指纹 = `版本|解释器sha256|sitecustomize sha256`（不含路径）。

### 3. 启动写 .pyc → 签名 seal 失效

启动瞬间往 `Contents/lib/python3.10/` 写 **109 个 .pyc** → `codesign --verify` 失败 → TCC 认为被篡改。

`PYTHONDONTWRITEBYTECODE` / `PYTHONPYCACHEPREFIX` **在解释器引导阶段不生效**（这两个变量由 `LSEnvironment` 注入，但 Python 编译 `encodings` 时还没读到它们）。

改为把 `Contents/lib` 设只读。

### 4. `.app` 启动即退出（我引入的回归）

守卫把「已经在 bundle 内」和「没有 .app」混成一个 bool：

```python
if _forward_to_bundle():   # 已在 bundle 内时返回 False
    return
if not 有_app:
    return 1               # ← .app 自己启动时也走到这里，main() 从不执行
```

拆成 `_in_bundle()` 独立判断。

### 5. doctor 用子进程查 AX → 误报「已授权」

```bash
_app_python -c '... accessibility_trusted()'   # 错
```

那是 doctor 从当前 shell 起的进程，**继承了宿主终端（Orca / Warp）的辅助功能授权**。应用自己没权限时也报 True。

改为只信两个来源：
- TCC 系统库里这条 entry 的 `csreq` 是否包含当前 cdhash
- 应用自己写的 `hotkey: ready` 日志

三种结果分开报：`unreadable`（sqlite 失败）/ `absent`（0 行）/ `stale`（csreq 不含当前 hash）。

### 6. `ax_trusted` 只在失败分支写

用它判断当前状态会永远停在 False——热键已经 `ready` 了 doctor 还报失败。

改为以 `hotkey: ready` 为准。空日志时报 `unknown`，**不默认 granted**。

---

## 本轮新增的功能

### 投递路由（按前台应用）

`config.app_routes` 用 bundle id 精确匹配，查到就覆盖全局 `output_mode`。

```json
"app_routes": {
  "com.apple.Terminal": "clipboard",
  "com.googlecode.iterm2": "clipboard",
  "com.microsoft.VSCode": "paste"
}
```

预置依据是「粘错了会出事」不是「这样更酷」：终端只复制不粘贴（自动执行有风险）、密码框走剪贴板（模拟 Cmd+V 在安全输入框会静默失效）。

`config.route_for()` 不做模糊匹配——把话粘进密码框的代价太大。

### 焦点恢复改用 pid

`_capture_target` 额外记 `front_app_pid()`；`_activate_target` 先按 pid 精确找，pid 死了才降级到 bundle。

旧实现只按 bundle 遍历：同应用多实例会激活错的窗口，失败只 `logger.debug`（用户看到「投递没了」却查不到原因）。现在失败打 `logger.warning`。

### ⌥⌫ 按词/字删，Tab 逐段接受补全

`thistelles/tok.py`：中文按字、英文按词、标识符整段、运算符各自成段。

**没用 BPE 分词器**——中文无空格，BPE 会把一个词切成 1-3 个 token，删一次留半截字；英文会切成 `run`+`ning`，删一半得到 `run`。判据是「删完剩下的是不是一个人会写出来的东西」。

`Tab` 一次接一个词/字（连按逐个接），`Shift+Tab` 一次接完（原行为）。

---

## 我犯过的错（反面教材）

| # | 错误结论 | 实际情况 | 怎么发现的 |
|---|---|---|---|
| 1 | 「cdhash 每次重装都变，所以授权失效」 | 变的是因为 `.pyc` 写进 bundle 破坏签名 | `codesign --verify` 失败 |
| 2 | 「加 `PYTHONPYCACHEPREFIX` 就修好了」 | 引导阶段不生效，109 个 pyc 照样生成 | 实测 |
| 3 | 「签名完整性修好了」 | 当时通过，下次启动又坏 | 只读是后加的 |
| 4 | 「`ax_trusted=True` 不是授权问题」 | 那是 shell 跑的结果，LaunchServices 是 False | grok 指出父进程授权被继承 |
| 5 | **「应用在跑」**（多次） | `pgrep -fl` 返回空；`ps aux \| grep -c` 匹配到 grep 自己 | 实测 |
| 6 | 「`listenOnly_probe=ok` 说明有权限」 | listenOnly 建端口不需要辅助功能权限 | grok 指出 |
| 7 | 「指纹加 guide.sh 更严谨」 | 那会让每次改脚本都换 cdhash，比原 bug 更糟 | 自己意识到 |
| 8 | 「`.app` 里的代码会随源码变」 | 代码在 site-packages，`.app` 里 0 个 .py | 实测 |

**第 5 条尤其要小心**：多次误报「进程在跑」，导致基于错误前提做诊断。

---

## 排查建议（如果授权后还有问题）

### 第 1 步：确认当前状态

```bash
pgrep -fl "Thistelles"                      # 空 = 没跑，别用 ps aux | grep -c
codesign -dv --verbose=4 /Applications/Thistelles.app 2>&1 | grep ^CDHash=
sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" \
  "select hex(csreq) from access where service='kTCCServiceAccessibility' and client='com.thistelles.app'"
```

系统库 `TCC.db` 同机用户可读，**不需要 sudo**。用户库那份只有 AppleEvents。

### 第 2 步：如果 `hotkey: ready` 但热键不响应

那才是真正需要查代码的情况。可能方向：
- `CGEventTapCreate` 的选项（`kCGEventTapOptionDefault` 需要主动拦截权限）
- runloop 线程

**此时的诊断入口**：`thistelles/hotkeys.py::_tap_failure_details()`，失败时会打出 `ax_trusted` / `bundle` / 两个 probe 结果。

### 不要做的事

| 不要 | 原因 |
|---|---|
| 用 `PYTHONPYCACHEPREFIX` 解决 pyc 问题 | 引导阶段不生效，实测过 |
| 用 `ps aux \| grep -c` 判断进程 | 会匹配到 grep 自己 |
| 在系统 python 3.9 下跑测试 | 语法都过不了 |
| 无条件 `rm -rf` 重建 `.app` | 必换 cdhash，授权必失效 |
| 把 `guide.sh` 算进重建指纹 | 每次改脚本都换 cdhash |
| 为了让测试绿而改测试 | `tests/test_wiring.py` 是很好的守卫样例 |

---

## 测试现状

```
$ cd ~/Self/Thistelles && /tmp/tt-venv/bin/python -m unittest discover -s tests
Ran 176 tests
OK
```

新增：`tests/test_guide.py`（30 条）、`tests/test_routing.py`（12 条）、`tests/test_tok.py`（16 条）。

其中值得注意的几条**用 AST 而不是字符串匹配**，因为字符串断言抓不住短路：

- `test_pid_branch_is_not_short_circuited`：`if False and pid:` 这类必须被抓到
- `test_tab_actually_advances_one_unit`：把 `full[:cut]` 改成 `full` 必须红
- `test_same_binary_different_path_yields_same_stamp`：真跑指纹公式

**GUI 层仍然是 0% 覆盖**（`main.py` / `palette.py` / `settings_window.py`），这是原始设计就接受的取舍，但 0.12.0 那 15 个 bug 全在这层。

---

## 一句话给你

**代码做完了，热键只差一次系统设置里的授权。** 授权后如果还有问题，从「第 2 步」开始查，不要接着我的结论往下推。
