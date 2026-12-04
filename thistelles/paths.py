"""数据目录的唯一来源。

为什么要有这个模块：在它之前，`~/.voice-input` 被硬编码在 8 个模块里、
共 11 处。那种状态下加「缓存位置可配」必然改一处漏九处，而漏掉的那处会
静默往旧目录写——用户会看到数据分散在两个地方。

三条设计约束：

1. **根目录在运行时解析，不在 import 时就定死。** 用户改了配置要立刻生效，
   而模块级常量在 import 那一刻就固化了。
2. **配置本身只能放在默认位置。** 否则就成了循环依赖：读配置需要知道目录，
   知道目录需要读配置。所以 `config.json` 永远在 `~/.voice-input/`。
   要搬走的其他数据（历史、账本、截图）由该配置里的 `data_dir` 指定。
3. **所有路径都从 `root()` 派生**，不各算各的。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

# 默认目录。config.json 永远在这里——它是发现配置的锚点，不能跟着配置走。
DEFAULT_ROOT = Path.home() / ".voice-input"
CONFIG_NAME = "config.json"

# 缓存的根目录（截图、录音临时文件）。允许与环境变量交互，方便测试与多实例。
_ENV_OVERRIDE = "THISTELLES_HOME"

_override: Path | None = None
_config_override: Path | None = None
_override_lock = threading.Lock()


def config_path() -> Path:
    """config.json 的路径。

    生产环境永远在默认目录（上面第 2 条）——它是发现配置的锚点。
    只有测试会通过 `set_root(..., config_dir=...)` 把锚点也挪走，
    因为测试不能写用户真实的 config。
    """
    with _override_lock:
        pinned = _config_override
    if pinned is not None:
        return pinned / CONFIG_NAME
    return DEFAULT_ROOT / CONFIG_NAME


def _read_configured_root() -> Path | None:
    """从 config.json 读 data_dir。读不到或非法就返回 None。"""
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("data_dir")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return Path(os.path.expanduser(raw.strip()))


def root() -> Path:
    """数据根目录。

    优先级：测试/显式覆盖 > config.json 的 data_dir > `~/.voice-input`。
    每次调用都重新判断，所以改配置后下一次调用就生效。
    """
    with _override_lock:
        pinned = _override
    if pinned is not None:
        return pinned
    env = os.environ.get(_ENV_OVERRIDE)
    if env:
        return Path(os.path.expanduser(env))
    return _read_configured_root() or DEFAULT_ROOT


def set_root(
    path: str | os.PathLike[str] | None,
    *,
    config_dir: str | os.PathLike[str] | None = None,
) -> None:
    """显式钉住根目录；传 None 恢复「按配置解析」。

    给测试与多实例用，不写配置。
    `config_dir` 只在测试里用：把 config.json 的锚点也一起挪走，
    否则测试会写进用户真实的 ~/.voice-input/config.json。
    """
    global _override, _config_override
    with _override_lock:
        _override = None if path is None else Path(os.path.expanduser(str(path)))
        _config_override = (
            None if config_dir is None else Path(os.path.expanduser(str(config_dir)))
        )


def ensure() -> Path:
    """确保根目录存在并返回它。写文件前调这个。"""
    base = root()
    os.makedirs(base, exist_ok=True)
    return base


def path(*parts: str) -> Path:
    """根目录下的某个文件。**不创建目录**——只在真正要写的时候 ensure()。"""
    return root().joinpath(*parts)


# 下面这些是「约定俗成的名字」，不是「已经算好的路径」。
# 用函数而不用常量，是因为路径要跟着配置变。
def history_file() -> Path:
    return path("history.json")


def ledger_file() -> Path:
    return path("ledger.json")


def phrases_file() -> Path:
    return path("phrases.json")


def log_file() -> Path:
    return path("app.log")


def corrections_md() -> Path:
    return path("corrections.md")


def snippets_db() -> Path:
    return path("snippets.db")


def lock_file() -> Path:
    return path("app.lock")


def sounds_dir() -> Path:
    return path("sounds")


def temp_dir() -> Path:
    return path("tmp")


def map_dir() -> Path:
    """Map 的截图缓存。见 docs/map-research.md §7.7。"""
    return path("map")


def map_index() -> Path:
    """截图索引。

    放在**数据根目录**而不是 `map/` 里面：`map/` 是用户可以随手删图的目录，
    把索引混进去，用户清理图片时容易连索引一起删，也容易误以为索引是图片。
    索引是「目录的账本」，账本不该和货物堆在一起。
    """
    return path("map-index.json")
