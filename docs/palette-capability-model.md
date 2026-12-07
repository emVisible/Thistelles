# 面板的能力模型

> 一句话：**功能不是「模式的分支」，而是「能力的叠加」。**

## 为什么要改

这个面板最早的结构是「模式 + 排除」：一堆布尔量（`_template`、
`_snippet_edit` …）各自决定关掉什么，键位分发是一百六十行 if/elif，
每段开头先判断「现在是不是某个模式，不是才继续」。

这个结构有三个必然的毛病，而且都实际发生了：

### 1. 新能力要改 N 处，漏一处就静默失效

加一个能力，得在键位分发、候选生成、标题渲染各加一个判断。
模板里不能用片段，就是候选生成那一处漏了——`_refresh_rows` 里
模板分支写着 `_rows = []`。

当时的理由是「人正在填骨架，列表会挡住正文」。**这个判断本身是错的**：
挡不挡是布局问题，不该靠关掉功能来解决。

### 2. 能力无法组合

模板 + 片段是正当的组合（模板给结构、片段给内容），但模式排除
让它变成了「二选一」。

### 3. 没人能回答「现在能用什么」

只能通读一百六十行 if 去数，还未必数得对。

## 现在的结构

每个能力是一个对象，自己声明三件事：

| 方法 | 职责 |
| --- | --- |
| `available(when)` | 当前状态下这个能力在不在场 |
| `handle(key, when)` | 这个键归不归我；归我就返回「该做什么」 |
| `rows(when)` | 往候选列表贡献什么（可选） |

面板只做三件事：**构造状态快照 → 问能力 → 执行返回的动作**。

于是「模板里用片段」不需要任何特殊照顾——两个能力同时在场，都在跑。

代码：
- `capabilities.py` —— 模型本身（`When`、`Key`、`Capability`、`Registry`），纯逻辑
- `editor_capabilities.py` —— 具体能力与默认组合

## 关键概念：`available` 与 `handle` 是两件事

这是重构过程中踩到的一个坑，值得单独写下来。

补全能力最初写的是：

```python
def available(self, when):
    return bool(when.suffix)      # 错
```

结果空输入框时整个补全能力都不在场，它贡献的**历史建议行**也跟着消失。
而历史建议恰恰是空面板时最有用的东西。

正确写法：

```python
def available(self, when):
    return not when.in_template and not when.snippet_edit   # 我在不在场

def handle(self, key, when):
    if not when.suffix:
        return PASS                                          # 但现在没事可做
```

**「在不在场」和「能不能做某件事」是两个判断。** 混在一起就会连带
关掉别的功能——这正是「模式 + 排除」那个老毛病换了个地方复发。

## 优先级：局部先于全局

能力的 `order` 决定谁先拿到键。道理是：**正在编辑某样东西，
应当先于处理普通输入。**

| order | 能力 | 管什么 |
| --- | --- | --- |
| 5 | `tag_preview` | Esc 关掉片段预览浮层 |
| 10 | `template` | 模板里 Tab 跳插值位、Esc 退出 |
| 15 | `template_pick` | ←→ 切模板 |
| 20 | `snippet` | `;查询词` 的候选与插入 |
| 25 | `skill` | `#查询词` 的候选与插入技能路径 |
| 30 | `pick` | ↑↓ 在候选间移动 |
| 35 | `word_delete` | ⌥⌫ 按词删一段 |
| 40 | `completion` | 灰色后缀、Tab 接受 |
| 50 | `send` | 回车送出 |
| 60 | `save_snippet` | ⌘S 存片段 |

举例：模板里按 Tab，`template`(10) 先于 `completion`(40) 拿到，
所以跳插值位而不是接受补全——不需要写「如果不在模板里」。

## 加一个新能力要做什么

1. 在 `editor_capabilities.py` 写一个 `Capability` 子类
2. 决定它的 `order`
3. 加进 `build_default_registry()`
4. 在 `palette._run_capability_action` 里给它返回的动作接上副作用
5. 在 `tests/test_capabilities.py` 写它的可用性断言

**不需要**改 `handleKey_`、不需要改 `_refresh_rows`、不需要在别处
加「如果不在某个模式里」的判断。

## 验证

`tests/test_capabilities.py` 是纯逻辑测试，不起窗口。核心断言是
组合关系，比如：

```python
def test_snippet_available_inside_template(self):
    when = cap.When(in_template=True, slot_count=3)
    self.assertIn("snippet", _names(when))
```

这条测试在旧结构下写不出来——旧结构里没有「能力是否在场」这个概念，
只有「模式是不是模板」。

## 顺带清掉的债

`tests/test_tok.py` 里原本有一组测试是搜源码字符串的：

```python
self.assertIn("tok.delete_span", self.src)      # 旧写法
```

重构把逻辑原封不动搬进能力表，这些测试却全挂了——因为字符串不在那了。
反过来更危险：字符串还在时，逻辑改错也照样绿。

已改成真实操作面板看结果。**测行为，不测代码长得像什么。**
