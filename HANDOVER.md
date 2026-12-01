# 交接：Thistelles 辅助功能 / 热键问题

写给接手者。**不要相信任何未经命令验证的结论**——这份文档存在的原因，就是前一位（我）在诊断中反复给出过错误归因。

---

## 一句话现状

`.app` 能装、能启动、签名验证通过，但**热键注册失败**。最后一次实测证据指向「应用进程内 `AXIsProcessTrusted` 返回 False」。

**但这个结论本身可能已经过期**，因为最后几次诊断互相矛盾（下面「我犯过的错」一节有清单）。

---

## 仓库与环境

| 项 | 值 |
|---|---|
| repo | `~/Self/Thistelles` |
| 分支 | `main`，**全部改动未提交** |
| 测试 | 158 passed（`/tmp/tt-venv/bin/python -m unittest discover -s tests`） |
| venv | `/tmp/tt-venv`（临时创建，装了 numpy；系统 python 是 3.9，**跑不了**这个项目——需要 3.10+） |
| uv | `/opt/homebrew/bin/uv` |
| 应用 | `/Applications/Thistelles.app` |
| 数据 | `~/.voice-input/`（config.json / ledger.json / phases.json / app.log） |

**注意**：系统 `python3` 是 3.9，源码用了 `str | None` 语法会直接语法错误。必须用 `/tmp/tt-venv/bin/python` 或 uv 环境的 python。

---

## 症状

```
$ grep "hotkey:" ~/.voice-input/app.log | tail -3
21:34:43 [INFO] hotkey: syncing cmd+shift+' (mode=toggle)
21:34:43 [ERROR] hotkey: CGEventTapCreate failed — ax_trusted=False bundle=com.thistelles.app listen_only=False mask=0x1c00 listenOnly_probe=ok empty_mask_probe=ok
21:34:43 [ERROR] hotkey: failed to register (accessibility?) — 系统设置→隐私与安全性→辅助功能 需勾选本应用
```

系统设置里 **Thistelles.app 的辅助功能开关是开的**（用户截图确认过）。

---

## 已确认的事实（每条都有命令可复现）

### 1. 签名完整性现在是通过的

```bash
$ codesign --verify --deep --strict /Applications/Thistelles.app; echo $?
0
$ find /Applications/Thistelles.app -name "*.pyc" | wc -l
0
$ codesign -dv --verbose=4 /Applications/Thistelles.app 2>&1 | grep ^CDHash=
CDHash=aa39e0af671a1dd7dcbf922ee3a397bece018493
```

签名**曾经**被破坏过：应用启动时往 `Contents/lib/python3.10/` 写 109 个 `.pyc`，导致 `a sealed resource is missing or invalid`。

已修：安装时把 `Contents/lib` 设为只读（`chmod -R a-w`），Python 写不进去。

**为什么 `PYTHONDONTWRITEBYTECODE` / `PYTHONPYCACHEPREFIX` 不管用**：这两个变量由 `LSEnvironment` 注入，但 Python 在**解释器引导阶段**就编译 `encodings` 等模块，那时它们还没生效。实测进程环境里有这两个变量，`sys.dont_write_bytecode=True`，pyc 照样写。

### 2. 同一个二进制，两种启动方式，AX 信任结果不同

这是最关键的矛盾点：

```bash
$ V="$(uv tool dir)/thistelles"
$ __CFBundleIdentifier=com.thistelles.app __PYVENV_LAUNCHER__="$V/bin/python3" \
    VIRTUAL_ENV="$V" /Applications/Thistelles.app/Contents/MacOS/PythonRuntime \
    -c "from thistelles.hotkeys import _ax_trusted; print(_ax_trusted())"
True
```

而从 LaunchServices（`open -n`）启动，应用日志里是 `ax_trusted=False`。

**两者用的是同一个二进制、同一个 bundle id。** 差异只在进程的 TCC 上下文。

**这一条没有得到解释。** 可能是：
- 从 shell 跑时继承了终端（Warp）的辅助功能授权；
- 或者 TCC 对 LaunchServices 启动的进程有额外校验（cdhash 精确匹配）。

### 3. `listenOnly_probe=ok` 说明权限在

`CGEventTapCreate` 用 `kCGEventTapOptionListenOnly` 能成功，用 `kCGEventTapOptionDefault` 失败。

这排除了「完全没有辅助功能权限」——listenOnly 也需要授权。所以更像是「有部分权限，但不能主动拦截事件」。

**这条线索前一位没有跟进，建议你从这里查。**

### 4. 用户之前测的不是 `.app`，是 CLI

用户截图里日志显示 `bundle=dev.warp.Warp-Stable`——那是 **Warp 终端**的身份，不是 Thistelles。因为用户直接跑了 `thistelles` 命令，而当时 `.app` 不存在，CLI 自己跑起来了。

已修：`thistelles` 在没有 `.app` 时现在会明确报错退出（`thistelles/cli.py`），除非设 `THISTELLES_FORCE_CLI=1`。

---

## 我犯过的错（按时间）

接手者请把这一节当反面教材，避免重走。

| # | 错误结论 | 实际情况 | 怎么纠正的 |
|---|---|---|---|
| 1 | 「cdhash 每次重装都变，所以授权失效」 | cdhash 变是因为 `.pyc` 写进了 bundle，不是签名本身 | 发现 `codesign --verify` 失败 |
| 2 | 「加 `PYTHONPYCACHEPREFIX` 就修好了」 | 引导阶段的 pyc 不受这个变量控制 | 实测 109 个 pyc 照样生成 |
| 3 | 「签名完整性修好了」 | 当时验证通过，但下次启动又坏 | 因为只读是后加的 |
| 4 | 「`ax_trusted=True`，所以不是授权问题」 | 那是从 shell 跑的结果，不是 LaunchServices | 两处证据矛盾，未解决 |
| 5 | 「应用在跑」（多次） | `pgrep -fl` 返回空；`ps aux \| grep -c` 匹配到了 grep 自己 | **必须用 `pgrep -fl "Thistelles"`，不要用 `ps aux \| grep -c`** |

