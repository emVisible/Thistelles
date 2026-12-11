# 表单填充：系统设计

日期：2026-12-10
状态：设计草案。**未动代码。**
前置调研：[form-fill-research.md](form-fill-research.md)

---

## 0. 一句话

**表单不是新功能，是模板的第二种交付方式。**

模板（template）增加一个可空的 `fields` 列：

- `fields = NULL` → 现在这种文本模板，填完一次粘贴；
- `fields = [...]` → 表单模板，填完按字段逐个投递（粘贴 + Tab）。

账号密码走同一张表、同一个菜单；**密码不进 SQLite**，只进 Keychain 或加密库。

---

## 1. 为什么不塞进片段

| | 片段（snippet） | 模板（template） | 表单（本设计） |
| --- | --- | --- | --- |
| 触发 | 打字时自动浮出 | 顶部菜单主动进入 | **同一个顶部菜单** |
| 生命周期 | 插入即结束 | 进入后继续填 | 进入后继续填 |
| 产物 | 一段文字 | 一段文字 | 多个字段的值 |
| 存储 | `snippet` 表 | `template` 表 | **`template` 表 + `fields` 列** |

片段的核心是「打完就走」，表单的核心是「有结构、要填」。把表单塞进片段会同时破坏两边的触发语义。
**融进模板是顺的；融进片段不是。**

---

## 2. 数据模型

### 2.1 只加一列

```sql
ALTER TABLE template ADD COLUMN fields TEXT;  -- NULL = 文本模板
```

现有 7 个模板不受影响；`all_templates()` 多读一列即可。

```json
[
  {"key": "username", "label": "账号", "kind": "text",    "value": "qa@example.com"},
  {"key": "password", "label": "密码", "kind": "secret",  "store": "keychain", "ref": "form:<id>:password"},
  {"key": "note",     "label": "备注", "kind": "text",    "prompt": true}
]
```

| 字段 | 含义 |
| --- | --- |
| `key` | 稳定标识；Keychain 的 account 用它 |
| `label` | 面板上显示的名字 |
| `kind` | `text` / `secret` |
| `value` | 非 secret 的默认值；secret 不放这里 |
| `prompt` | true = 每次留空，必须人填 |
| `store` | secret 的存放处：`keychain` / `vault` |
| `ref` | Keychain service 或 vault key |

**密码值永远不出现在 `template` 表、日志、通知、错误消息里。**

### 2.2 多账号怎么办

v1：一个账号一个模板（「GitHub · 工作号」「GitHub · 测试号」）。
v2 再抽 `credential` 实体给表单引用；现在不做，避免第一版就上关联表。

### 2.3 内置表单

只内置一个「登录 · 两组字段」的空壳，不预置任何站点和账号。
用户自己建，避免我们猜站点字段顺序。

---

## 3. 密码存哪：这是本设计最关键的一处

### 3.1 直接放 Keychain 的坑

Thistelles 现在是 **ad-hoc 签名**（`codesign --sign -`）。Keychain 的访问控制记录的是代码身份：

- ad-hoc 签名的「身份」= 这一次构建的 cdhash；
- 每次 `guide.sh install` 重建 → 新 cdhash → Keychain 认为是另一个应用；
- 结果是**每次重装后每个密码都弹一次钥匙串授权**，「Always Allow」不跨构建。

这不是猜的：同类问题在多个项目里有记录（见文末参考）。Thistelles 的 cdhash 还因为 stdlib 只读、pycache 清理等做过专门处理，不能再让 Keychain 把这条路推翻。

### 3.2 三个选项

| 方案 | 做法 | 优点 | 代价 |
| --- | --- | --- | --- |
| **A. 稳定签名 + Keychain** | 生成一张本地自签名代码签名证书（「Thistelles Local」），`guide.sh` 用它签，不再 ad-hoc | Keychain 与**辅助功能授权**都跨重建稳定；系统级、无主密码 | 需要一次性建证书并信任；用户会看到「未识别开发者」 |
| **B. 加密库 + 主密码** | SQLite 里存 AES-GCM 密文；密钥由主密码 scrypt 派生；启动解锁一次 | 不依赖签名；重装不弹窗；可备份 | 每次启动要输主密码；忘了不可恢复 |
| **C. ad-hoc + Keychain** | 直接用，接受每次重装弹窗 | 实现最少 | 每次重装 N 个密码弹 N 次；开发期不可用 |

