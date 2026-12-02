"""Dock 图标：只用 App 包里的 AppIcon.icns。

mic_idle 是纯黑镂空的菜单栏模板，放进 Dock 近乎隐形，不能当应用图标。
提升激活策略（palette / settings 两处）之前都要先换上这张，旧图像也可能是
那张空白模板，所以每次无条件重设。
"""

import logging

logger = logging.getLogger(__name__)

_ICON_NAME = "AppIcon"
_ICON_TYPE = "icns"


def _load_bundle_icon():
    """读 NSBundle 里的 AppIcon.icns；读不到返回 None。"""
    from AppKit import NSImage
    from Foundation import NSBundle

    path = NSBundle.mainBundle().pathForResource_ofType_(_ICON_NAME, _ICON_TYPE)
    if not path:
        return None
    return NSImage.alloc().initWithContentsOfFile_(path)


def apply() -> bool:
    """把包里的 AppIcon.icns 设为应用图标；读不到就什么都不改。"""
    from AppKit import NSApplication

    img = _load_bundle_icon()
    if img is None:
        return False
    NSApplication.sharedApplication().setApplicationIconImage_(img)
    return True


def promote_to_regular() -> bool:
    """提升为 Regular 之前先换图标，返回是否真的提升了激活策略。"""
    from AppKit import NSApplication, NSApplicationActivationPolicyRegular

    app = NSApplication.sharedApplication()
    # 必须在改激活策略之前设置：accessory 进程没有 Dock 图标缓存。
    apply()
    if int(app.activationPolicy()) == NSApplicationActivationPolicyRegular:
        return False
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    return True
