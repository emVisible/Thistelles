"""原生设置窗口：AppKit 程序化布局，所有改动即时生效。

架构约束：

- 本模块只做「控件 ↔ 配置读写 + 应用层副作用」的桥接；
  业务规则仍归属各自模块（层间职责分离）
- 所有配置变更统一经 app.apply_config(key, value) 路由——
  该方法是应用侧副作用与持久化的单一真相源
- 快捷键捕获使用 Quartz CGEventTap 全局吞键（hotkeys.CaptureTap），
  不依赖窗口焦点，捕获期间其它应用不会收到按键；切换

PyObjC 注意事项：NSObject 子类上「必需位置参数 > 0 且不以 _ 结尾」的方法
会被当作 ObjC 选择器做原型校验——带参数的纯辅助函数必须放在模块层。
"""

import logging
import objc
import os
import subprocess
import threading
import time
import webbrowser
from AppKit import (
    NSAppearance,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSButtonTypeMomentaryChange,
    NSColor,
    NSFloatingWindowLevel,
    NSFont,
    NSFontAttributeName,
    NSImageLeft,
    NSImage,
    NSImageSymbolConfiguration,
    NSMakeRect,
    NSPopUpButton,
    NSScrollView,
    NSRunningApplication,
    NSAttributedString,
    NSForegroundColorAttributeName,
    NSTextAlignmentCenter,
    NSTextField,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskTitled,
)
from Foundation import NSObject, NSMakePoint

from . import app_icon
from . import config as cfg
from . import hotkeys
from . import inserter as ins
from . import paths
from . import recorder
from . import vocab
from .keymap import (
    base_char_from_vk,
    canonical_hotkey,
    flags_to_mods,
    is_cancel_keycode,
    symbol_for,
)

try:
    from AppKit import NSApplicationActivateIgnoringOtherApps
except ImportError:  # 旧系统兜底
    NSApplicationActivateIgnoringOtherApps = 1 << 1

logger = logging.getLogger(__name__)

# 查登录项要跑 AppleScript，冷调用一百多毫秒；设置页打开不能等它。
_LOGIN_CACHE = {"checked": False, "value": False}
_MIC_CACHE = {"at": 0.0, "devices": []}
_MIC_TTL = 30.0

GITHUB_URL = "https://github.com/emVisible/Thistelles"

WINDOW_SIZE = (480, 732)

# 右栏统一栅格：标签 24 起，控件 168 起，所有行右缘收到 536。
# 行内数字全部从这里派生，不许再各写各的 x —— 那正是对不齐的来源。
LABEL_X = 24
FIELD_X = 168
FIELD_R = 536
FIELD_W = FIELD_R - FIELD_X
BTN_W = 100
BTN2_X = FIELD_R - BTN_W
BTN1_W = 104
BTN_GAP = 8

# 窗口与分区尺寸：分区内容区高度固定，几何全部从它派生。
WIN_W = 760
WIN_H = 580
SIDE_W = 170
SECTION_W = 560
SCROLL_Y = 36
SCROLL_H = WIN_H - SCROLL_Y - 44
SECTION_H = SCROLL_H

# 弹出菜单定义：config_key -> [(显示文案, 存储值), ...]
POPUP_DEFS = {
    "output_mode": [
        ("插入光标处", "paste"),
        ("插入并保留剪贴板", "both"),
        ("仅复制剪贴板", "clipboard"),
    ],
    "language": [
        ("自动检测", "auto"),
        ("中文", "zh-CN"),
        ("English", "en-US"),
        ("日本語", "ja"),
        ("한국어", "ko"),
        ("Deutsch", "de"),
        ("Français", "fr"),
        ("Español", "es"),
        ("Русский", "ru"),
        ("Português", "pt"),
    ],
    "ui_language": [
        ("中文", "zh-CN"),
        ("English", "en-US"),
    ],
    # 0 = 不限制。开发/测试期最需要这一档：历史不会被静默裁掉。
    "history_limit": [
        ("不限制", 0),
        ("100", 100),
        ("200", 200),
        ("500", 500),
        ("2000", 2000),
    ],
    "auto_stop_silence_s": [("关闭", 0), ("2 秒", 2), ("3 秒", 3), ("5 秒", 5)],
    "max_record_s": [("5 分钟", 300), ("10 分钟", 600), ("20 分钟", 1200)],
    "model_idle_unload_min": [
        ("常驻", 0),
        ("10 分钟", 10),
        ("30 分钟", 30),
        ("60 分钟", 60),
    ],
    "map_mode": [
        ("框选截图（人用）", "human"),
        ("整窗理解（给 AI）", "ai"),
    ],
    "map_quality": [
        ("原生 2x（最清晰，文件大）", "screen"),
        ("1x（文件小一半）", "point"),
        ("0.5x（预览用）", "half"),
    ],
}

ROW_LABELS = {
    "output_mode": "输出方式",
    "language": "识别语言",
    "ui_language": "显示语言",
    "history_limit": "历史上限",
    "auto_stop_silence_s": "静音自停",
    "max_record_s": "单次上限",
    "model_idle_unload_min": "闲置卸载",
    "map_mode": "截图用途",
    "map_quality": "截图清晰度",
    "__mic__": "麦克风设备",
}