**推荐 A，B 作为 A 失败的退路。** A 顺带解决「每次重建辅助功能授权失效」这个老问题，收益不止密码。

### 3.3 A 的落地形状（待 spike）

```
~/.thistelles/signing/
  thistelles-local.key
  thistelles-local.pem
  thistelles-local.p12
```

`guide.sh install`：

1. 没有证书 → 用 `openssl` 生成自签名证书，导入登录钥匙串（`security import`）；
2. `codesign --sign "Thistelles Local"` 而不是 `--sign -`；
3. `codesign -d -r-` 应显示 `identifier "com.thistelles.app" and certificate leaf...`，而不是 `cdhash H"..."`。

**必须先验证**：同一张证书签两次构建，Keychain 读同一个条目是否都不弹窗；辅助功能授权是否跨构建保留。

### 3.4 B 的形状（退路）

- `vault.json`（或 SQLite 表）：`salt`、`nonce`、`ciphertext`；
- scrypt（n=2^15, r=8, p=1）派生 32B key；AES-GCM 加密每条 secret；
- 启动后首次用密码时弹主密码；解锁后 key 只在内存，闲置 30 分钟清掉；
- 主密码不存、不写日志；忘记只能重设（旧密文不可解）。

---

## 4. 交互与触发

### 4.1 入口：现有模板菜单

```
⌘⇧; 呼出面板（空输入）
  → 顶部列表：会议纪要 / 代码审查 / [表单] GitHub · 工作号 / ...
  → ←→ 选，Enter 进入
```

- 表单项带 `[表单]` 前缀，和文本模板同列；
- 文本模板行为不变；
- 表单进入后不再编辑正文，而是弹一个**字段面板**。

### 4.2 字段面板

```
┌  GitHub · 工作号 ─────────────────┐
│  账号   [qa@example.com        ]  │
│  密码   [••••••••••••          ]  │
│  备注   [                      ]  │
│                                   │
│  ⏎ 填充    Esc 取消               │
└───────────────────────────────────┘
```

- `secret` 用 `NSSecureTextField`，没有「显示」按钮（要看就去钥匙串）；
- Tab 在字段间移动；Enter 投递；Esc 取消；
- 账号值可编辑；密码留空 = 用已存的那条，输入 = 覆盖并保存；
- 面板打开时记录目标 app 的 pid，投递前再确认一次。

### 4.3 投递

```
账号 → 写剪贴板 → ⌘V → 等 60ms → Tab
密码 → 合成键入（不走剪贴板）→ 等 60ms → Tab
备注 → 写剪贴板 → ⌘V
```

- **密码优先合成键入**（`CGEventKeyboardSetUnicodeString`），避免剪贴板；
- 如果目标字段拒绝合成键入（安全输入 / 某些网页），退到「concealed 剪贴板」：
  - 写入时加 `org.nspasteboard.ConcealedType`，主流剪贴板管理器会跳过；
  - 粘贴后 0.8s 内清空或恢复原剪贴板；
  - 设置里提供开关，默认允许退路，但每次退路都记一条「密码经过剪贴板」的审计（不记值）。
- 最后**不自动按 Return**；要提交由人按。设置里可开「最后按 Return」，默认关。
- 任一步前台 pid 变了 → 立即停止，通知「已填到第 N 个字段」。
- 字段之间有 60ms 延迟；可配 30–150ms，应对慢页面。

### 4.4 为什么密码不优先走剪贴板

1. 剪贴板管理器可能留存；
2. 某些终端/远程桌面会同步剪贴板；
3. 密码在剪贴板里停留的每一秒都是暴露面。
合成键入的代价是慢（每字符一个事件）和输入法/键盘布局问题；密码通常是 ASCII，风险可控。

