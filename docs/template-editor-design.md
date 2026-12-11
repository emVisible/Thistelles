# 模板/表单编辑器：侧面板设计

日期：2026-12-10
状态：设计草案。未动代码。
问题：现在的「模板…」是一个独立小窗口，只有一个名字 + 正文 textarea；
没有字段类型，入口也不在聚合 input 旁边。

---

## 0. 一句话

**编辑在侧面板，填写仍在聚合 input。**

聚合 input 保持它现在的能力（文字、插值位、图片、历史）；侧面板只负责
「这份模板/表单长什么样」。两者用同一条 `⌘E` 连接，不再有独立的小窗口。

---

## 1. 入口

| 快捷键 | 动作 |
| --- | --- |
| `⌘E` | 打开/关闭当前选中模板的侧面板 |
| `⌘N` | 新建模板，侧面板进入空白 |
| `⌘S` | 侧面板内保存 |
| `Esc` | 先关侧面板；侧面板关着时才退出模板 |

侧面板是聚合 input **同一个窗口里的内嵌视图**：`⌘E` 时窗口向右展开，
编辑区贴在 input 右侧；不是独立的 NSPanel。只有 Settings 保留外置窗口。

它有独立的编辑焦点；`Tab` 在字段行之间走，不会串到 input 里。

```
┌─ 聚合 input 760 ─────────────┐ ┌─ 侧面板 360 ──────────┐
│ 账号：qa@example.com         │ │ 名称 [登录 · 测试]     │
│ 密码：••••••                 │ │ 类型 [表单 ▾]          │
│ 环境：dev                    │ │ ─ 字段 ─               │
│ [x] 记住我                   │ │ 账号   [文本▾] [×]     │
│                              │ │ 密码   [密码▾] [×]     │
│                              │ │ 环境   [选择▾] [×]     │
│                              │ │ + 添加字段             │
│                              │ │ [删除] [取消] [保存]   │
└──────────────────────────────┘ └───────────────────────┘
```

---

## 2. 数据模型

`template.fields` 从「只有 kind」升级为带类型的字段：

```json
{
  "version": 2,
  "fields": [
    {"key": "username", "label": "账号", "type": "text", "required": true},
    {"key": "password", "label": "密码", "type": "secret", "store": "keychain",
     "ref": "form:登录 · 测试:密码"},
    {"key": "env", "label": "环境", "type": "select",
     "options": ["dev", "staging", "prod"], "default": "dev"},
    {"key": "remember", "label": "记住我", "type": "checkbox", "default": true}
  ]
}
```

v1 类型：`text` / `multiline` / `secret` / `select` / `checkbox`。
日期、文件、图片先不做——它们需要各自的选择器，收益小于复杂度。

旧数据迁移：

- `kind: "text"` → `type: "text"`
- `kind: "secret"` → `type: "secret"`
- 旧正文里的 `{名字}` / `{{secret}}` 继续能读；新编辑器以 `fields` 为准，
  不再要求用户手写标记。

---

## 3. 填写：留在聚合 input

### 3.1 行内形态

```
账号：qa@example.com
密码：••••••
环境：‹dev›
[x] 记住我
```

- `text` / `multiline` / `secret`：和现在一样，`标签：值`；
- `select`：值两侧有 `‹ ›`；光标在该行时 `⌥←/⌥→` 切选项，
  或侧面板里点选；
- `checkbox`：`[x]` / `[ ]`；光标在该行时空格切换。

**为什么不用下拉框/复选框控件**：input 是一个 NSTextView。
为了五个字段类型塞五种 AppKit 控件，会把编辑、撤销、复制、图片全部打碎。
行内符号保住了 input 的整体性，也保住了键盘流。

### 3.2 投递

| 类型 | 投递 |
| --- | --- |
| text / multiline | 剪贴板 + `⌘V` |
| secret | 合成键入，不走剪贴板 |
| select | 投递选中的值（同 text） |
| checkbox | true → `Space`；false → 跳过 |

每个字段之间 `Tab`。最后不自动提交。

---

## 4. 代码怎么拆（组合式）

| 模块 | 只做一件事 |
| --- | --- |
| `template_schema.py` | 字段类型、校验、JSON 序列化、旧数据迁移。无 UI。 |
| `templates.py` | 存储 CRUD，不碰 AppKit。 |
| `template_editor.py` | 侧面板视图：名称、类型、字段行；只发回调，不存盘。 |
| `form_render.py` | `fields` → 聚合 input 的行内文本；反向解析。纯函数。 |
| `inserter.py` | 投递：粘贴、合成键入、Tab、Space。 |
| `palette.py` | 宿主：`⌘E` 开面板、把回调接到存储/投递。不写字段逻辑。 |

`template_editor.py` 用 `NSStackView` + `NSScrollView`，每行一个
`FieldRowView`。新增类型只改 `template_schema` 与 `form_render` 的映射，
面板不重写。

---

## 5. 任务

| ID | 任务 | 验收 |
| --- | --- | --- |
| S2-T1 | schema v2：type/options/default/required + 迁移 | 旧 fields 读出来自动补 type；JSON 往返 |
| S2-T2 | form_render：fields ↔ 行内文本 | 五种类型往返；secret 显示圆点 |
| S2-T3 | 侧面板壳：`⌘E` 开关、贴右、不抢焦点 | 打开/关闭；input 仍可编辑 |
| S2-T4 | 字段行 UI：名称、类型、选项、删除、添加 | 新建一份三字段表单并保存 |
| S2-T5 | 填写交互：select 切换、checkbox 空格 | 行内值变化；投递值正确 |
| S2-T6 | 旧模板编辑器退场 | 「模板…」只作为管理入口，或删除 |
| S2-T7 | 回归 | 现有 771 条 + 新增全过 |

---

## 5.1 管理（2026-12-10 追加）

`⌘E` 先出管理列表，而不是直接编辑当前模板：

```
管理
[模板] [片段]
────────────────
登录 · 测试     表单
会议纪要        文本
;addr
────────────────
+ 新建          删除
```

- 模板行：名字 + 表单/文本；点进表单走字段编辑器，点进文本走 TextItemView
- 片段行：token；点进 TextItemView（名字 + 正文）
- 新建：模板进字段编辑器；片段进空 TextItemView
- 删除：列表底部，删当前选中行

## 6. 需要确认的一点

**select / checkbox 用行内符号（`‹dev›`、`[x]`）够不够？**
还是你希望侧面板里直接有下拉框/复选框来填写？

前者保住聚合 input 的完整性，后者更像传统表单但会把 input 拆成控件拼盘。
我建议前者，v1 先这样。
