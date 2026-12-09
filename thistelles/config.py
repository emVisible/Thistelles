import json
import os

from . import paths

# 投递路由（ADR 020）：按前台应用覆盖 output_mode。
# 只管「投到哪」，不管「认什么」——识别侧的应用上下文是另一件事。
# 键是 bundle id，值是 OUTPUT_MODES 之一。缺键 = 走全局 output_mode。
#
# 预置依据是「粘错了会出事」，不是「这样更酷」：
#   终端 —— 粘完通常想立刻执行，但自动回车有风险，故只复制不粘贴
#   密码 —— 辅助功能模拟的 Cmd+V 在安全输入框里会静默失效，还可能把明文留在剪贴板
DEFAULTS = {
    "hotkey": "cmd+shift+'",
    "palette_hotkey": "cmd+shift+;",
    # Map：截图 + 状态行。与听写、面板三键相邻，形成一组肌肉记忆。
    "map_hotkey": "cmd+shift+.",
    # Map 的两种用法：human = 框选截图（人用）；ai = 整窗理解（给 AI）。
    # 不是速度档——产物本身就不同。
    "map_mode": "human",
    # 截图缓存上限（字节，200 MB）。按总大小封顶不按条数：
    # 截图体积差异太大，按条数会让上限不可预测。
    "map_cache_max_bytes": 209715200,
    # 截图清晰度。默认 screen：Retina 屏上取原生 2 倍像素，贴出来不发虚。
    "map_quality": "screen",
    "language": "zh-CN",
    "ui_language": "zh-CN",
    # 0 = 不限制。默认不裁：历史被静默丢掉比文件变大糟糕得多。
    "history_limit": 0,
    "waveform_width": 280,
    "waveform_height": 36,
    "waveform_y": "bottom",
    "mode": "base",
    "output_mode": "paste",
    "paste_delay_ms": 120,
    # 输入框里图片的存活秒数；0 = 不自动消失。
    # 截图常是「临时看一眼」，放久了容易和后面的内容一起被误送出。
    "palette_image_ttl_s": 60,
    # 聚合 input 的排版主题覆盖。空对象 = 用 thistelles 默认风格；
    # 可覆盖的键与默认值见 thistelles/style.py 的 DEFAULT_THEME。
    "palette_style": {},
    "hotkey_mode": "toggle",
    "auto_stop_silence_s": 0,
    "max_record_s": 600,
    "model_idle_unload_min": 30,
    "input_device_name": "",
    "model_variant": "fp16",
    # 数据目录。空字符串 = 用默认 ~/.voice-input。
    # config.json 本身永远在默认目录（它是发现配置的锚点，不能跟着配置走），
    # 其余数据（历史、账本、截图缓存）跟随这一项。见 thistelles/paths.py。
    "data_dir": "",
    # 必须是字面量：tests/test_wiring.py 用 ast.literal_eval 解析 DEFAULTS，
    # 换成 dict(DEFAULT_APP_ROUTES) 会让那个守卫直接 KeyError。
    "app_routes": {
        "com.apple.Terminal": "clipboard",
        "com.googlecode.iterm2": "clipboard",
        "com.microsoft.VSCode": "paste",
    },
}

OUTPUT_MODES = ["paste", "both", "clipboard"]
# Map 的两种用法。注意：不是速度档，是人要图 / AI 要结构这两种不同产物。
MAP_MODES = ["human", "ai"]
# 截图清晰度：screen = 屏幕物理像素（Retina 2x，最大最清晰）
#                point  = 屏幕点（1x，文件小一半以上）
#                half   = 点的一半（快速预览用）
MAP_QUALITY = ["screen", "point", "half"]
HOTKEY_MODES = ["toggle", "ptt"]
MODEL_VARIANTS = ["fp16", "q4"]
UI_LANGUAGES = ["zh-CN", "en-US"]


