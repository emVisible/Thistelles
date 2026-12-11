# 表单填充：调研与触发方式

日期：2026-12-10
状态：调研。**未动代码。**
问题：Thistelles 能不能加一个「字段填充」功能？触发方式应该怎么融进现有交互？

---

## 0. 结论

**能做，但不该做「自动识别表单、自动填」。**

推荐的形态：

> **表单 = 一组有序字段。用户在 Thistelles 面板里一次填完，回车后按 Tab 顺序依次投递到目标应用的字段里。**

触发不新开热键：**复用现有的模板菜单**（呼出面板 → 左右选 → Enter 进入）。
表单是「重型骨架」的另一种：模板填完是在一个输入框里成文，表单填完是分发到多个字段。

---

## 1. 为什么不是「自动识别 + 自动填」

macOS 上读其他应用的字段，只有一条路：Accessibility API（AX）。实测结果：

| 目标 | AX 能读到什么 | 结论 |
| --- | --- | --- |
| TextEdit（原生 AppKit） | 1 个 `AXTextArea`，`AXValue` 可读；`AXUIElementSetAttributeValue` 写入返回 0，值真的变了 | 原生应用可行 |
| Safari | 窗口树里只有地址栏 `AXTextField`，网页表单整体是一个空的 `AXGroup` | 网页字段不可见 |
| Chrome | 同样只有地址栏；`AXManualAccessibility` 返回 `-25205`（不支持） | 网页字段不可见 |

浏览器要把 web 内容暴露给 AX，需要额外的无障碍模式（Chrome 的 `--force-renderer-accessibility` / `chrome://accessibility`，Safari 的 VoiceOver 路径）。这不是普通用户会开的状态，也不能假设每个 Electron 应用都开。

**所以 v1 不依赖 AX 发现字段。** 用键盘模拟（Cmd+V + Tab）投递：

- 对原生、浏览器、Electron、终端一视同仁；
- 不需要知道字段的 label、placeholder、类型；
- 代价是**顺序必须由用户保证**：光标先放在第一个字段，Tab 顺序要和表单字段顺序一致。

这条路线已经有成熟先例（见第 3 节）。

---

## 2. 三条路线对比

| 路线 | 做法 | 优点 | 代价 | 结论 |
| --- | --- | --- | --- | --- |
| **A. 键盘投递** | 依次写剪贴板 → Cmd+V → Tab | 全平台一致；不依赖 AX 树；现有 `inserter` 已能发 Cmd+V，加 Tab 只是多一个 keycode | 要求从第一个字段开始；Tab 顺序不对会串位；密码/自定义控件可能不接 | **v1 选它** |
| B. AX 直写 | 枚举字段 → `AXUIElementSetAttributeValue` | 不依赖 Tab 顺序；可精确匹配 label | 网页/Electron 不可见；React 受控输入可能不触发事件；需要额外 AX 权限与逐应用适配 | 以后做「原生应用增强」 |
| C. 截图 + 坐标点击 | OCR/Vision 找输入框，点坐标 | 理论上无视应用 | 慢、脆、窗口一动就错；与 Map 的能力重叠但更不可靠 | 不做 |

补充：A 路线里「写剪贴板」和「Cmd+V」已经在 `inserter.py` 里；Tab/Return 是 `CGEventCreateKeyboardEvent` 的固定 keycode（Tab 48、Return 36），与现有 `_VK_V` 同一套机制。

---

## 3. 竞品怎么触发

| 产品 | 触发 | 表单形态 | 跨字段 |
| --- | --- | --- | --- |
| **Text Blaze** | 在输入框打 snippet 快捷键；或 ⌥⌘Space 打开 assistant 搜索 | snippet 里嵌 `{formtext}`，弹窗填 | `{key:tab}` 可以，但要写在 snippet 里 |
| **Espanso** | 打 `:trigger` | YAML `form`，弹窗填 | 跨字段要外挂脚本，官方没做顺 |
| **HandyPaste** | ⌥⌘V 打开 picker，搜 snippet | `{{input:Label}}` 弹窗问 | **`{{tab}}` / `{{enter}}`**，一条 snippet 填完整张表 |
| **Klipto** | 先复制一组值，⌃⌘V 逐个粘 | 剪贴板栈 | 每次粘贴后自动按 Tab，一次一个字段 |
| **Raycast** | 关键词自动展开 / 搜索面板 | 动态占位符（`{argument}`） | 不直接支持跨字段 |
| **1Password / 浏览器自动填充** | 页面级自动识别 | 站点绑定 | 只对网页，且依赖浏览器扩展 |

**共同点**：表单都是「先在一个面板里填完，再一次性投递」，没有人让用户在目标表单里逐个字段地现场填。
**差异点**：HandyPaste 的 `{{tab}}` 是唯一把「一条记录 = 一整张表」做顺的；它证明了 A 路线可行。

---

## 4. 触发方式：三个选项

### A. 复用模板菜单（推荐）

呼出面板（⌘⇧;）→ 顶部列表里出现「模板 / 表单」→ 左右选，Enter 进入 → 填字段 → Enter 投递。

- **零新热键**。用户已经知道「重的东西从顶部菜单进」。
- 表单和模板在同一个心智里：都是「有骨架、要填」。
- 现有 `_refresh_header` 的模板列表、`←→` 选择、Enter 进入都能复用。
- 代价：模板多了以后列表会变长；需要分组或搜索（现有标题栏方案能放 7–10 个）。

