"""Map 的截图缓存：落盘、可列出、可清理、位置跟随数据目录。

为什么截图要落盘：主人后续要做「图片 & 文本同时管理与粘贴」的富文本聚合
input。截图因此是**可管理的持久资产**，不是一次性产物。

三条设计约束：
1. 文件名带时间戳与应用名，人能直接在 Finder 里认出来。
2. `index.json` 是给「最近截的图」列表用的——不能让用户翻文件系统。
3. 清理按**总大小**封顶，不按条数：截图体积差异太大，按条数不可预测。

写盘失败不抛给调用方（Map 的主产物是 DSL，截图是附加），但要记日志。
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .. import paths

logger = logging.getLogger(__name__)

# 默认总大小上限。200 MB 大约是一千多张 1080p 窗口截图。
DEFAULT_MAX_BYTES = 200 * 1024 * 1024
INDEX_NAME = "index.json"


@dataclass
class ShotEntry:
    """一张截图的元信息。给「富文本管理」列表用。"""

    filename: str
    created_at: str          # ISO 8601，本地时间
    app: str
    window_title: str
    width: int
    height: int
    regions: int = 0
    text_rows: int = 0
    source: str = "vision"   # vision | both | ax | image | adopted
    # 这张图是谁要的：human（框选/贴图）还是 ai（给模型读）。
    # 列表里分开看，别混成一锅。
    kind: str = "human"
    bytes: int = 0

    def path(self) -> Path:
        return paths.map_dir() / self.filename


def _iso(when: datetime | None = None) -> str:
    return (when or datetime.now()).isoformat(timespec="seconds")


def safe_stem(text: str, limit: int = 40) -> str:
    """把应用名/窗口名压成安全的文件名片段。

    保留中文（macOS 文件名支持），只去掉路径分隔符与控制字符，
    因为用英文 slug 会把中文标题变成一串无意义的拼音或破折号。
    """
    banned = set('/\\:*?"<>|\t\n\r\x00')
    cleaned = "".join("_" if ch in banned else ch for ch in text).strip()
    cleaned = cleaned[:limit].strip("._")
    return cleaned or "unknown"


def make_filename(app: str, window_title: str, when: datetime | None = None) -> str:
    """2026-12-03T21-42-11_Xcode_Openstrat.png —— 按名字就能排序与辨认。"""
    stamp = (when or datetime.now()).strftime("%Y-%m-%dT%H-%M-%S")
    return f"{stamp}_{safe_stem(app, 24)}_{safe_stem(window_title, 32)}.png"


def _read_raw_index() -> list[dict]:
    try:
        with open(paths.map_index(), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError, TypeError):
        return []
    return raw if isinstance(raw, list) else []


def _parse(items: list[dict]) -> list[ShotEntry]:
    entries: list[ShotEntry] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            entries.append(
                ShotEntry(**{k: item[k] for k in ShotEntry.__annotations__ if k in item})
            )
        except TypeError:
            continue  # 缺字段或多了字段，跳过这一条
    return entries


def _adopt_orphans(entries: list[ShotEntry], known: set[str]) -> list[ShotEntry]:
    """把磁盘上有、索引里没有的图收编进来。

    为什么要收编：用户会在 Finder 里自己放图进来（比如从别处拖一张过来
    一起管理），也会用别的工具截一张。索引若只认自己写过的记录，这些图就
    永远不出现在列表里——「可管理」就成了假的。

    文件的修改时间只是近似（用它当 created_at），但比没有好。
    """
    base = paths.map_dir()
    if not base.is_dir():
        return entries
    for png in sorted(base.glob("*.png")):
        if png.name in known:
            continue
        try:
            stat = png.stat()
        except OSError:
            continue
        # 文件名格式：YYYY-MM-DDTHH-MM-SS_app_title.png
        stem = png.stem
        app, _, title = stem.partition("_")[2].partition("_") if "_" in stem else ("", "", "")
        entries.append(
            ShotEntry(
                filename=png.name,
                created_at=datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                app=app or "unknown",
                window_title=title or "",
                width=0,
                height=0,
                source="adopted",
                bytes=stat.st_size,
            )
        )
    return entries


def load_index(*, sync: bool = True) -> list[ShotEntry]:
    """读索引。

    `sync=True`（默认）时以**磁盘为准**：
    - 索引里有、磁盘上没有的条目 → 丢掉（用户删了图）
    - 磁盘上有、索引里没有的图 → 收编（用户放进来的）

    为什么默认同步：`map/` 是用户会随手清理的目录，索引若不同步，删完图
    列表里还挂着一堆打不开的条目。这与「方便用户管理」的要求冲突。
    """
    entries = _parse(_read_raw_index())
    if not sync:
        return entries

    base = paths.map_dir()
    alive: list[ShotEntry] = []
    changed = False
    for entry in entries:
        if (base / entry.filename).is_file():
            alive.append(entry)
        else:
            changed = True  # 用户删了图

    before = len(alive)
    alive = _adopt_orphans(alive, {e.filename for e in alive})
    if len(alive) != before:
        changed = True  # 磁盘上多了图

    if changed:
        try:
            save_index(alive)
        except OSError:
            pass
    return alive


def save_index(entries: Iterable[ShotEntry]) -> None:
    paths.ensure()
    os.makedirs(paths.map_dir(), exist_ok=True)
    tmp = paths.map_index().with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([asdict(e) for e in entries], f, ensure_ascii=False, indent=2)
    os.replace(tmp, paths.map_index())  # 原子替换，避免写一半被读到


def record(
    png_bytes: bytes,
    *,
    app: str,
    window_title: str,
    width: int,
    height: int,
    regions: int = 0,
    text_rows: int = 0,
    source: str = "vision",
    kind: str = "human",
    when: datetime | None = None,
) -> ShotEntry | None:
    """写一张截图并登记。返回条目；写盘失败返回 None（不抛）。"""
    filename = make_filename(app, window_title, when)
    target = paths.map_dir() / filename
    try:
        paths.ensure()
        os.makedirs(paths.map_dir(), exist_ok=True)
        with open(target, "wb") as f:
            f.write(png_bytes)
    except OSError as exc:
        logger.warning("map: 截图写盘失败 %s（%s），本次只走 DSL", target, exc)
        return None

    entry = ShotEntry(
        filename=filename,
        # 用与文件名同一个时间点：否则 created_at 与文件名会差几毫秒，
        # 排序和「按名字找文件」就对不上了。
        created_at=_iso(when),
        app=app,
        window_title=window_title,
        width=width,
        height=height,
        regions=regions,
        text_rows=text_rows,
        source=source,
        kind=kind,
        bytes=len(png_bytes),
    )
    # 同名文件算「同一张图的新版本」：先移除旧记录再追加，否则同一秒内
    # 截同名窗口会在索引里留下两条指向同一文件的条目。
    index = load_index(sync=False)
    index = [e for e in index if e.filename != filename]
    index.append(entry)
    try:
        save_index(index)
    except OSError as exc:
        logger.warning("map: 索引更新失败（%s），截图仍在磁盘上", exc)
    return entry


def recent(limit: int = 20) -> list[ShotEntry]:
    """最近的截图，新到旧。给「富文本管理」列表用。"""
    return sorted(load_index(), key=lambda e: e.created_at, reverse=True)[:limit]


def total_bytes() -> int:
    """已登记截图的总大小。以磁盘为准，不信任索引里的 bytes 字段。"""
    total = 0
    base = paths.map_dir()
    if not base.is_dir():
        return 0
    for entry in load_index():
        try:
            total += (base / entry.filename).stat().st_size
        except OSError:
            continue
    return total


def prune(max_bytes: int = DEFAULT_MAX_BYTES) -> int:
    """按总大小封顶，删最旧的。返回删掉的文件数。

    不按条数：截图体积差异太大（一张纯色窗口 20 KB，一张图表窗口 2 MB），
    按条数会让「上限」变得不可预测。
    """
    entries = sorted(load_index(), key=lambda e: e.created_at)
    base = paths.map_dir()
    sizes: list[tuple[ShotEntry, int]] = []
    for entry in entries:
        try:
            sizes.append((entry, (base / entry.filename).stat().st_size))
        except OSError:
            continue  # 文件已不在，索引里留着也不算负担

    total = sum(size for _, size in sizes)
    removed: set[str] = set()
    for entry, size in sizes:  # 从旧到新删
        if total <= max_bytes:
            break
        try:
            os.unlink(base / entry.filename)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("map: 删不掉 %s（%s）", entry.filename, exc)
            continue
        removed.add(entry.filename)
        total -= size

    if removed:
        try:
            save_index([e for e in entries if e.filename not in removed])
        except OSError as exc:
            logger.warning("map: 清理后索引更新失败（%s）", exc)
    return len(removed)


def clear() -> int:
    """删掉所有截图的**文件**，保留索引以外的目录结构。返回删除数量。

    为什么只删文件不删目录：目录可能正被 Finder 打开，删了会让用户困惑。
    """
    removed = 0
    for entry in load_index():
        try:
            os.unlink(paths.map_dir() / entry.filename)
            removed += 1
        except OSError:
            continue
    try:
        save_index([])
    except OSError:
        pass
    return removed
