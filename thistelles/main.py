import os
import queue
import threading
import time

import pyperclip
import rumps

from . import config as cfg
from . import history as hist
from . import hotkeys
from . import inserter as ins
from . import log as log_mod
from . import notifications as notif
from . import paths
from . import pipe
from . import profile_pack
from . import recorder
from . import transcriber
from . import vocab
from . import waveform
from .map import runner as map_runner

logger = log_mod.get_logger()


def _call_after(fn) -> bool:
    """把回调直接投到主线程执行；PyObjC 不在时退回 0.1s 轮询队列。"""
    try:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(fn)
        return True
    except Exception:
        logger.debug("main: callAfter unavailable", exc_info=True)
        return False


def _app_version() -> str:
    try:
        from importlib.metadata import version

        return version("thistelles")
    except Exception:
        return "?"


def _build_stamp() -> str:
    """核心模块 mtime 指纹：日志里一眼识别「跑的是不是新代码」。"""
    try:
        import hashlib

        h = hashlib.sha1()
        base = os.path.dirname(__file__)
        for name in ("main.py", "hotkeys.py", "settings_window.py", "vocab.py", "palette.py", "pipe.py"):
            p = os.path.join(base, name)
            if os.path.exists(p):
                h.update(name.encode())
                h.update(str(int(os.path.getmtime(p))).encode())
        return h.hexdigest()[:8]
    except Exception:
        return "?"


def _mic_permission() -> str:
    """返回 granted / not_determined / denied / restricted / unknown。"""
    try:
        from AVFoundation import AVMediaTypeAudio, AVCaptureDevice

        status = int(
            AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio)
        )
        return {
            0: "not_determined",
            1: "authorized",
            2: "denied",
            3: "restricted",
        }.get(status, "unknown")
    except Exception:
        return "unknown"


def notify(title: str, subtitle: str, message: str):
    notif.post(title, subtitle, message)


_ASSETS_DIR = os.path.join(os.path.dirname(__file__), "assets")


def _asset_path(name: str) -> str:
    return os.path.join(_ASSETS_DIR, name)



def _play_sound(name: str):
    from AppKit import NSSound

    path = str(paths.sounds_dir() / f"{name}.wav")
    if not os.path.exists(path):
        path = _asset_path(f"{name}.wav")
    if not os.path.exists(path):
        path = f"/System/Library/Sounds/{name}.aiff"
        if not os.path.exists(path):
            return
    NSSound.alloc().initWithContentsOfFile_byReference_(path, True).play()



HISTORY_LIMITS = [50, 100, 200]
MODES = ["base", "max"]