APP_NAME = "Thistelles"
APP_BUNDLE = "/Applications/Thistelles.app"


# ── 模块层构建助手（不进入 ObjC 类字典）─────────────────────────


def _label(text):
    tf = NSTextField.labelWithString_(text)
    f = tf.frame()
    tf.setFrame_(((LABEL_X, 0), (FIELD_X - LABEL_X - 8, f.size.height)))
    tf.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.52, 1.0))
    tf.setFont_(NSFont.systemFontOfSize_(11))
    return tf


def _style_hotkey_field(field):
    field.setEditable_(False)
    field.setSelectable_(False)
    field.setBordered_(False)
    field.setBezeled_(False)
    field.setDrawsBackground_(False)
    field.setBackgroundColor_(NSColor.clearColor())
    field.setAlignment_(NSTextAlignmentCenter)
    field.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.5))
    field.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0))
    field.setWantsLayer_(True)
    if field.layer() is not None:
        field.layer().setBackgroundColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.06).CGColor()
        )
        field.layer().setCornerRadius_(7)
    try:
        field.cell().setDrawsBackground_(False)
        field.cell().setBackgroundColor_(NSColor.clearColor())
    except Exception:
        pass
    return field


def _new_button(title, x, y, w=104, h=26):
    b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
    b.setBordered_(False)
    b.setFont_(NSFont.systemFontOfSize_(12))
    b.setContentTintColor_(NSColor.colorWithCalibratedWhite_alpha_(0.72, 1.0))
    b.setTitle_(title)
    return b


def _sf_symbol(name, size=13.0):
    """SF Symbol 转模板图；系统太旧拿不到就返回 None（控件仍可用）。"""
    try:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is None:
            return None
        conf = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.0)
        img = img.imageWithSymbolConfiguration_(conf)
        img.setTemplate_(True)
        return img
    except Exception:
        logger.debug("settings: symbol %s unavailable", name, exc_info=True)
        return None


# 选择控件用 SF Symbol 画，不用 drawRect_：上次自绘把设置页画崩过一次。
_CHOICE_ON = "largecircle.fill.circle"
_CHOICE_OFF = "circle"
_CHECK_ON = "checkmark.square.fill"
_CHECK_OFF = "square"


def _paint_choice(btn, on, checked=False):
    if btn is None:
        return
    if checked:
        name = _CHECK_ON if on else _CHECK_OFF
    else:
        name = _CHOICE_ON if on else _CHOICE_OFF
    img = _sf_symbol(name, 13.0)
    if img is not None:
        btn.setImage_(img)
    btn.setContentTintColor_(
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.616, 0.561, 0.941, 1.0)
        if on
        else NSColor.colorWithCalibratedWhite_alpha_(0.42, 1.0)
    )


def _new_choice(title, x, y, w=160, on=False, checked=False):
    b = NSButton.alloc().initWithFrame_(NSMakeRect(x, y, w, 24))
    b.setButtonType_(NSButtonTypeMomentaryChange)  # 外观完全由我们给
    b.setBordered_(False)
    b.setImagePosition_(NSImageLeft)  # 图左字右
    b.setImageScaling_(2)
    b.setAlignment_(0)
    b.setAttributedTitle_(
        NSAttributedString.alloc().initWithString_attributes_(
            "  " + title,
            {
                NSForegroundColorAttributeName: NSColor.colorWithCalibratedWhite_alpha_(0.86, 1.0),
                NSFontAttributeName: NSFont.systemFontOfSize_(12),
            },
        )
    )
    _paint_choice(b, on, checked)
    return b


def _login_item_cached() -> bool:
    """先用缓存值铺界面，真实值由后台线程补。"""
    return bool(_LOGIN_CACHE["value"])


def _query_login_item() -> bool:
    try:
        out = subprocess.run(
            ["osascript", "-e",
             'tell application "System Events" to get the name of every login item'],
            capture_output=True, text=True, timeout=3,
        )
        return APP_NAME in (out.stdout or "").split()
    except Exception:
        logger.debug("settings: login item query failed", exc_info=True)
        return False


def _login_item_enabled() -> bool:
    return _query_login_item()


def _refresh_login_item_async(panel) -> None:
    """后台查一次登录项，回主线程更新开关。失败就当没开。"""
    def work():
        value = _query_login_item()
        _LOGIN_CACHE["value"] = value
        _LOGIN_CACHE["checked"] = True
        try:
            from Foundation import NSNumber

            panel.performSelectorOnMainThread_withObject_waitUntilDone_(
                "loginItemRefreshed:", NSNumber.numberWithBool_(value), False
            )
        except Exception:
            logger.debug("settings: login item refresh dispatch failed", exc_info=True)

    threading.Thread(target=work, daemon=True).start()


def _mic_devices():
    """枚举输入设备要几十毫秒；同一份列表在短时间内复用。"""
    now = time.monotonic()
    if _MIC_CACHE["devices"] and now - _MIC_CACHE["at"] < _MIC_TTL:
        return list(_MIC_CACHE["devices"])
    devices = recorder.Recorder.enumerate_inputs()[:12]
    _MIC_CACHE["devices"] = list(devices)
    _MIC_CACHE["at"] = now
    return devices


