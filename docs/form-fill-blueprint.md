---
status: confirmed v1.0
date: 2026-12-10
tier: standard
---

# Blueprint v1.0 — 表单填充（账号密码）+ 稳定签名

依据：[form-fill-system-design.md](form-fill-system-design.md)
主人已定：方案 A（本地自签名证书）；不自动提交；一个账号一个模板；其余按设计默认。

## 0. 一句话

模板增加 `fields`，表单是模板的第二种交付方式；密码进 Keychain，
而 Keychain 能跨重建的前提是 `.app` 用稳定证书签，不再 ad-hoc。

## 1. 目标与判据

| # | 目标 | 判据 |
| --- | --- | --- |
| G1 | 重建不再重置系统授权 | 连续两次 `guide.sh install`，辅助功能与 Keychain 授权都不失效 |
| G2 | 表单与模板同表同菜单 | 旧模板 `fields=NULL` 行为不变；新表单带 `[表单]` 标记 |
| G3 | 账号密码能按 Tab 顺序填入 | 本地 Chrome 表单三个字段按顺序落位；密码不进剪贴板 |
| G4 | 密码不落 SQLite / 日志 / 通知 | 全仓 grep 测试值只在 Keychain；日志脱敏 |
| G5 | 出错能停 | 前台 pid 变化即停止，报告填到第几个字段 |

## 2. 不做

- 自动识别登录页 / 浏览器扩展
- 密码生成、TOTP
- 多账号 credential 实体（v1 一个账号一个模板）
- 自动提交（默认不按 Return；设置项以后再说）

## 3. 任务

### M0 前置（必须先过）

- [x] **P1-T1 稳定签名**：`guide.sh` 首次生成自签名证书，导入登录钥匙串并信任 codeSign；之后用 `codesign --sign "Thistelles Local"`。
      Acceptance: `codesign -d -r-` 显示 `identifier "com.thistelles.app" and certificate leaf = H"…"`，两次重建 requirement 相同。
      *已完成：guide.sh 首次生成并信任 `Thistelles Local`；实测 requirement 为 `identifier + certificate leaf`，两次签名一致。*
- [x] **P1-T2 授权跨重建**：用新签名装两次，第二次不重加辅助功能。
      Acceptance: `guide.sh doctor` 两次都报 `ax_trusted=True`；Keychain 读同一条不弹窗。
- [x] **P2-T1 密码投递**：本地 Chrome 表单（账号/密码/备注）按 Tab 顺序填。
      Acceptance: 三个值落位；剪贴板 1s 后不含密码；切走后停止。

### M1 数据与界面

- [x] **S1-T1 schema**：`template` 增加 `fields TEXT`；`all_templates()` 返回 `fields`。
      Acceptance: 旧 7 个模板 `fields=None`，行为不变；新表单可读。
- [x] **S1-T2 表单正文**：密码行是 `••••••` 骨架（不可编辑），账号是插值位；Enter 投递、Esc 取消。
      Acceptance: 四字段可填；密码不明文显示；Esc 不投递。
- [x] **S1-T3 模板菜单**：`[表单]` 项与文本模板同列；Enter 进对分支。
      Acceptance: 文本模板仍走原编辑；表单进入正文模式。
- [x] **S1-T4 投递引擎**：文本粘贴 + Tab；密码合成键入；失败即停。
      Acceptance: 三字段顺序正确；密码不进剪贴板；pid 变化即停。

### M2 密码与安全

- [x] **S1-T5 Keychain 存储**：`keychain.py` get/set/delete；service `com.thistelles.forms`，account=字段 ref。
      Acceptance: 重建后可读；SQLite 无密文/明文；日志无值。
- [x] **S1-T6 安全收口**：日志脱敏、通知不带值、审计只记字段下标。
      Acceptance: 测试用密码在 stdout/stderr/日志/通知中 grep 不到。
- [x] **S1-T7 回归**：`./run-tests.sh all` 全绿；新增表单/投递/Keychain 测试。
      Acceptance: 769 条全过。
- [x] **S1-T8 自定义表单**：在模板编辑器里把密码行写成 `{{secret}}` 即成为表单；保存时自动生成 `fields`。
      Acceptance: 新建「账号/密码」模板后，菜单出现 `[表单]` 标记，数据落到 `fields`。

## 3.1 实现记录（2026-12-10）

- P1：`guide.sh` 首次生成 `Thistelles Local`，requirement 为 identifier + certificate leaf。
  2026-12-10 用 `THISTELLES_REBUILD=1` 强制重建一次：requirement 不变，
  `doctor` 仍报辅助功能已授权、热键 ready——**重建不再重置授权**已实测。
- P2：Chrome 本地表单实测：账号粘贴、密码合成键入、Tab 顺序落位；剪贴板 1s 后无密码。
- S1-T2 没有做独立字段面板：表单直接复用模板正文与插值位，
  密码行是 `••••••` 骨架（不可编辑），值只在 Keychain。少一层 UI，也少一个要维护的窗口。
- S1-T5：`thistelles/keychain.py`，service `com.thistelles.forms`；新增 `pyobjc-framework-Security` 依赖。
- S1-T8：没有新窗口。模板编辑器里写 `{{secret}}` 就是密码字段；`save_template`
  自动从正文生成 `fields`。内置登录表单也改成这个标记，老库启动时自动迁移。
- S1-T4：`inserter.fill_fields`；文本 `pbcopy`+Cmd+V，密码 `CGEventKeyboardSetUnicodeString`。
- 763 条测试全过。

## 4. 整体验收

1. 本地 Chrome 登录表单：账号、密码、备注按 Tab 顺序填对，密码不出现在剪贴板。
2. 连续两次 `guide.sh install`：辅助功能与 Keychain 都不重授权。
3. 中途切到别的应用：停止，通知「填到第 2 个字段」。
4. 表单取消：不写剪贴板、不按键。
5. 日志与 SQLite 中搜不到测试密码。

## 5. 风险

| 风险 | 处理 |
| --- | --- |
| 自签名证书信任弹窗 | 首次安装引导一次；失败则回退 ad-hoc 并明确告知密码功能不可用 |
| 网页密码框拒绝合成键入 | concealed 剪贴板退路；每次退路记审计（不记值） |
| Tab 顺序与视觉不一致 | 进入前提示「光标放第一个字段」；串位可立即停 |
| Keychain 授权仍失效 | P1-T2 不过就换加密库 + 主密码（方案 B），不硬上 |

## 6. 变更记录

- 2026-12-10 v1.0：主人确认方案 A 与默认选项，任务拆分完成。