UI_STRINGS = {
    "zh-CN": {
        "start": "开始录音",
        "stop": "停止录音",
        "transcribing_cancel": "转写中… 点击取消",
        "history": "历史记录",
        "history_search": "搜索历史…",
        "history_pin": "📌 序号置顶/取消…",
        "history_export": "导出历史…",
        "history_reinsert": "再次插入",
        "history_clear_search": "✕ 显示全部",
        "history_no_match": "无匹配结果",
        "profile_export": "导出配置与语料…",
        "profile_import": "导入配置与语料…",
        "notify_profile_exported": "已导出配置与语料",
        "notify_profile_imported": "已导入配置与语料",
        "notify_profile_import_hint": "覆盖同名文件，不合并，也不删除压缩包里没有的文件",
        "notify_profile_failed": "资料包操作失败",
        "notify_profile_empty": "压缩包里没有可导入的文件",
        "dlg_ok": "确定",
        "dlg_cancel": "取消",
        "dlg_search_prompt": "输入关键词过滤历史记录：",
        "dlg_pin_prompt": "输入列表序号，置顶/取消置顶该条：",
        "notify_pinned": "已置顶",
        "notify_unpinned": "已取消置顶",
        "notify_export_done": "已导出 {} 条",
        "notify_invalid_index": "无效序号",
        "perm_check_title": "权限提示",
        "perm_missing_ax": "辅助功能权限未授权，全局快捷键不可用。系统设置 → 隐私与安全性 → 辅助功能",
        "perm_missing_mic": "麦克风权限被拒绝，无法录音。系统设置 → 隐私与安全性 → 麦克风",
        "language": "切换语言",
        "mode": "精度模式",
        "base": "标准",
        "max": "高精度",
        "limit": "历史上限",
        "output": "输出方式",
        "out_paste": "插入光标处",
        "out_both": "插入并保留剪贴板",
        "out_clipboard": "仅复制剪贴板",
        "keymode": "按键模式",
        "km_toggle": "点击切换",
        "km_ptt": "按住说话",
        "no_history": "暂无记录",
        "clear_history": "清空历史",
        "quit": "退出",
        "settings_open": "设置",
        "snippets_open": "片段…",
        "templates_open": "文本模板…",
        "templates_title": "模板",
        "templates_hint": "模板是骨架：在输入面板里用 ←→ 选、↩ 进入。正文里的 {名字} 和 | 是插值位，Tab 依次跳；其余文字在使用时不可删。",
        "templates_invalid_name": "模板名不能为空。",
        "templates_invalid_body": "正文不能为空。",
        "templates_saved": "已保存。",
        "templates_deleted": "已删除。",
        "snippets_title": "片段",
        "snippets_hint": "记号后面在面板里按空格就会换成正文；正文里的 | 是光标。保存后下一次按空格即生效，无需重启。",
        "snippets_token_label": "记号（只填 addr 会自动存成 ;addr）",
        "snippets_body_label": "正文",
        "snippets_new": "新建",
        "snippets_save": "保存",
        "snippets_delete": "删除选中",
        "snippets_saved": "已保存",
        "snippets_deleted": "已删除",
        "snippets_invalid": "记号或正文无效",
        "snippets_invalid_body": "正文是空的",
        "snippets_invalid_token": "记号无效",
        "dlg_snippet_name": "给这段起个记号",
        "snippet_saved": "已存成片段",
        "palette": "输入",
        "palette_empty": "先在这里说完。",
        "palette_send": "↩ 送出 · ⇧↩ 换行 · # 选技能 · ; 选片段",
        "palette_skill_more": "还有 {} 个技能，继续输入缩小范围",
        "palette_template_pick": "←→ 选模板 · ↩ 进入 · 直接打字则是草稿",
        "palette_template_hint": "Tab 下一处 · ⌘↩ 或长按 ↩ 送出 · Esc 退出",
        "palette_template_locked": "模板内容不可删，按 Esc 退出模板",
        "palette_tag_preview": "片段原文",
        "palette_tab": "⇥ 补全 · ↩ 送出",
        "palette_fill": "↩ 填入",
        "palette_snippet_edit": "⌘S 把这段存成片段",
        "palette_snippet_bound": "⌘S 保存这条",
        "palette_snippet_delete": "删除",
        "palette_image_copy": "复制图片",
        "palette_image_delete": "删除图片",
        "palette_image_copied": "图片已复制",
        "palette_image_deleted": "图片已删除",
        "palette_image_expired": "图片超过 {} 秒，已自动移除",
        "palette_ripen": "结成一刺",
        "palette_paste": "插入光标",
        "palette_both": "插入并保留",
        "palette_clipboard": "仅复制",
        "palette_export": "已结的刺",
        "notify_ripened": "已结成一刺",
        "transcribing_cancel": "转写中… 点击取消",
        "notify_title": "语音输入",
        "notify_busy": "上一段还在转写中，请稍候",
        "notify_copied": "已复制到剪贴板",
        "notify_pasted": "已插入到光标处",
        "notify_insert_failed": "没能插入到光标处",
        "notify_fail": "未识别到语音",
        "notify_cancelled": "已取消",
        "notify_retry": "请重试",
        "notify_model_error": "模型加载失败，请重新安装或切换为标准模式",
        "notify_inference_error": "转写出错，请重试",
    },
    "en-US": {
        "start": "Start Recording",
        "stop": "Stop Recording",
        "transcribing_cancel": "Transcribing… Click to Cancel",
        "history": "History",
        "history_search": "Search History…",
        "history_pin": "📌 Pin/Unpin by #…",
        "history_export": "Export History…",
        "history_reinsert": "Insert Again",
        "history_clear_search": "✕ Show All",
        "history_no_match": "No Matches",
        "profile_export": "Export Settings & Corpus…",
        "profile_import": "Import Settings & Corpus…",
        "notify_profile_exported": "Exported settings & corpus",
        "notify_profile_imported": "Imported settings & corpus",
        "notify_profile_import_hint": "Overwrites same-named files, does not merge, and leaves files absent from the zip untouched",
        "notify_profile_failed": "Profile pack failed",
        "notify_profile_empty": "No importable files in the zip",
        "dlg_ok": "OK",
        "dlg_cancel": "Cancel",
        "dlg_search_prompt": "Keyword to filter history:",
        "dlg_pin_prompt": "Entry number from the list above to pin/unpin:",
        "notify_pinned": "Pinned",
        "notify_unpinned": "Unpinned",
        "notify_export_done": "Exported {} entries",
        "notify_invalid_index": "Invalid number",
        "perm_check_title": "Permissions",
        "perm_missing_ax": "Accessibility permission missing — hotkeys disabled. System Settings → Privacy & Security → Accessibility",
        "perm_missing_mic": "Microphone permission denied — recording unavailable. System Settings → Privacy & Security → Microphone",
        "language": "Language",
        "mode": "Mode",
        "base": "Base",
        "max": "Max",
        "limit": "History Limit",
        "output": "Output Mode",
        "out_paste": "Insert at Cursor",
        "out_both": "Insert & Keep Clipboard",
        "out_clipboard": "Copy Only",
        "keymode": "Key Mode",
        "km_toggle": "Click Toggle",
        "km_ptt": "Hold to Talk",
        "no_history": "No Records",
        "clear_history": "Clear History",
        "quit": "Quit",
        "settings_open": "Settings",
        "snippets_open": "Snippets…",
        "templates_open": "Text templates…",
        "templates_title": "Templates",
        "templates_hint": "Templates are skeletons: in the panel press ←→ to pick, ↩ to enter. {name} and | in the body are slots — Tab jumps between them; the rest cannot be deleted while using it.",
        "templates_invalid_name": "Template name cannot be empty.",
        "templates_invalid_body": "Body cannot be empty.",
        "templates_saved": "Saved.",
        "templates_deleted": "Deleted.",
        "snippets_title": "Snippets",
        "snippets_hint": "Type a token in the panel and press Space to drop in the body; | in the body is the cursor. Saved snippets work on the next Space, no restart.",
        "snippets_token_label": "Token (bare addr is saved as ;addr)",
        "snippets_body_label": "Body",
        "snippets_new": "New",
        "snippets_save": "Save",
        "snippets_delete": "Delete Selected",
        "snippets_saved": "Saved",
        "snippets_deleted": "Deleted",
        "snippets_invalid": "Invalid token or body",
        "snippets_invalid_body": "Body is empty",
        "snippets_invalid_token": "Invalid token",
        "dlg_snippet_name": "Name this snippet",
        "snippet_saved": "Saved as snippet",
        "palette": "Compose",
        "palette_empty": "Say it here first.",
        "palette_send": "↩ Send · ⇧↩ Line · # skills · ; snippets",
        "palette_skill_more": "{} more skills — keep typing to narrow",
        "palette_template_pick": "←→ pick template · ↩ enter · ⌘←→ always switches · type to draft",
        "palette_template_hint": "Tab next · ⌘↩ or hold ↩ sends · Esc leaves",
        "palette_template_locked": "Template text is fixed. Press Esc to leave.",
        "palette_tag_preview": "Snippet source",
        "palette_tab": "⇥ Complete · ↩ Send",
        "palette_fill": "↩ Use",
        "palette_snippet_edit": "⌘S Save this text",
        "palette_snippet_bound": "⌘S Save this one",
        "palette_snippet_delete": "Delete",
        "palette_image_copy": "Copy Image",
        "palette_image_delete": "Delete Image",
        "palette_image_copied": "Image copied",
        "palette_image_deleted": "Image deleted",
        "palette_image_expired": "Images older than {}s were removed",
        "palette_ripen": "Thorn",
        "palette_paste": "Insert",
        "palette_both": "Insert and keep",
        "palette_clipboard": "Copy only",
        "palette_export": "Thorns",
        "notify_ripened": "Thorn kept",
        "transcribing_cancel": "Transcribing… Click to Cancel",
        "notify_title": "Thistelles",
        "notify_busy": "Still transcribing previous clip, please wait",
        "notify_copied": "Copied to Clipboard",
        "notify_pasted": "Inserted at Cursor",
        "notify_insert_failed": "Could Not Insert at Cursor",
        "notify_fail": "No Speech Detected",
        "notify_cancelled": "Cancelled",
        "notify_retry": "Please try again",
        "notify_model_error": "Model load failed. Reinstall or switch to Base mode.",
        "notify_inference_error": "Transcription failed. Please retry.",
    },
}