### B. 独立热键（如 ⌘⇧F）

直接弹出「表单列表」，与模板分开。

- 优点：语义清楚，表单多时不用在模板里翻。
- 代价：第 4 个全局热键（已有 ⌘⇧' 听写、⌘⇧; 面板、⌘⇧. 截图）；多一个要记的键。
- 适合：表单成为高频入口之后。

### C. 输入前缀（如 `;表单名`）

在面板里打前缀调出。

- 优点：键盘流最快。
- 代价：`;` 已经被片段占用（`;记号` 展开），`#` 被技能候选占用；再抢一个符号会让「打什么出什么」变得不可预测。
- 不推荐 v1。

### 推荐

**A 起步，B 作为后续加速器。** 先用模板菜单验证「填一次、投多次」是不是真的省事；如果每天用超过几次，再加独立热键。

---

## 5. 推荐形态（v1）

### 5.1 数据

不复用 `template.body`（模板是散文，表单是字段）。新增一张表：

```sql
CREATE TABLE form (
  id     INTEGER PRIMARY KEY,
  name   TEXT NOT NULL UNIQUE,
  fields TEXT NOT NULL,          -- JSON: [{label, value, prompt}]
  sort   INTEGER NOT NULL DEFAULT 0
);
```

字段：

```json
[
  {"label": "姓名", "value": ""},
  {"label": "邮箱", "value": ""},
  {"label": "公司", "value": "Acme", "prompt": false},
  {"label": "备注", "value": "", "prompt": true}
]
```

- `value` 非空 = 默认值，进面板时预填，可改；
- `prompt` = 每次都要人填（测试账号、随机备注）；
- 不做密码字段。**明确写进非目标**：密码不进 Thistelles 的 SQLite。

### 5.2 交互

```
光标在目标表单的第一个字段
  → ⌘⇧; 呼出面板
  → 顶部选中「表单 · 测试账号」
  → Enter 进入，面板正文变成「姓名 / 邮箱 / 公司 / 备注」四个字段
  → Tab 在字段间跳（面板内），填完
  → Enter 投递：姓名 → ⌘V → Tab → 邮箱 → ⌘V → Tab → ...
```

投递时：

- 面板先隐藏并把焦点还给捕获的目标应用（现有 `commit_palette` 已经这么做）；
- 每段之间等一个短延迟（现有 `paste_delay_ms` 之上再加 40–60ms，给字段切换留时间）；
- 最后可选按 Return（默认不按，避免误提交）；
- 任一步失败/用户切走 → 停止，通知「已填到第 N 个字段」，不继续往错误窗口里灌。

### 5.3 与模板的关系

| | 模板 | 表单 |
| --- | --- | --- |
| 产物 | 一段文字 | 多个字段值 |
| 投递 | 一次 Cmd+V | Cmd+V + Tab 序列 |
| 骨架 | 正文不可删 | 无正文，只有字段标签 |
| 触发 | 顶部菜单 | **同一个顶部菜单**，加一个 `表单` 分组 |

如果以后要「表单里带一段固定文字」，再加一个 `prefix`/`suffix` 字段；v1 不做。

---

## 6. 风险与非目标

| 风险 | 处理 |
| --- | --- |
| Tab 顺序和视觉顺序不一致 | 进入前提示「光标放第一个字段」；投递失败/串位时用户能立刻看到；不做自动纠正 |
| 网页自定义控件不接 Tab | 非目标；v1 只覆盖标准输入框 |
| 密码/敏感字段 | 已转到系统设计：[form-fill-system-design.md](form-fill-system-design.md)。密码走 Keychain 或加密库，不进 SQLite |
| 用户切走窗口 | 投递前重新确认前台 pid；不一致就停 |
| 多屏/全屏 | 与现有 `inserter` 同一套目标 pid 逻辑，不新增 |

---

## 7. 验收（如果做）

1. 在 TextEdit 两个文本框里：光标放第一个 → 选表单 → 填两个值 → Enter → 两个框都填对，光标停在第二个框后面。
2. 在 Chrome 的本地 HTML 表单里（三个 input + 一个 textarea）：同样流程，三个值按 Tab 顺序落位。
3. 中途切到别的应用：停止投递，剪贴板保留最后一个值，通知说明停在第几个。
4. 表单里的默认值可改；`prompt` 字段每次为空。
5. 面板内 Tab 不误触发模板的插值位跳转；Esc 退出不投递。

---

> 账号密码与「融进模板」的系统设计见 [form-fill-system-design.md](form-fill-system-design.md)。

## 8. 还没定的三件事

1. **表单入口**：复用模板菜单（A），还是直接上独立热键（B）？
2. **默认是否按最后的 Return**：不按（安全）还是可配（省一步）？
3. **表单值从哪来**：手填为主，还是也支持「从剪贴板按行导入」（测试时一次贴一组值）？

---

## 参考

- Text Blaze Forms: https://blaze.today/guides/forms/
- Text Blaze 快捷键与 assistant: https://blaze.today/guides/best-practices-for-shortcuts/
- Espanso Forms: https://espanso.org/docs/matches/forms/
- HandyPaste 表单与 `{{tab}}`: https://handypaste.bypop.dev/docs/forms
- Klipto 顺序粘贴填表: https://klipto.me/guides/paste-in-order-fill-forms/
- Raycast 动态占位符: https://manual.raycast.com/dynamic-placeholders