---

## 5. 安全与威胁模型

| 面 | 处理 |
| --- | --- |
| SQLite | 只存账号、标签、Keychain ref；密码密文（方案 B）或完全不存（方案 A） |
| 日志 | 所有字段值在写日志前替换为 `***`；错误消息只带字段下标 |
| 通知 | 只说「填到第 N 个字段」，不带值 |
| 剪贴板 | 密码默认不走；退路用 concealed 类型并尽快清空 |
| 内存 | 密码读到后尽快用完；Python 字符串不可擦除，接受这个上限 |
| 屏幕 | 密码字段掩码；不做「显示密码」 |
| 同步/云 | 无。Keychain 随系统；vault 文件不进任何同步目录 |
| 重建 | 方案 A 稳定签名；方案 B 不依赖签名 |
| 审计 | 记录「哪个表单、哪次、成功/停在第几字段」，不记录值 |

**非目标**：密码生成、TOTP、浏览器扩展、跨设备同步、自动识别登录页。

---

## 6. 兼容性

| 目标 | 文本字段 | 密码字段 | 备注 |
| --- | --- | --- | --- |
| 原生 AppKit | 粘贴可靠 | 合成键入通常可行 | AX 直写可作为增强 |
| Chrome / Safari 网页 | 粘贴 + Tab 可靠 | 多数允许粘贴；部分站点拦截 | 需 spike |
| Electron | 同网页 | 同网页 | 安全输入可能拦截合成键入 |
| 终端 | 可投递，但不建议 | 不建议 | 不做特殊适配 |
| 自定义控件 / Canvas | 不支持 | 不支持 | 非目标 |

**Tab 顺序是用户责任**：进入前提示「光标放在第一个字段」。投递串位时用户能立刻看见并停止。

---

## 7. 任务拆分（确认后才进 Forge）

| ID | 任务 | 验收 | 里程碑 |
| --- | --- | --- | --- |
| P1 | 稳定签名 spike：自签名证书 + 两次重建 | Keychain 与辅助功能都不因重建失效 | M0 |
| P2 | 密码字段投递 spike：Chrome/Safari 本地表单 | 账号+密码按 Tab 顺序落位；剪贴板 1s 后无密码 | M0 |
| S1-T1 | `template.fields` 迁移与解析 | 旧模板 `fields=NULL` 行为不变；新表单可读 | M1 |
| S1-T2 | 字段面板（掩码、Tab、Enter/Esc） | 四个字段可填、可取消；密码不明文显示 | M1 |
| S1-T3 | 投递引擎（粘贴 / 合成键入 / Tab / 中止） | 三个字段填对；切走后停止并报下标 | M1 |
| S1-T4 | 模板菜单加 `[表单]` 项 | 表单与文本模板同列，Enter 进入正确分支 | M1 |
| S1-T5 | 密码存储（按 P1 结果选 A 或 B） | 重装后仍可读；日志/通知无值 | M2 |
| S1-T6 | 回归 | 756+ 条全过；新增表单/投递/安全测试 | M2 |

**P1、P2 不过，S1-T5 就换方案 B；两个都不过，这个功能不做。**

---

## 8. 需要你定的四件事

1. **签名**：接受一次性建本地自签名证书（方案 A，顺带修好辅助功能授权跨重建）吗？
2. **主密码**：如果走方案 B，能接受每次启动输一次吗？
3. **提交**：最后要不要自动按 Return？默认不按。
4. **多账号**：v1 用「一个账号一个模板」可以吗？

---

## 参考

- Electron safeStorage / ad-hoc Keychain prompt：https://mosaicbrowser.com/blog/secrets-leave-keychain
- Ad-hoc 与 Developer ID 的 Keychain 行为：https://github.com/nvmddev/sugarglider/blob/main/docs/signing.md
- Keychain ACL 与 cdhash：https://github.com/jdx/fnox/discussions/488
- Text Blaze Forms：https://blaze.today/guides/forms/
- HandyPaste `{{tab}}` 填表：https://handypaste.bypop.dev/docs/forms