def _sanitize_number(cfg: dict, key: str, default, minimum: float = 0.0):
    # 负值视为无效输入回退默认（钳到 0 可能意外开启"无限制"语义），而非静默钳位。
    try:
        v = float(cfg.get(key, default))
        if v < 0:
            v = float(default)
    except (TypeError, ValueError):
        v = float(default)
    cfg[key] = max(minimum, v)


def _ensure_dir():
    paths.ensure()


def load():
    _ensure_dir()
    if not os.path.exists(paths.config_path()):
        return dict(DEFAULTS)
    try:
        with open(paths.config_path(), encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return dict(DEFAULTS)
        cfg = {**DEFAULTS, **data}
        if cfg.get("mode") not in ("base", "max"):
            cfg["mode"] = DEFAULTS["mode"]
        if cfg.get("output_mode") not in OUTPUT_MODES:
            cfg["output_mode"] = DEFAULTS["output_mode"]
        if cfg.get("hotkey_mode") not in HOTKEY_MODES:
            cfg["hotkey_mode"] = DEFAULTS["hotkey_mode"]
        # 旧版本存过 "fast" / "full" 这类档位名。它们是同一功能的两个速度，
        # 不是 human / ai 这两种不同用法。见到就归位，否则配置会一直把
        # 新模式判成非法值，退回默认——表现是「改了设置没生效」。
        if cfg.get("map_mode") not in MAP_MODES:
            cfg["map_mode"] = DEFAULTS["map_mode"]
        if cfg.get("map_quality") not in MAP_QUALITY:
            cfg["map_quality"] = DEFAULTS["map_quality"]
        _sanitize_number(cfg, "auto_stop_silence_s", DEFAULTS["auto_stop_silence_s"])
        _sanitize_number(cfg, "max_record_s", DEFAULTS["max_record_s"])
        _sanitize_number(cfg, "model_idle_unload_min", DEFAULTS["model_idle_unload_min"])
        cfg["auto_stop_silence_s"] = float(cfg["auto_stop_silence_s"])
        cfg["max_record_s"] = int(cfg["max_record_s"])
        cfg["model_idle_unload_min"] = float(cfg["model_idle_unload_min"])
        if cfg.get("model_variant") not in MODEL_VARIANTS:
            cfg["model_variant"] = DEFAULTS["model_variant"]
        if cfg.get("ui_language") not in UI_LANGUAGES:
            # 迁移：拆分前 ui_language 不存在，识别语言 en-US 的老用户继承显示语言
            cfg["ui_language"] = (
                "en-US" if data.get("language") == "en-US" else DEFAULTS["ui_language"]
            )
        return cfg
    except (json.JSONDecodeError, OSError, TypeError):
        return dict(DEFAULTS)


def save(cfg):
    _ensure_dir()
    paths.config_path().parent.mkdir(parents=True, exist_ok=True)
    with open(paths.config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def values_match(def_value, stored) -> bool:
    """设置选项与存储值的匹配：数值跨类型容差（2 == "2.0"），其余精确。

    背景：load() 会把部分数值键规范为 float 存储，而 UI 选项定义为 int，
    字符串直接比较会导致「回显与实际行为不符」。
    """
    if isinstance(def_value, bool):
        return str(def_value).lower() == str(stored).lower()
    if isinstance(def_value, (int, float)):
        try:
            return float(stored) == float(def_value)
        except (TypeError, ValueError):
            return False
    return str(def_value) == str(stored)


def route_for(cfg: dict, bundle_id: str, default: str | None = None) -> str:
    """查出这个前台应用该用哪种投递方式。

    查不到就退回全局 output_mode。**不做模糊匹配**——bundle id 是精确标识，
    猜错的代价（把话粘进密码框）比「没享受到定制」大得多。
    """
    fallback = default or (cfg.get("output_mode") or "paste")
    routes = cfg.get("app_routes")
    if not isinstance(routes, dict) or not bundle_id:
        return fallback
    mode = routes.get(bundle_id)
    if isinstance(mode, str) and mode in OUTPUT_MODES:
        return mode
    return fallback