class VoiceInputApp(rumps.App):
    def __init__(self):
        self._toggling = False
        self._transcribing = False
        self._last_text = ""
        self._cancel_event: threading.Event | None = None
        self._silence_since: float | None = None
        self._sleep_assertion = None
        self._notify_auth_timer = None
        self._hotkey_resume_timer = None

        self._config = cfg.load()
        logger.info(
            "config loaded: language=%s mode=%s hotkey=%s build=%s",
            self._config.get("language"),
            self._config.get("mode"),
            self._config.get("hotkey"),
            _build_stamp(),
        )

        self._icon_idle = _asset_path("mic_idle.png")
        self._icon_rec = _asset_path("mic_rec.png")
        transcriber.set_variant(self._config.get("model_variant", "fp16"))
        super().__init__("", icon=self._icon_idle, template=True, quit_button=None)
        self._queue: queue.Queue = queue.Queue()
        self._recorder = recorder.Recorder()
        self._waveform = waveform.WaveformOverlay(self._config)
        self._hotkey_listener = None
        self._hotkeys_suspended = False
        self._hotkey_retry_timer: threading.Timer | None = None

        self._toggle_item = rumps.MenuItem(self._tr("start"))
        self._toggle_item.set_callback(self._on_toggle_clicked)
        self._palette = None
        self._slip_open = False
        self._palette_item = rumps.MenuItem(self._tr("palette"))
        self._palette_item.set_callback(lambda _: self._toggle_palette())

        self._quit_item = rumps.MenuItem(self._tr("quit"))
        self._quit_item.set_callback(lambda _: rumps.quit_application())

        self._history_menu = rumps.MenuItem(self._tr("history"))
        self._history_query: str | None = None
        self._history_rows: list[dict] = []
        self._history_search_item = rumps.MenuItem(self._tr("history_search"))
        self._history_search_item.set_callback(self._on_history_search)
        self._history_pin_item = rumps.MenuItem(self._tr("history_pin"))
        self._history_pin_item.set_callback(self._on_history_pin_dialog)
        self._history_export_item = rumps.MenuItem(self._tr("history_export"))
        self._history_export_item.set_callback(self._on_history_export)
        # 「再次插入」复用 _last_text：只投递，不写历史、不记账。
        self._history_reinsert_item = rumps.MenuItem(self._tr("history_reinsert"))
        self._dialog_pending = False

        self._settings_item = rumps.MenuItem(self._tr("settings_open"))
        self._settings_item.set_callback(lambda _: self.open_settings())

        self._templates_panel = None
        self._profile_export_item = rumps.MenuItem(self._tr("profile_export"))
        self._profile_export_item.set_callback(self._on_profile_export)
        self._profile_import_item = rumps.MenuItem(self._tr("profile_import"))
        self._profile_import_item.set_callback(self._on_profile_import)

        self.menu = [
            self._toggle_item,
            self._palette_item,
            None,
            self._history_menu,
            self._settings_item,
            None,
            self._profile_export_item,
            self._profile_import_item,
            None,
            self._quit_item,
        ]

        self._refresh_ui()
        self._rebuild_history()
        self._timer_amp = None
        vocab.ensure_correction_file()
        t = threading.Timer(1.0, self._sync_hotkey)
        t.daemon = True
        t.start()
        self._check_permissions_async()
        self._timer = rumps.Timer(self._poll_queue, 0.1)
        self._timer.start()
        self._notify_auth_timer = threading.Timer(
            2.0, notif.ensure_authorization
        )
        self._notify_auth_timer.daemon = True
        self._notify_auth_timer.start()
        logger.info("app: ready")

        threading.Thread(
            target=self._preload_model,
            args=(
                self._config.get("mode", "base"),
                float(self._config.get("model_idle_unload_min", 30) or 0),
            ),
            daemon=True,
        ).start()

    def _preload_model(self, mode: str, idle_unload_min: float = 0.0):
        transcriber.preload(mode, idle_unload_min)

    # ── 对外公共接口（设置窗口 / 菜单共用）────────────────────

    def config_get(self, key, default=None):
        return self._config.get(key, default)

    def version_string(self) -> str:
        return _app_version()

    def apply_config(self, key, value):
        """配置变更统一路由：持久化 + 触发对应副作用（单一真相源）。

        注意顺序：先改内存再持久化，最后触发副作用——
        副作用（如重挂热键、预载模型）读取的必须是新值。
        """
        logger.info("apply_config: %s = %r", key, value)
        self._config[key] = value

        if key == "hotkey":
            cfg.save(self._config)
            self._sync_hotkey()
        elif key == "model_variant":
            cfg.save(self._config)
            transcriber.set_variant(value)
        elif key == "input_device_name":
            cfg.save(self._config)
            self._recorder.set_device_by_name(str(value))
        elif key == "hotkey_mode":
            cfg.save(self._config)
            self._sync_hotkey()
        elif key == "palette_hotkey":
            cfg.save(self._config)
            self._sync_hotkey()
        elif key == "map_hotkey":
            cfg.save(self._config)
            self._sync_hotkey()
        elif key == "map_mode":
            # 无注册期副作用：map_runner.run 每次调用时直读。
            cfg.save(self._config)
        elif key == "map_cache_max_bytes":
            # 同上。改小后下一次 Map 会顺手 prune。
            cfg.save(self._config)
        elif key == "map_quality":
            # 无注册期副作用：map_runner.run 每次调用时直读。
            cfg.save(self._config)
        elif key == "mode":
            cfg.save(self._config)
            threading.Thread(
                target=self._preload_model,
                args=(
                    str(value),
                    float(self._config.get("model_idle_unload_min", 30) or 0),
                ),
                daemon=True,
            ).start()
        elif key == "language":
            cfg.save(self._config)
        elif key == "ui_language":
            cfg.save(self._config)
            self._refresh_ui()  # 菜单文案即时切换
        elif key == "model_idle_unload_min":
            cfg.save(self._config)
            # 立即按新值重排闲置卸载定时器，而非等下次转写
            transcriber.apply_idle_unload(float(value or 0))
        else:
            # output_mode / history_limit / auto_stop_silence_s /
            # max_record_s / model_idle_unload_min 等在各自消费点直读配置
            cfg.save(self._config)

    def suspend_global_hotkeys(self):
        """快捷键捕获期间挂起全局监听，避免组合键误触发录音。"""
        self._hotkeys_suspended = True
        if self._hotkey_listener:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None

    def resume_global_hotkeys(self):
        self._hotkeys_suspended = False
        self._hotkey_resume_timer = threading.Timer(0.2, self._sync_hotkey)
        self._hotkey_resume_timer.daemon = True
        self._hotkey_resume_timer.start()

    def open_settings(self):
        from . import settings_window

        settings_window.show_settings(self)

    def open_templates(self):
        """打开模板编辑窗口。

        模板必须看全文（骨架 + 插值位跨多行），塞进输入面板太小，
        所以用独立窗口——这点与片段不同，片段短，在面板里改就够。
        """
        try:
            from . import templates_window

            if self._templates_panel is None:
                self._templates_panel = templates_window.show_templates(self)
            else:
                self._templates_panel.show()
        except Exception:
            logger.exception("templates: open failed")

    def open_snippets(self):
        # 片段就在当前这张输入面板里改，不再另开窗口。
        try:
            if self._palette is None:
                from . import palette

                self._palette = palette.Palette.alloc().initWithApp_(self)
            if self._palette is None:
                return
            self._palette.begin_snippet_edit()
            self._slip_open = bool(self._palette.is_open())
        except Exception:
            logger.exception("palette: snippet edit failed")

    def _tr(self, key: str) -> str:
        # 界面显示语言（ui_language）与识别语言（language）相互独立
        lang = self._config.get("ui_language", "zh-CN")
        return UI_STRINGS.get(lang, UI_STRINGS["zh-CN"]).get(key, key)

    # ── hotkey（Quartz CGEventTap 常驻实例，配置变化原地更新）──────

    def _sync_hotkey(self):
        """确保常驻 tap 与当前配置一致；绝不销毁重建端口。

        背景：每次改设置都重建 event tap，系统会逐渐拒绝
        CGEventTapCreate（Mach 端口耗尽/TCC 复查），快捷键随之永久失效。
        """
        hotkey_str = str(self._config.get("hotkey", ""))
        logger.info("hotkey: syncing %s (mode=%s)",
                    hotkey_str, self._config.get("hotkey_mode", "toggle"))

        def on_press():
            mode = self._config.get("hotkey_mode", "toggle")
            self._queue.put(("ptt_down" if mode == "ptt" else "toggle", None))

        def on_release():
            # 生产端即按模式分流；消费端另有门禁兜底
            if self._config.get("hotkey_mode") == "ptt":
                self._queue.put(("ptt_up", None))

        try:
            if self._hotkey_listener is None:
                tap = hotkeys.HotkeyTap(
                    hotkey_str, on_press, on_release, self._on_palette_hotkey,
                    self._on_map_hotkey,
                )
                self._bind_palette(tap)
                self._bind_map(tap)
                if not tap.start():
                    logger.error(
                        "hotkey: failed to register (accessibility?) — "
                        "系统设置→隐私与安全性→辅助功能 需勾选本应用"
                    )
                    self._schedule_hotkey_retry()  # 授权后自动自愈，无需重启
                    return
                self._hotkey_listener = tap
                logger.info("hotkey: ready (%s)", hotkey_str)
            else:
                self._hotkey_listener.update_hotkey(hotkey_str)
                self._bind_palette(self._hotkey_listener)
                self._bind_map(self._hotkey_listener)
                logger.info("hotkey: updated (%s)", hotkey_str)
        except ValueError:
            logger.exception("hotkey: invalid config, falling back to default")
            self._config["hotkey"] = cfg.DEFAULTS["hotkey"]
            self._sync_hotkey()

    def _on_palette_hotkey(self):
        # 面板要在主线程动，但不该等 0.1s 的轮询：直接投主线程队列。
        if not _call_after(self._toggle_palette):
            self._queue.put(("palette_toggle", None))

    def _on_map_hotkey(self):
        if not _call_after(self._run_map):
            self._queue.put(("map_capture", None))

    def _bind_map(self, tap):
        raw = str(self._config.get("map_hotkey") or "")
        try:
            tap.update_map(raw)
            logger.info("map hotkey: %s", raw)
            return
        except ValueError:
            logger.warning("map hotkey rejected: %s", raw)
        fallback = str(cfg.DEFAULTS["map_hotkey"])
        if fallback != raw:
            self._config["map_hotkey"] = fallback
            try:
                cfg.save(self._config)
            except Exception:
                logger.exception("map hotkey: save failed")
            try:
                tap.update_map(fallback)
                logger.info("map hotkey: %s", fallback)
                return
            except ValueError:
                logger.warning("map hotkey default rejected")
        tap.clear_map()

    _pins: list = []

    def _run_map(self):
        """人按键：框选 → 落盘 → 贴图。

        人的路径与 AI 不同：**先框选**，只截我圈的那块；截完直接贴到屏幕上
        （Snipaste 的 F3 心智），不读文字。
        """
        from .map import selection

        # 面板开着时先藏起来：框选要看到真实屏幕，而不是自己的输入框。
        # 注意用 hide_for_capture 而不是 close——close 会把焦点还给别的应用，
        # 框选完就没处可放了。
        if self._palette is not None and self._palette.is_open():
            self._palette.hide_for_capture()

        def on_selected(rect):
            # 无论截成没截成，面板都要回来。
            if self._palette is not None:
                self._palette.restore_after_capture()
            if rect is None:
                logger.info("map: 框选取消")
                return
            self._capture_rect(rect)

        try:
            self._selection = selection.SelectionOverlay(on_done=on_selected)
            self._selection.begin()
        except Exception:
            logger.exception("map: 框选层打不开")
            notify(self._tr("notify_title"), "Map 框选失败", "")

    def _capture_rect(self, rect):
        """框选完成后的实际抓取。"""
        try:
            outcome = map_runner.run(
                self_pid=os.getpid(),
                invoked_by="human",
                configured_mode=str(self._config.get("map_mode") or "human"),
                cache_max_bytes=int(self._config.get("map_cache_max_bytes") or 0)
                or 209715200,
                rect=rect,
                quality=str(self._config.get("map_quality") or "screen"),
            )
        except Exception:
            logger.exception("map: run failed")
            notify(self._tr("notify_title"), "Map 出错了", "")
            return
        logger.info("map: %s", outcome.status_line())

        if outcome.ok and outcome.shot_path:
            # 两种去处，取决于面板开没开：
            # - 面板开着 → 图进输入框，和文字一起管理、一起粘贴（富文本用途）
            # - 面板关着 → 贴到屏幕上并自动复制（Snipaste 用途）
            if self._palette is not None and self._palette.is_open():
                self._send_shot_to_palette(outcome.shot_path)
            else:
                self._pin_shot(outcome.shot_path, rect)
        notify(self._tr("notify_title"), outcome.status_line(), "")

    def _send_shot_to_palette(self, path):
        """把截图放进聚合 input 的输入框。失败时退化成复制到剪贴板。"""
        try:
            from .map import pin

            with open(path, "rb") as f:
                data = f.read()
            if self._palette is not None and self._palette._insert_image(data):
                logger.info("map: 截图已放入输入面板")
            else:
                pin.copy_png_to_clipboard(data)
                logger.info("map: 面板插入失败，已复制到剪贴板")
        except Exception:
            logger.exception("map: 送图到面板失败")

    def _pin_shot(self, path, rect=None):
        """把一张截图钉到屏幕上，并复制到剪贴板。

        `rect` 是框选的屏幕矩形（左上原点）。给了它，贴图就**停在原来的位置**
        而不是跑到鼠标旁边——这是「截的那块就该在原来那块」的直觉。
        """
        try:
            from .map import pin

            with open(path, "rb") as f:
                data = f.read()
            pinned = pin.PinnedImage(data, rect=rect)
            if pinned.show():
                self._pins.append(pinned)
                self._pins = [p for p in self._pins if not p.closed]
                # 自动复制：截完立刻能粘
                if pin.copy_png_to_clipboard(data):
                    logger.info("map: 已复制到剪贴板")
        except Exception:
            logger.exception("map: 贴图失败")

    def _bind_palette(self, tap):
        raw = str(self._config.get("palette_hotkey") or "")
        try:
            tap.update_palette(raw)
            logger.info("palette hotkey: %s", raw)
            return
        except ValueError:
            logger.warning("palette hotkey rejected: %s", raw)
        fallback = str(cfg.DEFAULTS["palette_hotkey"])
        if fallback != raw:
            self._config["palette_hotkey"] = fallback
            try:
                cfg.save(self._config)
            except Exception:
                logger.exception("palette hotkey: save failed")
            try:
                tap.update_palette(fallback)
                logger.info("palette hotkey: %s", fallback)
                return
            except ValueError:
                logger.warning("palette hotkey default rejected")
        tap.clear_palette()

    def _schedule_hotkey_retry(self):
        """辅助功能授权通常晚于首次启动完成：周期性重试注册直至成功。

        失败路径仅一次 CGEventTapCreate 调用，开销可忽略；
        捕获挂起期间不重试，避免与捕获 tap 抢事件。
        """
        if self._hotkeys_suspended or self._hotkey_retry_timer is not None:
            return
        t = threading.Timer(8.0, self._retry_hotkey_wakeup)
        t.daemon = True
        t.start()
        self._hotkey_retry_timer = t

    def _retry_hotkey_wakeup(self):
        self._hotkey_retry_timer = None
        if self._hotkey_listener is None and not self._hotkeys_suspended:
            self._sync_hotkey()

    # ── 主按钮三态（开始 / 停止 / 取消转写）────────────────────────

    def _refresh_toggle_title(self):
        if self._recorder.recording:
            self._toggle_item.title = self._tr("stop")
        elif self._transcribing:
            self._toggle_item.title = self._tr("transcribing_cancel")
        else:
            self._toggle_item.title = self._tr("start")

    def _request_transcribe_cancel(self):
        if self._transcribing and self._cancel_event:
            logger.info("cancel: transcription requested")
            self._cancel_event.set()

    def _check_permissions_async(self):
        """启动后延迟检测权限状态，缺失时经队列提醒一次。"""

        def worker():
            problem = None
            try:
                if not ins.accessibility_trusted(prompt=False):
                    problem = "perm_missing_ax"
                elif _mic_permission() == "denied":
                    problem = "perm_missing_mic"
            except Exception:
                logger.debug("perm: check failed", exc_info=True)
            if problem:
                self._queue.put(("notify_perm", problem))

        threading.Timer(4.0, worker).start()
        # 关键：以系统弹窗方式正式请求一次辅助功能权限——
        # 只有请求过的应用才会被注册进「辅助功能」列表，
        # 否则用户在系统设置里根本找不到本应用
        threading.Timer(
            3.0, lambda: self._queue.put(("ax_prompt", None))
        ).start()

    # ── 自定义词典 ──────────────────────────────────────────────────

    def _build_prompt(self) -> str | None:
        parts: list[str] = []
        terms = vocab.load_dictionary_terms()
        if terms:
            parts.append(terms)
        # 短刺是确认过的重复句，当作名词偏好；长提示词不进，免得挤掉上一段上下文。
        thorns = " ".join(pipe.bias_terms())
        if thorns:
            parts.append(thorns)
        if self._config.get("context_prompt", True) and self._last_text:
            parts.append(self._last_text[-80:])
        prompt = " ".join(parts).strip()
        return prompt[:220] or None

    # ── queue poll (main thread) ────────────────────────────────────

    def _poll_queue(self, _):
        # 一次 tick 把积压的事件全部消化。只取一个会让连按的热键排队，
        # 100ms 后那个「上一次的按下」把刚开的面板又关掉。
        for _ in range(64):
            try:
                action, data = self._queue.get_nowait()
            except queue.Empty:
                return
            self._handle_event(action, data)

    def _handle_event(self, action, data):
        if action == "toggle":
            self._toggle()

        elif action == "palette_toggle":
            self._toggle_palette()

        elif action == "map_capture":
            self._run_map()

        elif action == "palette_text":
            if data and self._slip_open and self._palette is not None:
                _play_sound("stop")
                self._palette._insert_text(data)
            elif data:
                self._output_text(data, "voice")

        elif action == "ptt_down":
            # 模式门禁：非 ptt 配置下一律忽略，杜绝残留事件污染 toggle 行为
            if self._config.get("hotkey_mode") != "ptt":
                return
            if self._transcribing:
                notify(self._tr("notify_title"), self._tr("notify_busy"), "")
            elif not self._recorder.recording:
                self._start()

        elif action == "ptt_up":
            if self._config.get("hotkey_mode") != "ptt":
                return
            if self._recorder.recording:
                self._stop()

        elif action == "auto_stop":
            if self._recorder.recording:
                logger.info("recording: auto stop (%s)", data)
                self._stop()

        elif action == "dialog_result":
            payload = data or {}
            value = payload.get("value")
            kind = payload.get("kind")
            self._dialog_pending = False
            if kind == "snippet_save":
                if self._palette is not None:
                    self._palette.snippet_saved(value, payload.get("text"))
                return
            if value is None:
                return  # 用户取消
            if kind == "history_search":
                self._history_query = value.strip() or None
                self._rebuild_history()
            elif kind == "history_pin":
                try:
                    idx = int(value.strip().lstrip("#"))
                except ValueError:
                    idx = 0
                # 使用开框时的列表快照，避免等待输入期间列表刷新导致序号错位
                self._apply_pin_index(idx, payload.get("rows") or [])

        elif action == "notify_ok":
            _play_sound("stop")
            preview = (data[:60] + "…") if data and len(data) > 60 else (data or "")
            notify(self._tr("notify_title"), self._tr("notify_copied"), preview)
            if self._history_query:
                self._history_query = None  # 新记录可能不在过滤结果内，避免"消失"
            self._rebuild_history()

        elif action == "notify_pasted":
            _play_sound("stop")
            preview = (data[:60] + "…") if data and len(data) > 60 else (data or "")
            notify(self._tr("notify_title"), self._tr("notify_pasted"), preview)
            if self._history_query:
                self._history_query = None
            self._rebuild_history()

        elif action == "notify_perm":
            notify(
                self._tr("perm_check_title"),
                self._tr(data),
                "",
            )

        elif action == "ax_prompt":
            # 主线程触发系统授权弹窗；已授权时该调用静默无副作用
            try:
                if not ins.accessibility_trusted(prompt=True):
                    logger.warning(
                        "perm: accessibility still untrusted — "
                        "系统设置→隐私与安全性→辅助功能 勾选 Thistelles"
                    )
            except Exception:
                logger.warning("perm: ax prompt failed", exc_info=True)

        elif action == "notify_insert_failed":
            _play_sound("stop")
            notify(
                self._tr("notify_title"),
                self._tr("notify_insert_failed"),
                self._tr("notify_retry"),
            )
            # 文字已经记下了：让「再次插入」随 _last_text 变得可点。
            self._rebuild_history()

        elif action == "notify_fail":
            _play_sound("stop")
            notify(self._tr("notify_title"), self._tr("notify_fail"), self._tr("notify_retry"))

        elif action == "notify_model_error":
            _play_sound("stop")
            notify(self._tr("notify_title"), self._tr("notify_model_error"), "")

        elif action == "notify_inference_error":
            _play_sound("stop")
            notify(self._tr("notify_title"), self._tr("notify_inference_error"), "")

        elif action == "transcribe_done":
            self._transcribing = False
            self._cancel_event = None
            self._refresh_toggle_title()

        elif action == "notify_cancelled":
            _play_sound("stop")
            notify(self._tr("notify_title"), self._tr("notify_cancelled"), "")

    # ── waveform ───────────────────────────────────────────────────

    _AUTO_STOP_SILENCE_RMS = 0.02  # recorder 的 RMS 已归一化放大，0.02 ≈ 安静环境底噪

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        s = int(seconds)
        return f"{s // 60}:{s % 60:02d}"

    def _poll_amplitude(self, _):
        if not self._recorder.recording:
            return
        amp = self._recorder.latest_amplitude
        elapsed = self._recorder.elapsed_seconds
        label = self._format_elapsed(elapsed)
        if self._slip_open and self._palette is not None:
            self._palette._pulse_amp(amp, label)
        else:
            self._waveform.update(amp, label)

        max_s = int(self._config.get("max_record_s", 600) or 0)
        if max_s > 0 and elapsed >= max_s:
            logger.info("recording: max duration reached (%ds), stopping", max_s)
            self._queue.put(("auto_stop", "max_duration"))
            return

        silence_limit = float(self._config.get("auto_stop_silence_s", 0) or 0)
        if silence_limit > 0:
            now = time.monotonic()
            if amp < self._AUTO_STOP_SILENCE_RMS:
                if self._silence_since is None:
                    self._silence_since = now
                elif now - self._silence_since >= silence_limit:
                    self._silence_since = None
                    logger.info(
                        "recording: silence auto-stop after %.1fs", silence_limit
                    )
                    self._queue.put(("auto_stop", "silence"))
            else:
                self._silence_since = None

    # ── recording toggle ────────────────────────────────────────────

    def _on_toggle_clicked(self, _):
        """主按钮三态：录音中=停止转写；转写中=取消；空闲=开始录音。"""
        if self._toggling:
            return
        if self._recorder.recording:
            self._stop()
        elif self._transcribing:
            self._request_transcribe_cancel()
        else:
            self._toggle()

    def _toggle(self):
        if self._toggling:
            return
        if not self._recorder.recording and self._transcribing:
            notify(self._tr("notify_title"), self._tr("notify_busy"), "")
            return
        self._toggling = True
        try:
            if self._recorder.recording:
                self._stop()
            else:
                self._start()
        finally:
            self._toggling = False

    def _begin_sleep_assertion(self):
        # 录音期间阻止系统空闲休眠（显示器仍可关闭）
        if self._sleep_assertion is not None:
            return
        try:
            from AppKit import NSProcessInfo

            NSIdleSystemSleepDisabled = 1 << 20
            self._sleep_assertion = (
                NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
                    NSIdleSystemSleepDisabled, "Thistelles recording"
                )
            )
        except Exception:
            self._sleep_assertion = None
            logger.debug("sleep assertion: begin failed", exc_info=True)

    def _end_sleep_assertion(self):
        if self._sleep_assertion is None:
            return
        try:
            from AppKit import NSProcessInfo

            NSProcessInfo.processInfo().endActivity_(self._sleep_assertion)
        except Exception:
            logger.debug("sleep assertion: end failed", exc_info=True)
        self._sleep_assertion = None

    def _start(self):
        logger.info("recording: start")
        self._silence_since = None
        self._begin_sleep_assertion()
        if self._slip_open and self._palette is not None:
            self._waveform.dismiss()
        else:
            self._waveform.show()
        self._recorder.start()
        self._timer_amp = rumps.Timer(self._poll_amplitude, 0.03)
        self._timer_amp.start()
        self.icon = self._icon_rec
        self._refresh_toggle_title()
        _play_sound("start")

    def _stop(self):
        logger.info("recording: stop")
        self._end_sleep_assertion()
        if self._timer_amp:
            self._timer_amp.stop()
            self._timer_amp = None
        self._waveform.hide()
        if self._palette is not None:
            self._palette.rest()
        self.icon = self._icon_idle

        wav_path = self._recorder.stop()
        if not wav_path:
            notify(self._tr("notify_title"), self._tr("notify_fail"), self._tr("notify_retry"))
            return

        self._transcribing = True
        self._cancel_event = threading.Event()
        self._refresh_toggle_title()
        threading.Thread(
            target=self._transcribe_async, args=(wav_path,), daemon=True
        ).start()

    def _transcribe_async(self, wav_path: str):
        lang = self._config["language"]
        mode = self._config.get("mode", "base")
        logger.info("transcribe: starting mode=%s lang=%s", mode, lang)
        try:
            text, err = transcriber.transcribe(
                wav_path,
                lang,
                mode,
                initial_prompt=self._build_prompt(),
                cancel_event=self._cancel_event,
                idle_unload_min=float(
                    self._config.get("model_idle_unload_min", 30) or 0
                ),
            )
            try:
                os.unlink(wav_path)
            except Exception:
                pass
            if err == "cancelled":
                logger.info("transcribe: cancelled")
                self._queue.put(("notify_cancelled", None))
                return
            if err == "model_error":
                logger.error("transcribe: model error")
                self._queue.put(("notify_model_error", None))
                return
            if err == "inference_error":
                logger.error("transcribe: inference error")
                self._queue.put(("notify_inference_error", None))
                return
            if not text:
                logger.warning("transcribe: no speech detected")
                self._queue.put(("notify_fail", None))
                return
            # 确定性纠正层：按 corrections.md 的「错误 → 正确」逐条替换
            text = vocab.apply_corrections(text, vocab.load_correction_pairs())
            self._last_text = text
            logger.info("transcribe: done (%d chars) %s", len(text), text[:60])
            # 面板开着时这句话还在编辑，先不投递。
            if self._slip_open:
                self._queue.put(("palette_text", text))
                return
            self._output_text(text, "voice")
        except Exception:
            logger.exception("transcribe: unexpected error")
            self._queue.put(("notify_inference_error", None))
        finally:
            self._queue.put(("transcribe_done", None))

    def _toggle_palette(self):
        try:
            if self._palette is None:
                from . import palette

                self._palette = palette.Palette.alloc().initWithApp_(self)
            if self._palette is None:
                return
            self._palette.toggle()
            self._slip_open = bool(self._palette.is_open())
            if self._recorder.recording:
                if self._slip_open:
                    self._waveform.dismiss()
                else:
                    self._waveform.show()
        except Exception:
            logger.exception("palette: toggle failed")

    def _front_app(self):
        try:
            from . import palette

            return palette.front_app()
        except Exception:
            logger.debug("front app unavailable", exc_info=True)
            return "", ""

    def _front_app_pid(self) -> int:
        try:
            from . import palette

            return int(palette.front_app_pid())
        except Exception:
            logger.debug("front app pid unavailable", exc_info=True)
            return 0

    # ── 表单 ─────────────────────────────────────────────────────────

    def prepare_form(self, fields) -> bool:
        """进入投递前确认每个密码都在钥匙串里；缺的当场问一次。"""
        from . import keychain

        for field in fields or []:
            if field.get("type", field.get("kind")) != "secret":
                continue
            ref = str(field.get("ref") or "login")
            if keychain.get(ref) is not None:
                continue
            if not self._ask_secret(str(field.get("label") or "密码"), ref):
                return False
        return True

    def reset_form_secret(self, fields) -> bool:
        """⌥↩：重新问一次密码并覆盖 Keychain。"""
        for field in fields or []:
            if field.get("type", field.get("kind")) != "secret":
                continue
            ref = str(field.get("ref") or "login")
            return self._ask_secret(str(field.get("label") or "密码"), ref)
        return False

    def _ask_secret(self, label: str, ref: str) -> bool:
        from AppKit import NSAlert, NSMakeRect, NSSecureTextField

        from . import keychain

        alert = NSAlert.alloc().init()
        alert.setMessageText_("表单密码")
        alert.setInformativeText_(
            f"输入「{label}」的密码。只存入系统钥匙串，不写 SQLite、不写日志。"
        )
        alert.addButtonWithTitle_("保存")
        alert.addButtonWithTitle_("取消")
        field = NSSecureTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 280, 24))
        alert.setAccessoryView_(field)
        if int(alert.runModal()) != 1000:  # NSAlertFirstButtonReturn
            return False
        value = str(field.stringValue() or "")
        if not value:
            return False
        return keychain.set(ref, value)

    def commit_form(self, fields, values, secret, target, pid=0) -> None:
        """按字段顺序投递。文本走剪贴板，密码走合成键入。"""
        from . import keychain

        final: list[str] = []
        for field, value, is_secret in zip(fields or [], values or [], secret or []):
            if is_secret:
                ref = str(field.get("ref") or "login")
                stored = keychain.get(ref)
                if stored is None:
                    notify(self._tr("notify_title"), "表单密码未设置", "")
                    return
                final.append(stored)
            else:
                final.append(str(value or ""))
        if not final:
            return

        target_pid = int(pid or self._front_app_pid() or 0)
        delay = max(int(self._config.get("paste_delay_ms", 120) or 0), 80)

        def still_there() -> bool:
            # 用户切走了就停，别把后面的值打进别的窗口。
            return target_pid <= 0 or self._front_app_pid() == target_pid

        flags = list(secret or [])
        flags += [False] * (len(final) - len(flags))
        ok, why = ins.fill_fields(
            final,
            secret=flags,
            pid=target_pid,
            delay_ms=delay,
            should_continue=still_there,
        )
        if ok:
            return
        if why == "stopped":
            notify(self._tr("notify_title"), "表单已停止：前台应用变了", "")
        else:
            self._queue.put(("notify_insert_failed", None))

    def _note_history(self, text):
        """把一次送出记进历史。空文本不记——带图的送出常常没有文字。"""
        if not text:
            return
        hist.add(text, self._config["history_limit"])
        self._last_text = text

    def _output_text(self, text, origin, target=None, min_delay=0):
        """写入历史，再按现有输出方式投递。投递放到后台，避免卡住菜单。"""
        if target:
            app_id, app_name = target
        else:
            app_id, app_name = self._front_app()
        hist.add(text, self._config["history_limit"])
        self._last_text = text
        # 目标 pid 必须在线程起来前记下：线程里再取的是「那时」的前台，
        # 而用户可能已经切走了，按键会跟着新前台进别的应用。
        # 面板送出时用它打开面板时捕获的 pid；其余场景用此刻的前台。
        palette = getattr(self, "_palette", None)
        if target and palette is not None:
            target_pid = int(getattr(palette, "_target_pid", 0) or 0)
        else:
            target_pid = self._front_app_pid()
        # 按前台应用覆盖投递方式（ADR 020）。查不到就退回全局 output_mode，
        # bundle id 精确匹配——猜错会把话粘进密码框。
        # 与面板标题共用 route_for：标题说「仅复制」，这里就只复制。
        mode = cfg.route_for(self._config, app_id)
        if mode != self._config.get("output_mode"):
            logger.info("deliver: route override %s -> %s", app_id, mode)
        # 面板送出前刚把焦点还给目标应用，比同窗粘贴多等一会儿。
        delay = max(int(self._config.get("paste_delay_ms", 120) or 0), min_delay)

        def worker():
            try:
                pasted, eff = ins.deliver(text, mode, delay, target_pid)
            except Exception:
                logger.exception("deliver failed")
                # 投递炸了不等于没听清：文案必须说「没插进去」，别让人以为要重说。
                # 话没送到，账本也不该记——否则短语 uses 会被没发生的事推着涨。
                self._queue.put(("notify_insert_failed", None))
                return
            # 历史在线程前就写好了（「再次插入」要用），账本必须等投递结果：
            # 只有真送到了（reverted 之外）才记一笔，重投也不会重复记。
            if ins.landed(eff):
                pipe.record(text, origin, app_id, app_name)
            if eff in ("reverted", "superseded"):
                # reverted：粘贴没发出去、剪贴板也写回了。
                # superseded：等待期间剪贴板被换掉，我们收手没粘。
                # 两种都是这句话没到光标处，通知与账本一律按没插上说。
                self._queue.put(("notify_insert_failed", None))
            elif eff == "paste" and pasted:
                self._queue.put(("notify_pasted", text))
            else:
                # clipboard、无辅助功能降级、both 粘贴失败但文字仍在剪贴板：
                # 文字都还拿得到，就说实话「已复制到剪贴板」。
                self._queue.put(("notify_ok", text))

        threading.Thread(target=worker, daemon=True).start()

    def commit_palette(self, text, target):
        text = (text or "").strip()
        if not text:
            return
        where = target[1] if target else ""
        logger.info("palette: send %d chars -> %s", len(text), where or "?")
        self._output_text(text, "slip", target=target, min_delay=200)

    def commit_palette_rich(self, text, rtfd, target, pngs=None, pid=0):
        """送出带图的富文本。

        与 commit_palette 的区别只在投递方式：不能走 `_output_text`（它基于
        纯文本 + pbcopy）。剪贴板与粘贴都在 `inserter.deliver_rich` 里。

        `pid` 由面板传进来：`target` 是 (bundle id, 应用名)，不是 pid。
        早先这里写 `int(target[0])`，bundle id 转整数直接抛 ValueError，
        粘贴那一步被 except 吞掉——这就是「图片送不出去」的根因。
        """
        target = target or ("", "")
        where = target[1] if target else ""
        pngs = [p for p in (pngs or []) if p]
        logger.info(
            "palette: send rich (%d chars, rtfd %s, %d png) -> %s (pid=%s)",
            len(text or ""),
            f"{len(rtfd)}B" if rtfd else "none",
            len(pngs),
            where or "?",
            pid,
        )
        # 带图的送出原来不进历史：`commit_palette_rich` 绕过了 `_output_text`，
        # 于是「有图片的时候 history 像失效了」——文字部分也跟着丢。
        # 空文本不记，但图文一起送时必须留一条。
        self._note_history(text)
        delay = max(int(self._config.get("paste_delay_ms", 120) or 0), 200)

        def worker():
            try:
                pasted = ins.deliver_rich(text, rtfd, pngs, delay, pid)
                logger.info("rich: paste -> %s", pasted)
                if not pasted:
                    self._queue.put(("notify_insert_failed", None))
            except Exception:
                logger.exception("rich: 投递失败")
                self._queue.put(("notify_insert_failed", None))

        threading.Thread(target=worker, daemon=True).start()

    def note_ripened(self, text):
        preview = (text[:60] + "…") if text and len(text) > 60 else (text or "")
        notify(self._tr("notify_title"), self._tr("notify_ripened"), preview)

    # ── history ─────────────────────────────────────────────────────

    def _rebuild_history(self):
        if self._history_menu._menu:
            self._history_menu.clear()

        self._history_menu.add(self._history_search_item)
        self._history_pin_item.title = self._tr("history_pin")
        self._history_menu.add(self._history_pin_item)
        self._history_export_item.title = self._tr("history_export")
        self._history_menu.add(self._history_export_item)
        # 没有上一段文字时置灰（set_callback(None) 会让菜单项不可点）。
        self._history_reinsert_item.title = self._tr("history_reinsert")
        self._history_reinsert_item.set_callback(
            self._on_history_reinsert if self._last_text else None
        )
        self._history_menu.add(self._history_reinsert_item)

        query = (self._history_query or "").strip().lower()
        rows = hist.ordered()
        if query:
            q_item = rumps.MenuItem(
                self._tr("dlg_search_prompt") + " " + self._history_query
            )
            self._history_menu.add(q_item)
            clear_item = rumps.MenuItem(self._tr("history_clear_search"))
            clear_item.set_callback(lambda _: self._clear_history_search())
            self._history_menu.add(clear_item)
            rows = [e for e in rows if query in e.get("text", "").lower()]
        self._history_rows = rows

        if not rows:
            empty = rumps.MenuItem(
                self._tr("history_no_match") if query else self._tr("no_history")
            )
            self._history_menu.add(empty)
        for i, e in enumerate(rows, 1):
            mark = "📌 " if e.get("pinned") else ""
            label = f"{mark}{i}. {e['time']}  {e['text'][:28]}"
            t = e["text"]
            item = rumps.MenuItem(label)
            item.set_callback(lambda _, text=t: pyperclip.copy(text))
            mi = getattr(item, "_menuitem", None)
            if mi is not None:
                try:
                    mi.setToolTip_(t)  # 悬浮查看完整文本
                except Exception:
                    pass
            self._history_menu.add(item)

        self._history_menu.add(None)
        clear_item = rumps.MenuItem(self._tr("clear_history"))
        clear_item.set_callback(self._on_clear_history)
        self._history_menu.add(clear_item)

    def _clear_history_search(self, _):
        self._history_query = None
        self._rebuild_history()

    def _on_history_reinsert(self, _):
        """把上一句再投一次。只投递——历史与账本都不该因重投而多记一笔。"""
        text = self._last_text
        if not text:
            return
        app_id, app_name = self._front_app()
        # 点菜单的这一刻就记下 pid：线程里再取会跟着后来的前台跑。
        target_pid = self._front_app_pid()
        # 终端只复制：route_for 按 bundle id 精确匹配，Terminal 路由就是 clipboard。
        mode = cfg.route_for(self._config, app_id)
        logger.info(
            "history: reinsert %d chars -> %s (%s)", len(text), app_name or "?", mode
        )
        delay = int(self._config.get("paste_delay_ms", 120) or 0)

        def worker():
            try:
                pasted, eff = ins.deliver(text, mode, delay, target_pid)
            except Exception:
                logger.exception("reinsert failed")
                self._queue.put(("notify_insert_failed", None))
                return
            if eff in ("reverted", "superseded"):
                self._queue.put(("notify_insert_failed", None))
            elif eff == "paste" and pasted:
                self._queue.put(("notify_pasted", text))
            else:
                # 文字仍拿得到（仅复制 / 降级 / both 粘贴失败）：说「已复制」。
                self._queue.put(("notify_ok", text))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _osascript_escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    def _prompt_text(self, message: str) -> str | None:
        """模态输入框；返回输入文本，取消返回 None。"""
        import subprocess

        script = (
            'display dialog "{}" default answer "" '
            'buttons {{"{}", "{}"}} default button "{}" with title "Thistelles"'
        ).format(
            self._osascript_escape(message),
            self._tr("dlg_cancel"),
            self._tr("dlg_ok"),
            self._tr("dlg_ok"),
        )
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        if r.returncode != 0:
            return None
        for part in r.stdout.strip().split(","):
            part = part.strip()
            if part.startswith("text returned:"):
                return part[len("text returned:"):]
        return ""

    def _prompt_text_async(self, message: str, kind: str, payload: dict | None = None):
        """后台线程弹出输入框，结果经队列回主线程处理。

        osascript display dialog 会阻塞到用户响应；若在主线程同步等待，
        NSApplication 事件循环停摆导致菜单/快捷键全部假死。
        """
        if self._dialog_pending:
            return

        def worker():
            result = self._prompt_text(message)
            data = {"kind": kind, "value": result}
            if payload:
                data.update(payload)
            self._queue.put(("dialog_result", data))

        self._dialog_pending = True
        threading.Thread(target=worker, daemon=True).start()

    def _on_history_search(self, _):
        self._prompt_text_async(self._tr("dlg_search_prompt"), "history_search")

    def _on_history_pin_dialog(self, _):
        # 快照当前列表：等待输入期间列表可能因新录音刷新；
        # 序号校验在 dialog_result 回调里用快照执行
        snapshot = [dict(e) for e in self._history_rows]
        self._prompt_text_async(
            self._tr("dlg_pin_prompt"), "history_pin", {"rows": snapshot}
        )

    def _apply_pin_index(self, idx: int, rows: list[dict] | None = None):
        rows = self._history_rows if rows is None else rows
        if not 1 <= idx <= len(rows):
            notify(self._tr("notify_title"), self._tr("notify_invalid_index"), "")
            return
        text = rows[idx - 1]["text"]
        state = hist.toggle_pin(text)
        if state is None:
            notify(self._tr("notify_title"), self._tr("notify_invalid_index"), "")
            return
        key = "notify_pinned" if state else "notify_unpinned"
        preview = (text[:60] + "…") if len(text) > 60 else text
        notify(self._tr("notify_title"), self._tr(key), preview)
        self._rebuild_history()

    def _on_history_export(self, _):
        ts = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.expanduser(f"~/Downloads/thistelles-history-{ts}.txt")
        try:
            count = hist.export_to(path)
            extra = pipe.export_text(self._tr("palette_export"))
            if extra:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("\n" + extra)
        except Exception:
            logger.exception("history: export failed")
            notify(self._tr("notify_title"), self._tr("notify_fail"), "")
            return
        try:
            import subprocess

            subprocess.Popen(["open", "-R", path])
        except Exception:
            pass
        body = path.replace(os.path.expanduser("~"), "~")
        notify(
            self._tr("notify_title"),
            self._tr("notify_export_done").format(count),
            body,
        )

    def _on_clear_history(self, _):
        hist.clear()
        self._rebuild_history()

    # ── 用户资料包（配置与语料进出）─────────────────────────────────

    def _on_profile_export(self, _):
        ts = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.expanduser(f"~/Downloads/thistelles-backup-{ts}.zip")
        try:
            names = profile_pack.export_zip(path)
        except Exception:
            logger.exception("profile: export failed")
            notify(self._tr("notify_title"), self._tr("notify_profile_failed"), "")
            return
        try:
            import subprocess

            subprocess.Popen(["open", "-R", path])
        except Exception:
            logger.debug("profile: reveal failed", exc_info=True)
        body = path.replace(os.path.expanduser("~"), "~")
        notify(self._tr("notify_title"), self._tr("notify_profile_exported"), body)
        logger.info("profile: exported %s (%d files)", path, len(names))

    def _on_profile_import(self, _):
        from AppKit import NSOpenPanel

        panel = NSOpenPanel.openPanel()
        panel.setAllowsMultipleSelection_(False)
        panel.setCanChooseDirectories_(False)
        panel.setCanChooseFiles_(True)
        try:
            panel.setAllowedFileTypes_(["zip"])
        except Exception:
            logger.debug("profile: file type filter unavailable", exc_info=True)
        if int(panel.runModal()) != 1:  # NSModalResponseOK
            return
        url = panel.URL()
        path = str(url.path()) if url is not None else ""
        if not path:
            return
        try:
            names = profile_pack.import_zip(path)
        except Exception:
            logger.exception("profile: import failed")
            notify(self._tr("notify_title"), self._tr("notify_profile_failed"), "")
            return
        if not names:
            notify(
                self._tr("notify_title"), self._tr("notify_profile_empty"), ""
            )
            return
        # 配置已落盘：换掉内存里的配置，再走保存热键时那条重新绑定热键的路。
        self._config = cfg.load()
        self._sync_hotkey()
        self._rebuild_history()
        notify(
            self._tr("notify_title"),
            self._tr("notify_profile_imported"),
            self._tr("notify_profile_import_hint"),
        )
        logger.info("profile: imported %d files from %s", len(names), path)

    # ── permissions & links ────────────────────────────────────────

    def _refresh_ui(self):
        self._refresh_toggle_title()
        self._palette_item.title = self._tr("palette")
        self._settings_item.title = self._tr("settings_open")
        self._history_menu.title = self._tr("history")
        self._history_search_item.title = self._tr("history_search")
        self._history_export_item.title = self._tr("history_export")
        self._history_reinsert_item.title = self._tr("history_reinsert")
        self._quit_item.title = self._tr("quit")
        self._profile_export_item.title = self._tr("profile_export")
        self._profile_import_item.title = self._tr("profile_import")

    # ── cleanup ─────────────────────────────────────────────────────

    def _cleanup(self):
        if self._hotkey_listener:
            self._hotkey_listener.stop()
        self._waveform.hide()


def main():
    import importlib.metadata
    import sys
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-v"):
        try:
            print(f"thistelles {importlib.metadata.version('thistelles')}")
        except Exception:
            print("thistelles")
        return

    import fcntl
    paths.ensure()
    lock_fh = open(paths.lock_file(), "w")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.warning("app: another instance is already running, exiting")
        print("thistelles: another instance is already running", file=sys.stderr)
        return

    try:
        app = VoiceInputApp()
    except Exception:
        logger.exception("app: failed to initialize")
        sys.exit(1)
    try:
        app.run()
    except Exception:
        logger.exception("app: runtime error")
    finally:
        app._cleanup()


if __name__ == "__main__":
    main()