def _login_set_enabled(enabled: bool) -> bool:
    if enabled:
        script = (
            'tell application "System Events" to make login item at end '
            f'with properties {{path:"{APP_BUNDLE}", hidden:true}}'
        )
    else:
        script = f'tell application "System Events" to delete login item "{APP_NAME}"'
    try:
        r = subprocess.run(
            ["osascript", "-e", script], capture_output=True, timeout=3
        )
        ok = r.returncode == 0
        if ok:
            _LOGIN_CACHE["value"] = bool(enabled)
            _LOGIN_CACHE["checked"] = True
        return ok
    except Exception:
        logger.debug("settings: login item toggle failed", exc_info=True)
        return False


def _new_popup(panel, key, x, y, w=310):
    p = NSPopUpButton.alloc().initWithFrame_pullsDown_(
        NSMakeRect(x, y, w, 26), False
    )
    p.setBordered_(False)
    p.setWantsLayer_(True)
    if p.layer() is not None:
        p.layer().setBackgroundColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.06).CGColor()
        )
        p.layer().setCornerRadius_(7)
    p.setFont_(NSFont.systemFontOfSize_(12))
    p.setContentTintColor_(NSColor.colorWithCalibratedWhite_alpha_(0.88, 1.0))
    panel.popups[key] = p

    if key == "__mic__":
        p.addItemWithTitle_("系统默认")
        devices = _mic_devices()
        names = []
        for dev in devices:
            name = dev["name"] or f"device #{dev['index']}"
            if len(name) > 34:
                name = name[:32] + "…"
            p.addItemWithTitle_(name)
            names.append(dev["name"])
        panel.mic_device_names = names
        panel.popupValues[key] = [""] + names

        current = str(panel.app.config_get("input_device_name", "")).strip().lower()
        lowered = [n.lower()[:32] for n in names]
        idx = next(
            (i for i, n in enumerate(lowered) if n == current[: len(n)]), -1
        )
        if idx >= 0:
            p.selectItemAtIndex_(idx + 1)  # 第 0 项是系统默认
    else:
        defs = POPUP_DEFS[key]
        for text, _v in defs:
            p.addItemWithTitle_(text)
        panel.popupValues[key] = [v for _t, v in defs]
        current = panel.app.config_get(key, "")
        for i, (_t, v) in enumerate(defs):
            if cfg.values_match(v, current):  # 数值跨类型容差，回显与行为一致
                p.selectItemAtIndex_(i)
                break

    p.setTarget_(panel)
    p.setAction_("popupChanged:")
    return p


def _screen_recording_ok() -> bool:
    """屏幕录制权限是否已给。

    用 Map 自己的探针（真的问一次 ScreenCaptureKit），不用 Quartz 的
    `CGPreflightScreenCaptureAccess`——后者在某些版本上会误报，而真正决定
    Map 能不能工作的是 ScreenCaptureKit 能不能拿到窗口内容。
    """
    try:
        from .map import capture

        return capture.has_screen_permission()
    except Exception:
        return False


def _show_notice(text):
    """一行提示。

    注意：**不能写成 SettingsPanel 的方法**。PyObjC 会把类里的
    `_name(self, arg)` 当成 selector 处理，而它推断的签名是 0 参数，
    于是 import 阶段直接抛 BadPrototypeError——整个设置面板打不开。
    放模块级就没有这个问题。
    """
    try:
        from AppKit import NSAlert

        alert = NSAlert.alloc().init()
        alert.setMessageText_("Thistelles")
        alert.setInformativeText_(text)
        alert.runModal()
    except Exception:
        logger.debug("settings: notice failed", exc_info=True)


def _add_popup_row(panel, content, state, key):
    lb = _label(ROW_LABELS.get(key, key))
    lb.setFrameOrigin_(NSMakePoint(LABEL_X, state["y"] + 7))
    content.addSubview_(lb)
    p = _new_popup(panel, key, FIELD_X, state["y"], FIELD_W)
    content.addSubview_(p)
    state["y"] -= 36


