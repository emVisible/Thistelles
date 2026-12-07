# 给 agent 的约定

## 跑测试

**用 `./run-tests.sh`，不是 `python -m unittest discover`。**

```bash
./run-tests.sh              # 只跑和当前 git 改动相关的（日常用这个）
./run-tests.sh all          # 全量，624 条
./run-tests.sh tests/test_x.py   # 指定文件
```

### 为什么不是每次全量

全量只要 6 秒，**时间不是理由**。理由有两个：

1. **信号**。改一行文案也跑全部 624 条，跑完一片绿，你没法从输出判断这次改动碰到了什么。全量跑得越频繁，人越不看输出。
2. **副作用**。每个测试文件起一个 Python 进程、建 AppKit 应用和窗口，成本在别处（见下条）。

### 什么时候该用 `all`

- 改 `palette.py`、`capabilities.py`、`editor_capabilities.py`（几乎所有测试都碰）
- **提交之前**
- 不确定改了什么的时候

## 测试不许占 Dock

**所有建 AppKit 应用的测试，必须用 `thistelles.testing.init_test_app()`，不许直接写 `NSApplication.sharedApplication()` + `setActivationPolicy_(1)`。**

```python
from thistelles.testing import init_test_app
cls.app = init_test_app()
```

### 为什么

`sharedApplication()` 默认是 `NSApplicationActivationPolicyRegular`，
意思是「一个正式的、有 Dock 图标和菜单栏的应用」。测试每个文件起一个进程，
进程一注册成正式应用，**Dock 里就多一个图标**。

进程退出后图标不一定马上消失。跑几轮测试，Dock 里会堆出一排关不掉的白点，
只能一个个手动关——主人被这个烦过。

`init_test_app()` 用的是 `Accessory`：能建窗口、能收键盘，**但不出现在 Dock 与 ⌘Tab**。
测试要的正好是前者。
