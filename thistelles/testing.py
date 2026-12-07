"""测试辅助：让 AppKit 进程不出现在 Dock。

## 为什么要这个

`NSApplication.sharedApplication()` 默认是
`NSApplicationActivationPolicyRegular`（值 0），意思是「一个正式的、
有 Dock 图标和菜单栏的应用」。

测试每个文件起一个 Python 进程，进程把自己注册成正式应用，
**Dock 里就多一个图标**。进程退出后图标不一定马上消失——
跑几轮测试，Dock 里会堆出一排关不掉的白点，只能手动一个个关。

`NSApplicationActivationPolicyAccessory`（值 1）能建窗口、能收键盘事件，
**但不出现在 Dock 与 ⌘Tab**。测试要的是前者，不需要后者。

## 用法

    from .testing import init_test_app
    cls.app = init_test_app()

不是测试的代码不要用这个模块。
"""

from __future__ import annotations

_initialized = False


def init_test_app():
    """初始化 NSApplication 并置为 Accessory（不占 Dock）。幂等。"""
    global _initialized
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

    app = NSApplication.sharedApplication()
    if not _initialized:
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        _initialized = True
    return app
