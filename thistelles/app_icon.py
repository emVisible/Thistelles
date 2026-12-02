"""Dock 图标：优先用 App 包里的 app_icon_master.png，其次 AppIcon.icns。

mic_idle 是纯黑镂空的菜单栏模板，放进 Dock 近乎隐形，不能当应用图标。
提升激活策略（palette / settings 两处）会让系统新建一张 Dock 磁贴并丢掉
旧图像，所以必须在策略切换之后设图，并在下一拍再补设一次。
"""

import logging
import os

logger = logging.getLogger(__name__)

_ICON_NAME = "AppIcon"
_ICON_TYPE = "icns"
_MASTER_NAME = "app_icon_master.png"


def _resources_dir():
    from Foundation import NSBundle

    bundle_path = NSBundle.mainBundle().bundlePath()
    if not bundle_path:
        return None
    return os.path.join(str(bundle_path), "Contents", "Resources")


def _load_icon_at(path):
    """文件真实存在才用 NSImage 读；读不到返回 None。"""
    from AppKit import NSImage

    if not path or not os.path.isfile(path):
        return None
    img = NSImage.alloc().initWithContentsOfFile_(path)
    if img is None:
        return None
    logger.info("dock icon: %s", path)
    return img


def _load_bundle_icon():
    """按 app_icon_master.png → AppIcon.icns 顺序读；都读不到返回 None。"""
    from Foundation import NSBundle

    resources = _resources_dir()
    if resources:
        for name in (_MASTER_NAME, "%s.%s" % (_ICON_NAME, _ICON_TYPE)):
            img = _load_icon_at(os.path.join(resources, name))
            if img is not None:
                return img

    # bundlePath 不可用时退回 NSBundle 资源查找（不作唯一办法）。
    path = NSBundle.mainBundle().pathForResource_ofType_(_ICON_NAME, _ICON_TYPE)
    img = _load_icon_at(path)
    if img is not None:
        return img

    logger.info("dock icon: missing")
    return None


def _set_icon_now(img):
    from AppKit import NSApplication

    NSApplication.sharedApplication().setApplicationIconImage_(img)


def _set_icon_next_tick(img):
    """策略切换后新建的 Dock 磁贴需要下一拍再补一次图。"""
    from Foundation import NSTimer

    def _apply(_timer):
        _set_icon_now(img)

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.0, False, _apply)


def promote_to_regular() -> bool:
    """先提升为 Regular，再设 Dock 图标，返回是否真的提升了激活策略。"""
    from AppKit import NSApplication, NSApplicationActivationPolicyRegular

    app = NSApplication.sharedApplication()
    promoted = False
    if int(app.activationPolicy()) != NSApplicationActivationPolicyRegular:
        app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
        promoted = True

    img = _load_bundle_icon()
    if img is None:
        return promoted

    img.setTemplate_(False)
    # 必须在策略切换之后：accessory → regular 会新建 Dock 磁贴并丢掉旧图。
    _set_icon_now(img)
    _set_icon_next_tick(img)
    return promoted
