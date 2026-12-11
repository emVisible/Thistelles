---
status: confirmed v1.0
date: 2026-12-10
tier: standard
---

# Blueprint v1.0 — 模板/表单侧面板编辑器

依据：[template-editor-design.md](template-editor-design.md)
主人已确认：编辑在侧面板，填写仍在聚合 input；select/checkbox 用行内符号。

## 0. 一句话

`⌘E` 在聚合 input 右侧呼出编辑面板；字段有类型；填写不回退成控件拼盘。

## 1. 目标

| # | 目标 | 判据 |
| --- | --- | --- |
| G1 | 编辑入口在 input 旁 | `⌘E` 开/关侧面板；input 仍可编辑 |
| G2 | 字段有类型 | text / multiline / secret / select / checkbox 可创建、保存、重开 |
| G3 | 填写留在 input | select 用 `‹dev›`，checkbox 用 `[x]`；不新增表单控件窗口 |
| G4 | 组合式代码 | schema / render / editor / delivery / host 各自独立，新增类型只改两处 |
| G5 | 旧编辑器退场 | 「模板…」不再打开旧窗口 |

## 2. 不做

- 日期、文件、图片字段
- 侧面板里填写（侧面板只编辑定义）
- 拖拽排序（先用上/下移按钮）
- 多账号 credential 实体

## 3. 技术方案

### 3.1 数据

`template.fields` v2：

```json
{"version":2,"fields":[
  {"key":"env","label":"环境","type":"select","options":["dev","staging"],"default":"dev"}
]}
```

旧 `kind:text|secret` 迁移为 `type`。

### 3.2 行内渲染

```
账号：qa@example.com
密码：••••••
环境：‹dev›
[x] 记住我
```

`form_render.py` 纯函数：`fields + values → lines`，`lines → values`。
secret 只渲染圆点；select 值在 `options` 内；checkbox 是 `[x]/[ ]`。

### 3.3 侧面板

`template_editor.py`：`NSStackView` + `NSScrollView`，一行一个 `FieldRowView`。
宿主 `palette.py` 用子窗口贴右，`⌘E` 开关；面板回调 save/delete。

### 3.4 投递

text/multiline/select → 剪贴板 + `⌘V`；secret → 合成键入；checkbox true → `Space`。
字段间 `Tab`，不自动提交。

## 4. 里程碑

M1 模型与渲染
M2 侧面板
M3 填写与退场
M4 回归

## 5. 任务

- [x] S2-T1 schema v2：type/options/default/required + 旧数据迁移 | Acceptance: 旧 fields 读出补 type；JSON 往返 | M1
- [x] S2-T2 form_render：fields ↔ 行内文本 | Acceptance: 五类型往返；secret 只出圆点 | M1
- [x] S2-T3 内嵌编辑视图：`⌘E` 展开窗口右侧、收起复原 | Acceptance: 打开/关闭；input 仍可编辑 | M2
- [x] S2-T4 字段行 UI：名称/类型/选项/删除/添加/上下移 | Acceptance: 新建三字段表单并保存 | M2
- [x] S2-T5 填写交互：select `⌥←/⌥→`、checkbox 空格 | Acceptance: 行内值变化；投递正确 | M3
- [x] S2-T6 旧窗口只留文本模板 | Acceptance: 菜单显示「文本模板…」；表单不在旧窗口出现 | M3
- [x] S2-T7 回归 | Acceptance: 现有 771 条 + 新增全过 | M4

M5 管理（2026-12-10 追加）

- [x] S3-T1 管理列表：模板/片段切换、行查看、删除 | Acceptance: 两类都列出；删除后刷新 | M5
- [x] S3-T2 文本模板/片段详情内嵌 | Acceptance: 名字 + 正文，保存/删除 | M5
- [x] S3-T3 新建入口 | Acceptance: 新建模板进字段编辑；新建片段进文本详情 | M5

## 6. 验收

1. `⌘E` 打开侧面板，新建一个「账号/密码/环境/记住我」表单，保存。
2. 面板里选中该表单，input 显示 `账号：… / 密码：•••••• / 环境：‹dev› / [x]`。
3. `⌥←/⌥→` 切环境，空格切勾选。
4. 投递：账号粘贴、密码键入、环境粘贴、勾选按 Space。
5. 旧「模板…」不再出现。

## 7. 风险

| 风险 | 处理 |
| --- | --- |
| 子窗口抢焦点 | `NSPanel` nonactivating + 只在打开时 makeKey；关闭还给 input |
| 行内解析歧义 | `form_render` 纯函数 + 往返测试；标签去重 |
| 类型扩展要改多处 | schema/render 映射表；editor 用 popup 数据源 |

## 8. Change Log / 变更记录

- 2026-12-10 v1.0：确认行内符号方案，任务拆分。
- 2026-12-10 v1.1：S2-T6 从「退场」改成「只留文本模板」。删掉旧窗口会让
  文本模板没有正文编辑器；表单已经走 ⌘E 侧面板，旧窗口保留最后一项能力。
- 2026-12-10 v1.2：S2-T3 从外部 NSPanel 改成**同一个窗口内的右侧视图**。
  主人明确：除 Settings 外，所有面板都应内置或融合聚合 input，不能外置。
- 2026-12-10 v1.3：追加 M5 管理。⌘E 先出管理列表（模板/片段），
  点进详情；文本模板/片段用内嵌的 TextItemView，表单用字段编辑器。