**第 5 条尤其要小心**：前一位多次误报「进程在跑」，导致基于错误前提做诊断。

---

## 当前未提交的改动（14 个文件）

```bash
$ git status --short
 M CHANGELOG.md
 M README.en.md
 M README.md
 M guide.sh
 M tests/test_wiring.py
 M thistelles/cli.py
 M thistelles/config.py
 M thistelles/hotkeys.py
 M thistelles/main.py
 M thistelles/palette.py
?? tests/test_guide.py
?? tests/test_routing.py
?? tests/test_tok.py
?? thistelles/tok.py
```

按功能分组：

| 组 | 文件 | 状态 |
|---|---|---|
| **A. 安装链路** | `guide.sh`、`cli.py`、`tests/test_guide.py` | 已修（uv 提示、doctor 自相矛盾、`.app` 缺标准库、pyc 破坏签名、CLI 身份误导） |
| **B. 投递路由** | `config.py`、`main.py`、`tests/test_routing.py` | 已修（按 bundle id 覆盖 output_mode） |
| **C. 焦点恢复** | `palette.py` | 已修（pid 优先，bundle 降级） |
| **D. token 编辑** | `thistelles/tok.py`、`palette.py`、`tests/test_tok.py` | 已做（⌥⌫ 按词删、Tab 逐段接受） |

**测试 158 全绿**，但 GUI 层（`main.py` / `palette.py` / `settings_window.py`）仍是 0% 覆盖。

---

## 建议的排查顺序

### 第 1 步：确认当前是不是真的没在跑

```bash
pgrep -fl "Thistelles"    # 空 = 没跑
```

**不要用 `ps aux | grep -c`。**

### 第 2 步：复现「两种启动方式的 AX 差异」

```bash
V="$(uv tool dir)/thistelles"
# 方式 A：shell 直跑
__CFBundleIdentifier=com.thistelles.app __PYVENV_LAUNCHER__="$V/bin/python3" \
  VIRTUAL_ENV="$V" /Applications/Thistelles.app/Contents/MacOS/PythonRuntime \
  -c "from thistelles.hotkeys import _ax_trusted; print('shell:', _ax_trusted())"

# 方式 B：LaunchServices
pkill -f Thistelles; sleep 2
open -n /Applications/Thistelles.app; sleep 8
grep "ax_trusted" ~/.voice-input/app.log | tail -1
```

如果 A=True、B=False，这个问题就是 **TCC 上下文差异**，不是代码。

### 第 3 步：查 listenOnly 与 default 的差异

日志里 `listenOnly_probe=ok` 而 default 失败。这两者的区别只在能否**主动拦截并吞掉**事件。

可能方向：
- 某些 macOS 版本对 ad-hoc 签名应用限制「主动拦截」（需要正式签名）；
- 或者辅助功能授权只给了「监听」不给「拦截」。

**建议实际验证**：临时把 `_sync_hotkey` 改成 `listen_only=True`，看热键是否能「感知到」但不吞事件。这能区分「完全没有权限」与「权限不足以下沉事件」。

### 第 4 步：如果确认是 TCC 条目问题

让用户做（我们做不了）：

```
系统设置 → 隐私与安全性 → 辅助功能
1. 选中 Thistelles → 点 − 移除
2. 点 + → 选 /Applications/Thistelles.app
3. pkill -f Thistelles; open -n /Applications/Thistelles.app
```

**这一步用户可能已经试过。** 如果试过仍失败，说明不是条目刷新问题，回到第 3 步。

---

## 关键代码位置

| 位置 | 作用 |
|---|---|
| `thistelles/hotkeys.py:104` | `_BaseTap`，`CGEventTapCreate` 在 `start()` |
| `thistelles/hotkeys.py:112` | `_tap_failure_details()`——失败时会打出 ax_trusted / bundle / 两个 probe 结果 |
| `thistelles/hotkeys.py` `_ax_trusted()` | 直接调 `AXIsProcessTrustedWithOptions` |
| `thistelles/main.py:288` | `_sync_hotkey` 在 `threading.Timer` 里跑（延迟 1 秒） |
| `guide.sh` `cmd_doctor` | 体检，含签名完整性与 cdhash |
| `guide.sh` `_make_app` | 打包：拷二进制 + stdlib、设只读、签名 |

---

## 不要做的事

| 不要 | 原因 |
|---|---|
| 不要用 `PYTHONPYCACHEPREFIX` / `PYTHONDONTWRITEBYTECODE` 解决 pyc 问题 | 引导阶段不生效，实测过 |
| 不要相信「进程在跑」的 `ps aux \| grep -c` | 会匹配到 grep 自己 |
| 不要在系统 python 3.9 下跑测试 | 语法都过不了 |
| 不要为了让测试绿而改测试 | 前一位有过这个倾向，repo 里的 `test_wiring.py` 是很好的守卫样例 |
| 不要直接提交这 14 个文件 | 里面的 A–D 四组改动与热键问题**无关**，热键问题没解决前提交会把两件事混在一个 commit 里 |

---

## 一句话给你

**A–D 四组改动是好的、有测试的、可以单独提交。热键问题独立于它们，且原因未定。**

前一位在热键问题上花了太多轮次在错误归因上（见「我犯过的错」）。建议你**先用第 2 步的两个命令确认矛盾是否还在**，再决定往哪查——不要接着前一位的结论往下推。
