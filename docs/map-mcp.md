# Map 的 MCP 接入

## 一条命令

```bash
thistelles-map
```

它说 JSON-RPC 2.0 over stdio。任何 MCP 客户端都能接。

## 配置

### Claude Code / Claude Desktop

配置里加：

```json
{
  "mcpServers": {
    "thistelles-map": {
      "command": "/Users/thawn/.local/bin/thistelles-map"
    }
  }
}
```

Claude Code 用 `claude mcp add`：

```bash
claude mcp add thistelles-map /Users/thawn/.local/bin/thistelles-map
```

### 其它客户端

本质是「启动一个进程，用换行分隔的 JSON 通信」。命令行就是上面那一行，
不需要参数，不需要环境变量。

## 三个工具

| 工具 | 什么时候用 | 返回 |
| --- | --- | --- |
| `map_screen` | 要读界面上的字 | 紧凑文本（应用、区域、可见文字行） |
| `map_capture` | 要看界面长什么样 | PNG 图片 + 保存路径 |
| `map_recent` | 要引用之前截的图 | 最近截图的列表 |

`map_screen` 有 `detail` 参数：

- `fast`（默认，约 200ms）：够回答「屏幕上有什么」
- `full`（约 1s）：要逐字引用正文时用

## 配套 skill

skill 在 **Axis 仓库**里：`~/Self/Axis/apps/private-skills/thistelles-map/`。
它是跨项目资产（任何需要读屏幕的 agent 都能用），所以不放在本仓——
本仓只提供落地的工具，不带提示词资产。

只装 MCP 不装 skill，工具会被挂在列表里没人用，这是最常见的失败方式。

装到本机 agent：

```bash
cp -r ~/Self/Axis/apps/private-skills/thistelles-map ~/.claude/skills/
```

## 权限：最可能卡住的地方

Map 抓屏需要**屏幕录制权限**。而 MCP server 是客户端启动的独立进程，
它的权限属于**那个客户端**，不一定和 Thistelles 应用一样。

排查顺序：

1. 先确认 Thistelles 应用本身能截图（按 `cmd+shift+.` 试试）。
2. 再看客户端有没有权限：系统设置 → 隐私与安全性 → 屏幕录制，
   找到你用的那个客户端（终端 / Claude Code / iTerm）并勾上。
3. 勾完要**重启那个客户端**，权限只在进程启动时读取。

如果客户端没权限，工具会返回 `isError: true` 和「读不到屏幕」。
那是权限问题，不是 bug。

## 自测

不需要客户端，直接用管道喂几条消息：

```bash
printf '%s\n' \
 '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
 '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
 | thistelles-map
```

期望两行 JSON：`initialize` 的结果与三个工具的列表。

## 缓存

截图存在 `<数据目录>/map/`，索引是 `<数据目录>/map-index.json`
（默认数据目录 `~/.voice-input`，可在设置里改）。

索引**以磁盘为准**：你删了图，列表跟着消失；你放图进去，列表会自动收编。