class SettingsPanel(NSObject):
    """设置面板控制器：持有窗口与全部控件引用。"""

    def initWithApp_(self, app):
        self = objc.super(SettingsPanel, self).init()
        if not self:
            return None
        self.app = app
        self.window = None
        self.hotkeyField = None
        self.rerecordBtn = None
        self.resetHotkeyBtn = None
        self.paletteField = None
        self.mapField = None
        self.paletteRecordBtn = None
        self.captureTarget = "record"
        self.popups = {}          # config_key -> NSPopUpButton
        self.popupValues = {}     # config_key -> [存储值]
        self.mic_device_names = []

        self.modeBaseBtn = None
        self.modeMaxBtn = None
        self.variantFp16Btn = None
        self.variantQ4Btn = None
        self.keyToggleBtn = None
        self.keyPttBtn = None
        self.loginToggleBtn = None
        self.axStatus = None
        self.axBtn = None

        self.capturing = False
        self.captureListener = None
        self._policy_promoted = False
        self._login_touched = False
        self._login_on = False
        self._current_section = "常规"
        return self

    # ── 对外入口 ─────────────────────────────────────────────────

    def show(self):
        # 菜单栏应用是 accessory 政策，macOS 会静默拒绝其激活请求；
        # 临时提升为 regular 再激活（窗口级浮层 + 焦点双保险），关窗时还原
        self._promote_policy()
        self._activate_app()
        if self.window is not None:
            # 窗口留着复用，但内容要按当前配置重建，不能展示上次的旧值。
            self._reset_sections()
            self.window.makeKeyAndOrderFront_(None)
            return
        win = self._build_window()
        win.setReleasedWhenClosed_(False)  # 面板持有引用，防止重复开窗 use-after-free
        win.setLevel_(NSFloatingWindowLevel)  # 打开期间置顶，不被其它应用遮挡
        win.setDelegate_(self)
        win.center()
        self.window = win
        win.orderFrontRegardless()
        win.makeKeyAndOrderFront_(None)

    def windowWillClose_(self, notification):
        self.window = None  # 下次打开重建，控件状态与配置重新同步
        self._demote_policy()

    def _promote_policy(self):
        try:
            # 提升为 regular 前统一换上包里的 AppIcon.icns；
            # accessory 进程没有 Dock 图标缓存，旧图像也可能是空白的。
            self._policy_promoted = app_icon.promote_to_regular()
        except Exception:
            logger.debug("settings: policy promote failed", exc_info=True)

    def _demote_policy(self):
        if not self._policy_promoted:
            return
        # 输入面板还开着时，把「是我提升的」交给它，避免关设置时把面板打回 accessory。
        if getattr(self.app, "_slip_open", False):
            palette = getattr(self.app, "_palette", None)
            if palette is not None:
                palette._promoted = True
            self._policy_promoted = False
            return
        self._policy_promoted = False
        try:
            NSApplication.sharedApplication().setActivationPolicy_(
                NSApplicationActivationPolicyAccessory
            )
        except Exception:
            logger.debug("settings: policy demote failed", exc_info=True)

    def _activate_app(self):
        try:  # macOS 14+ 推荐；必须带 IgnoringOtherApps
            ok = NSRunningApplication.currentApplication().activateWithOptions_(
                NSApplicationActivateIgnoringOtherApps
            )
            if ok:
                return
        except Exception:
            pass
        try:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass

    # ── 布局构建 ─────────────────────────────────────────────────

    def _build_window(self):
        w, h = WIN_W, WIN_H
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((120, 120), (w, h)), 0, NSBackingStoreBuffered, False
        )
        win.setTitle_("Thistelles 设置")
        try:
            win.setAppearance_(
                NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua")
            )
        except Exception:
            logger.debug("settings: dark appearance unavailable", exc_info=True)
        win.setOpaque_(False)
        win.setBackgroundColor_(NSColor.clearColor())
        win.setMovableByWindowBackground_(True)
        win.setReleasedWhenClosed_(False)
        win.setLevel_(NSFloatingWindowLevel)

        root = NSView.alloc().initWithFrame_(((0, 0), (w, h)))
        root.setWantsLayer_(True)
        layer = root.layer()
        if layer is not None:
            layer.setBackgroundColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(0.043, 0.047, 0.054, 0.96).CGColor()
            )
            layer.setCornerRadius_(14)
            layer.setMasksToBounds_(True)
            layer.setBorderWidth_(1)
            layer.setBorderColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.08).CGColor())
        win.setContentView_(root)

        title = NSTextField.labelWithString_("设置")
        title.setFrame_(NSMakeRect(20, h - 38, 120, 20))
        title.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0))
        title.setFont_(NSFont.systemFontOfSize_(13))
        root.addSubview_(title)
        close = NSButton.buttonWithTitle_target_action_("×", self, "closePressed:")
        close.setFrame_(NSMakeRect(w - 40, h - 40, 24, 24))
        close.setBordered_(False)
        close.setContentTintColor_(NSColor.colorWithCalibratedWhite_alpha_(0.52, 1.0))
        close.setFont_(NSFont.systemFontOfSize_(16))
        root.addSubview_(close)

        side = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, SIDE_W, h - 48))
        side.setWantsLayer_(True)
        if side.layer() is not None:
            side.layer().setBackgroundColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.05).CGColor())
        root.addSubview_(side)
        self._section_buttons = {}
        for i, name in enumerate(("常规", "输出", "模型", "权限", "关于")):
            b = NSButton.buttonWithTitle_target_action_(name, self, "sectionPressed:")
            b.setFrame_(NSMakeRect(16, h - 100 - i * 40, 140, 30))
            b.setBordered_(False)
            b.setAlignment_(0)
            b.setFont_(NSFont.systemFontOfSize_(13))
            b.setContentTintColor_(NSColor.colorWithCalibratedWhite_alpha_(0.92 if i == 0 else 0.55, 1.0))
            b.setRepresentedObject_(name)
            side.addSubview_(b)
            self._section_buttons[name] = b

        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(SIDE_W + 10, SCROLL_Y, SECTION_W, SCROLL_H)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setBackgroundColor_(NSColor.clearColor())
        scroll.contentView().setDrawsBackground_(False)
        try:
            from AppKit import NSScrollerKnobStyleLight, NSScrollerStyleOverlay
            scroll.setAppearance_(
                __import__("AppKit").NSAppearance.appearanceNamed_(
                    __import__("AppKit").NSAppearanceNameDarkAqua
                )
            )
            scroll.setScrollerStyle_(NSScrollerStyleOverlay)
            scroll.setScrollerKnobStyle_(NSScrollerKnobStyleLight)
            scroll.setAutohidesScrollers_(True)
            scroller = scroll.verticalScroller()
            if scroller is not None:
                scroller.setAlphaValue_(0.45)
        except Exception:
            pass
        host = NSView.alloc().initWithFrame_(((0, 0), (SECTION_W, SECTION_H)))
        scroll.setDocumentView_(host)
        root.addSubview_(scroll)
        self._content_scroll = scroll
        self._content_host = host
        self._section_views = {}

        self._show_section("常规")
        return win

    # ── 分区（按需构建）──────────────────────────────────────────

    def _section_frame(self):
        return NSView.alloc().initWithFrame_(((0, 0), (SECTION_W, SECTION_H)))

    def _section_state(self):
        return {"y": SECTION_H - 60}

    def _section_header(self, view, title):
        label = NSTextField.labelWithString_(title)
        label.setFrame_(NSMakeRect(LABEL_X, SECTION_H - 35, 300, 24))
        label.setFont_(NSFont.systemFontOfSize_weight_(16, 0.35))
        label.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.92, 1.0))
        view.addSubview_(label)

    def _build_general(self):
        view = self._section_frame()
        self._section_header(view, "常规")
        state = self._section_state()

        # 三行快捷键共用一条布局：字段 / 重新录制 / 恢复默认 右缘都收在 FIELD_R。
        rows = (
            ("录音快捷键", "hotkeyField", "rerecordBtn", "resetHotkeyBtn",
             "startCapture:", "resetHotkey:", "hotkey"),
            ("输入快捷键", "paletteField", "paletteRecordBtn", "paletteResetBtn",
             "startPaletteCapture:", "resetPaletteHotkey:", "palette_hotkey"),
            ("截图快捷键", "mapField", "mapRecordBtn", "mapResetBtn",
             "startMapCapture:", "resetMapHotkey:", "map_hotkey"),
        )
        for text, field_attr, btn_attr, reset_attr, capture_sel, reset_sel, key in rows:
            lb = _label(text)
            lb.setFrameOrigin_(NSMakePoint(LABEL_X, state["y"] + 7))
            view.addSubview_(lb)

            field = _style_hotkey_field(
                NSTextField.textFieldWithString_(
                    symbol_for(str(self.app.config_get(key, "")))
                )
            )
            field.setFrame_(NSMakeRect(FIELD_X, state["y"], FIELD_W - BTN1_W - BTN_W - BTN_GAP * 2, 28))
            view.addSubview_(field)
            setattr(self, field_attr, field)

            btn = _new_button("重新录制", FIELD_R - BTN1_W - BTN_W - BTN_GAP, state["y"], BTN1_W, 26)
            btn.setTarget_(self)
            btn.setAction_(capture_sel)
            view.addSubview_(btn)
            setattr(self, btn_attr, btn)

            reset = _new_button("恢复默认", BTN2_X, state["y"], BTN_W, 26)
            reset.setTarget_(self)
            reset.setAction_(reset_sel)
            view.addSubview_(reset)
            setattr(self, reset_attr, reset)
            state["y"] -= 36

        state["y"] -= 12
        lb = _label("开机自启")
        lb.setFrameOrigin_(NSMakePoint(LABEL_X, state["y"] + 7))
        view.addSubview_(lb)
        self._login_on = _login_item_cached()
        self.loginToggleBtn = _new_choice("", FIELD_X, state["y"] - 2, 28, on=self._login_on, checked=True)
        self.loginToggleBtn.setTarget_(self); self.loginToggleBtn.setAction_("loginChanged:")
        view.addSubview_(self.loginToggleBtn)
        if not _LOGIN_CACHE["checked"]:
            _refresh_login_item_async(self)
        return view

    def _build_output(self):
        view = self._section_frame()
        self._section_header(view, "输出")
        state = self._section_state()
        _add_popup_row(self, view, state, "output_mode")
        _add_popup_row(self, view, state, "language")
        _add_popup_row(self, view, state, "ui_language")
        _add_popup_row(self, view, state, "history_limit")
        _add_popup_row(self, view, state, "auto_stop_silence_s")
        _add_popup_row(self, view, state, "max_record_s")
        _add_popup_row(self, view, state, "__mic__")
        return view

    def _build_model(self):
        view = self._section_frame()
        self._section_header(view, "模型")
        state = self._section_state()
        lb = _label("精度模式"); lb.setFrameOrigin_(NSMakePoint(LABEL_X, state["y"] + 7)); view.addSubview_(lb)
        cur = str(self.app.config_get("mode", "base"))
        self.modeBaseBtn = _new_choice("标准 base", FIELD_X, state["y"], 160, on=(cur != "max"))
        self.modeBaseBtn.setTarget_(self); self.modeBaseBtn.setAction_("precisionChanged:")
        view.addSubview_(self.modeBaseBtn)
        self.modeMaxBtn = _new_choice("高精度 turbo", FIELD_X + 168, state["y"], 160, on=(cur == "max"))
        self.modeMaxBtn.setTarget_(self); self.modeMaxBtn.setAction_("precisionChanged:")
        view.addSubview_(self.modeMaxBtn)
        state["y"] -= 36

        lb = _label("模型量化"); lb.setFrameOrigin_(NSMakePoint(LABEL_X, state["y"] + 7)); view.addSubview_(lb)
        cur_v = str(self.app.config_get("model_variant", "fp16"))
        self.variantFp16Btn = _new_choice("fp16", FIELD_X, state["y"], 160, on=(cur_v != "q4"))
        self.variantFp16Btn.setTarget_(self); self.variantFp16Btn.setAction_("variantChanged:")
        view.addSubview_(self.variantFp16Btn)
        self.variantQ4Btn = _new_choice("q4 省内存", FIELD_X + 168, state["y"], 160, on=(cur_v == "q4"))
        self.variantQ4Btn.setTarget_(self); self.variantQ4Btn.setAction_("variantChanged:")
        view.addSubview_(self.variantQ4Btn)
        state["y"] -= 36

        _add_popup_row(self, view, state, "model_idle_unload_min")
        return view

    def _build_permissions(self):
        view = self._section_frame()
        self._section_header(view, "权限")
        y = self._section_state()["y"]
        ax_ok = ins.accessibility_trusted(prompt=False)
        label = "辅助功能：已授权" if ax_ok else "辅助功能未授权——请在列表中勾选 Thistelles"
        self.axStatus = NSTextField.labelWithString_(label)
        self.axStatus.setFrame_(NSMakeRect(LABEL_X, y, BTN2_X - LABEL_X - 12, 18))
        self.axStatus.setFont_(NSFont.systemFontOfSize_(12))
        self.axStatus.setTextColor_(
            NSColor.colorWithCalibratedWhite_alpha_(0.55, 1) if ax_ok else NSColor.systemRedColor()
        )
        view.addSubview_(self.axStatus)
        if not ax_ok:
            self.axBtn = _new_button("前往授权", BTN2_X, y - 4, BTN_W, 24)
            self.axBtn.setTarget_(self); self.axBtn.setAction_("openAccessibility:")
            view.addSubview_(self.axBtn)
        y -= 40
        screen_ok = _screen_recording_ok()
        label = "屏幕录制：已授权（Map 截图可用）" if screen_ok else "屏幕录制未授权——Map 截图不可用"
        self.screenStatus = NSTextField.labelWithString_(label)
        self.screenStatus.setFrame_(NSMakeRect(LABEL_X, y, BTN2_X - LABEL_X - 12, 18))
        self.screenStatus.setFont_(NSFont.systemFontOfSize_(12))
        self.screenStatus.setTextColor_(
            NSColor.colorWithCalibratedWhite_alpha_(0.55, 1) if screen_ok else NSColor.systemRedColor()
        )
        view.addSubview_(self.screenStatus)
        if not screen_ok:
            self.screenBtn = _new_button("前往授权", BTN2_X, y - 4, BTN_W, 24)
            self.screenBtn.setTarget_(self); self.screenBtn.setAction_("openScreenRecording:")
            view.addSubview_(self.screenBtn)
        return view

    def _build_about(self):
        view = self._section_frame()
        self._section_header(view, "关于")
        y = self._section_state()["y"]
        # 关于页是一列整宽的行：左缘与标题齐，右缘与其它页收在同一条线。
        for title, sel in (
            ("自定义词典", "openCorrections:"),
            ("数据目录", "openDataDir:"),
            ("更换目录", "chooseDataDir:"),
            ("GitHub 仓库", "openGitHub:"),
        ):
            b = NSButton.buttonWithTitle_target_action_(title, self, sel)
            b.setFrame_(NSMakeRect(LABEL_X, y, FIELD_R - LABEL_X, 30))
            b.setBordered_(False)
            b.setAlignment_(0)
            b.setFont_(NSFont.systemFontOfSize_(13))
            b.setContentTintColor_(NSColor.colorWithCalibratedWhite_alpha_(0.82, 1.0))
            view.addSubview_(b)
            y -= 38
        ver = NSTextField.labelWithString_(f"v{self.app.version_string()}")
        ver.setFrame_(NSMakeRect(LABEL_X, y - 8, 200, 16))
        ver.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(0.42, 1))
        ver.setFont_(NSFont.systemFontOfSize_(11))
        view.addSubview_(ver)
        return view

    def _show_section(self, name):
        self._current_section = name
        builders = {
            "常规": self._build_general,
            "输出": self._build_output,
            "模型": self._build_model,
            "权限": self._build_permissions,
            "关于": self._build_about,
        }
        if name not in self._section_views:
            self._section_views[name] = builders[name]()
            self._content_host.addSubview_(self._section_views[name])
        for key, view in self._section_views.items():
            view.setHidden_(key != name)
        target = self._section_views[name]
        self._content_host.setFrameSize_((SECTION_W, SECTION_H))
        scroll = getattr(self, "_content_scroll", None)
        if scroll is not None:
            view_h = float(scroll.contentView().frame().size.height)
            scroll.contentView().scrollToPoint_((0, 0))
            scroll.reflectScrolledClipView_(scroll.contentView())
        for key, btn in self._section_buttons.items():
            btn.setContentTintColor_(
                NSColor.colorWithCalibratedWhite_alpha_(0.92 if key == name else 0.55, 1.0)
            )

    # ── 事件路由 ─────────────────────────────────────────────────

    def closePressed_(self, sender):
        # 无边框窗口没有 NSWindowStyleMaskClosable，performClose_ 不会关窗。
        # 不 close 而是 orderOut：窗口与控件树留着，下次打开不用重建（冷启 0.8s）。
        if self.window is None:
            return
        if self.capturing:
            self._finish_capture(cancel=True)
        self.window.orderOut_(None)
        self._demote_policy()

    def _reset_sections(self):
        """重开设置：丢掉旧分区视图，重建当前分区，配置与权限状态重新同步。"""
        for view in list(getattr(self, "_section_views", {}).values()):
            try:
                view.removeFromSuperview()
            except Exception:
                pass
        self._section_views = {}
        self.popups = {}
        self.popupValues = {}
        self.mic_device_names = []
        self.axStatus = None
        self.screenStatus = None
        name = getattr(self, "_current_section", "常规")
        self._show_section(name)

    def sectionPressed_(self, sender):
        self._show_section(str(sender.representedObject() or ""))

    def popupChanged_(self, sender):
        for key, btn in self.popups.items():
            if btn == sender:
                idx = int(sender.indexOfSelectedItem())
                values = self.popupValues.get(key, [])
                if 0 <= idx < len(values):
                    self.app.apply_config(key, values[idx])
                return

    def precisionChanged_(self, sender):
        value = "max" if sender == self.modeMaxBtn else "base"
        _paint_choice(self.modeBaseBtn, value != "max")
        _paint_choice(self.modeMaxBtn, value == "max")
        self.app.apply_config("mode", value)

    def variantChanged_(self, sender):
        value = "q4" if sender == self.variantQ4Btn else "fp16"
        _paint_choice(self.variantFp16Btn, value != "q4")
        _paint_choice(self.variantQ4Btn, value == "q4")
        self.app.apply_config("model_variant", value)

    def keyModeChanged_(self, sender):
        value = "ptt" if sender == self.keyPttBtn else "toggle"
        self.app.apply_config("hotkey_mode", value)

    def loginChanged_(self, sender):
        enabled = not bool(getattr(self, "_login_on", False))
        self._login_touched = True
        self._login_on = enabled
        _paint_choice(sender, enabled, checked=True)
        if not _login_set_enabled(enabled):
            self._login_on = not enabled  # 失败回滚勾选态
            _paint_choice(sender, self._login_on, checked=True)
            logger.warning("settings: login item toggle failed")

    def loginItemRefreshed_(self, sender):
        """后台查完登录项：没被用户动过才覆盖勾选态。"""
        if getattr(self, "_login_touched", False):
            return
        btn = getattr(self, "loginToggleBtn", None)
        if btn is None:
            return
        try:
            self._login_on = bool(sender.boolValue())
            _paint_choice(btn, self._login_on, checked=True)
        except Exception:
            logger.debug("settings: login item refresh apply failed", exc_info=True)

    # ── 快捷键捕获 ───────────────────────────────────────────────
    # 成熟做法（Raycast/Superwhisper 同类）：捕获期全局吞键——
    # 1) 不依赖本窗口是否聚焦（accessory 应用激活常被拒，本地监听收不到）
    # 2) 按键不会泄漏给其它应用，避免误触系统/其它 app 快捷键

    def startCapture_(self, sender):
        self._begin_capture("record")

    def startPaletteCapture_(self, sender):
        self._begin_capture("palette")

    # 三个热键的控件与配置键。原先写成 if/else 两分支，加第三个键就得改四处；
    # 改成查表，加键只动这张表。
    _HOTKEY_ROWS = {
        "record": ("hotkeyField", "rerecordBtn", "hotkey"),
        "palette": ("paletteField", "paletteRecordBtn", "palette_hotkey"),
        "map": ("mapField", "mapRecordBtn", "map_hotkey"),
    }

    def _capture_widgets(self):
        field_name, btn_name, key = self._HOTKEY_ROWS.get(
            self.captureTarget, self._HOTKEY_ROWS["record"]
        )
        return getattr(self, field_name, None), getattr(self, btn_name, None), key

    def _other_hotkeys(self, key):
        """本键之外其它热键的当前值，用来判撞。"""
        return [
            str(self.app.config_get(k, ""))
            for k in (v[2] for v in self._HOTKEY_ROWS.values())
            if k != key
        ]

    def _begin_capture(self, target):
        if self.capturing:
            self._finish_capture(cancel=True)
            return
        self.captureTarget = target
        self.capturing = True
        field, btn, _key = self._capture_widgets()
        btn.setTitle_("按下组合键… Esc 取消")
        field.setStringValue_("…")
        self.app.suspend_global_hotkeys()
        self.captureListener = hotkeys.CaptureTap(self._capture_key)
        if not self.captureListener.start():
            self._finish_capture(cancel=True)
            field.setStringValue_("捕获失败（辅助功能权限？）")

    def _capture_key(self, vk: int, flags: int):
        """tap 线程回调：只做纯计算，UI 更新经主线程选择器落地。"""
        if is_cancel_keycode(vk):
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "cancelCapture:", None, False
            )
            return
        mods = flags_to_mods(flags)
        ch = base_char_from_vk(vk)
        if not mods or not ch:
            return  # 必须携带至少一个修饰键；事件已被 tap 吞掉
        hk = canonical_hotkey(mods, ch)
        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "applyCapture:", hk, False
        )

    def applyCapture_(self, hk):
        """主线程落地：回显 + 持久化 + 重挂全局热键。两个热键不能是同一个组合。"""
        if not self.capturing:
            return
        field, _btn, key = self._capture_widgets()
        if hk in self._other_hotkeys(key):
            logger.info("settings: %s collides with another hotkey", hk)
            field.setStringValue_(symbol_for(str(self.app.config_get(key, ""))))
            self._finish_capture(cancel=True)
            return
        field.setStringValue_(symbol_for(hk))
        self.app.apply_config(key, hk)
        self._finish_capture(cancel=False)

    def resetHotkey_(self, sender):
        self._reset_hotkey("hotkey")

    def resetPaletteHotkey_(self, sender):
        self._reset_hotkey("palette_hotkey")

    def startMapCapture_(self, sender):
        self._begin_capture("map")

    def resetMapHotkey_(self, sender):
        self._reset_hotkey("map_hotkey")

    def _reset_hotkey(self, key):
        """恢复出厂默认；捕获进行中则先取消捕获。"""
        if self.capturing:
            self._finish_capture(cancel=True)
        default = cfg.DEFAULTS[key]
        field_name = next(
            (v[0] for v in self._HOTKEY_ROWS.values() if v[2] == key),
            "hotkeyField",
        )
        field = getattr(self, field_name, None)
        if field is not None:
            field.setStringValue_(symbol_for(default))
        self.app.apply_config(key, default)

    def cancelCapture_(self, _):
        if not self.capturing:
            return
        field, _btn, key = self._capture_widgets()
        field.setStringValue_(symbol_for(str(self.app.config_get(key, ""))))
        self._finish_capture(cancel=True)

    def _finish_capture(self, cancel=False):
        if self.captureListener is not None:
            try:
                self.captureListener.stop()
            except Exception:
                pass
            self.captureListener = None
        self.capturing = False
        _field, btn, _key = self._capture_widgets()
        if btn is not None:
            btn.setTitle_("重新录制")
        if cancel:
            self.app.resume_global_hotkeys()

    # ── 底部链接 ─────────────────────────────────────────────────

    def openCorrections_(self, sender):
        vocab.reveal_corrections()

    def openDataDir_(self, sender):
        """打开数据目录本身，不是里面某个文件。"""
        import subprocess

        paths.ensure()
        subprocess.Popen(["open", str(paths.root())])

    def chooseDataDir_(self, sender):
        """选一个新的数据目录。

        只改配置，**不搬已有数据**——搬文件是破坏性操作，静默搬运容易丢东西。
        改完由下一次写入生效，并在面板上告诉用户旧数据还在原处。
        """
        from AppKit import NSOpenPanel

        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(False)
        panel.setCanChooseDirectories_(True)
        panel.setAllowsMultipleSelection_(False)
        panel.setCanCreateDirectories_(True)
        panel.setPrompt_("选择")
        panel.setMessage_("选择存放历史、账本与截图缓存的位置。已有数据不会被搬动。")
        if panel.runModal() != 1:  # NSModalResponseOK
            return
        chosen = panel.URLs()[0].path()
        cfg_now = cfg.load()
        cfg_now["data_dir"] = chosen
        cfg.save(cfg_now)
        _show_notice(f"数据目录已改为 {chosen}。已有数据仍在原处，需要时请手动搬。")

    def openScreenRecording_(self, sender):
        """打开「屏幕录制」隐私面板。

        先真的触发一次抓屏请求：系统只有在应用**尝试过**抓屏后才会把它列进
        那个面板，否则用户找不到可勾选的条目（与辅助功能那边同一个坑）。
        """
        try:
            from .map import capture

            capture.has_screen_permission()
        except Exception:
            logger.debug("settings: screen probe failed", exc_info=True)
        try:
            subprocess.Popen(
                ["open",
                 "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"]
            )
        except Exception:
            logger.debug("settings: open screen recording pane failed", exc_info=True)

    def openGitHub_(self, sender):
        webbrowser.open(GITHUB_URL)

    def openAccessibility_(self, sender):
        # 先以弹窗方式正式请求一次：让本应用注册进系统「辅助功能」列表，
        # 否则用户在设置面板里找不到可勾选的条目
        try:
            ins.accessibility_trusted(prompt=True)
        except Exception:
            logger.debug("settings: ax prompt failed", exc_info=True)
        try:
            subprocess.Popen(
                ["open",
                 "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"]
            )
        except Exception:
            logger.debug("settings: open AX pane failed", exc_info=True)


def show_settings(app) -> SettingsPanel:
    """对外入口：创建或聚焦设置窗口。"""
    panel = getattr(app, "_settings_panel", None)
    if panel is None:
        panel = SettingsPanel.alloc().initWithApp_(app)
        app._settings_panel = panel
    panel.show()
    return panel
