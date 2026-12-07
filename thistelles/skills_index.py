"""技能索引：读「有哪些技能、每个技能认哪些词」。

为什么要读两处：挂载目录里的 SKILL.md 是当前实际在用的版本；但上游快照
技能有 sha256 哈希锁，不能往它们的 SKILL.md 里加 `keywords`，Axis 会另存
一份 overlay，并把它和挂载目录合成一份索引给这里读。

- 挂载目录：`~/.agents/skills/*/SKILL.md` 的 frontmatter
- 索引文件：`~/Library/Application Support/Thistelles/skill-keywords.json`

同一技能两边都有时**以挂载目录为准**：那是当前实际在用的版本。
索引里的 `path` 必须是绝对路径——Thistelles 可能在任意工作目录运行。

读不到挂载目录或索引文件时返回空表：新机器、没装 Axis 都是正常状态，
不是错误，也不该弹窗。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_SKILLS_DIR = Path.home() / ".agents" / "skills"
DEFAULT_INDEX_FILE = (
    Path.home() / "Library" / "Application Support" / "Thistelles" / "skill-keywords.json"
)

# 测试与多实例用：把两个位置指到临时目录，不改默认值。
ENV_SKILLS_DIR = "THISTELLES_SKILLS_DIR"
ENV_INDEX_FILE = "THISTELLES_SKILL_INDEX"


def skills_dir() -> str:
    return os.environ.get(ENV_SKILLS_DIR) or str(DEFAULT_SKILLS_DIR)


def index_file() -> str:
    return os.environ.get(ENV_INDEX_FILE) or str(DEFAULT_INDEX_FILE)


# ── frontmatter ──────────────────────────────────────────────────


def _split_frontmatter(text: str) -> list[str]:
    """取开头两条 `---` 之间的行；没有 frontmatter 返回空表。"""
    lines = (text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return lines[1:index]
    return []


def _unquote(value: str) -> str:
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_list(value: str) -> list[str]:
    """解析行内数组 `[a, b, c]`。不引 YAML 库——这里只需要这一种形状。"""
    value = (value or "").strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [w for w in (_unquote(part) for part in value.split(",")) if w]


def _fields(lines: list[str]) -> tuple[str, list[str], str]:
    """从前几行里取 name / keywords / description。

    description 可能是行内一行，也可能是 `|` 块：块形式把后续缩进行拼成一句。
    """
    name = ""
    keywords: list[str] = []
    description = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        # 缩进行属于上一个键的嵌套内容（如 metadata:），这里不关心
        if line[:1] in (" ", "\t") or ":" not in line:
            index += 1
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "keywords":
            keywords = _parse_list(value)
            index += 1
            continue
        if key in ("name", "description"):
            if value in ("|", ">", "|-", ">-", ""):
                block: list[str] = []
                cursor = index + 1
                while cursor < len(lines):
                    if lines[cursor].strip() and lines[cursor][:1] not in (" ", "\t"):
                        break
                    block.append(lines[cursor].strip())
                    cursor += 1
                value = " ".join(part for part in block if part)
                index = cursor
            else:
                index += 1
            if key == "name":
                name = _unquote(value)
            else:
                description = _unquote(value)
            continue
        index += 1
    return name, keywords, description


def _dir_name(entry: str) -> str:
    """目录名 → 技能名。挂载目录带 `--self` / `--axis` 后缀，frontmatter 缺失时去掉。"""
    return entry.split("--", 1)[0] or entry


# ── 两个来源 ─────────────────────────────────────────────────────


def _from_dir(directory: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        entries = sorted(os.listdir(directory))
    except OSError:
        return out
    for entry in entries:
        skill_md = os.path.join(directory, entry, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        try:
            with open(skill_md, encoding="utf-8") as handle:
                text = handle.read()
        except Exception:
            logger.debug("skills_index: 读不了 %s", skill_md, exc_info=True)
            continue
        name, keywords, description = _fields(_split_frontmatter(text))
        name = name or _dir_name(entry)
        if not name or not keywords:
            continue
        out[name] = {
            "name": name,
            "keywords": keywords,
            "description": description,
            "path": skill_md,
        }
    return out


def _from_index(index_path: str) -> dict[str, dict]:
    try:
        with open(index_path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    skills = data.get("skills")
    if not isinstance(skills, dict):
        return {}
    out: dict[str, dict] = {}
    for key, item in skills.items():
        if not isinstance(item, dict):
            continue
        raw_keywords = item.get("keywords")
        if not isinstance(raw_keywords, list):
            continue
        keywords = [str(word).strip() for word in raw_keywords if str(word).strip()]
        name = str(item.get("name") or key).strip()
        path = str(item.get("path") or "").strip()
        # 没有绝对路径的行插进去也没意义（Thistelles 可能在任意工作目录）
        if not name or not keywords or not os.path.isabs(path):
            continue
        out[name] = {
            "name": name,
            "keywords": keywords,
            "description": str(item.get("description") or ""),
            "path": path,
        }
    return out


def load_skills(skills_dir_override=None, index_file_override=None) -> list[dict]:
    """全部「有词」技能，按名字排序。任何异常都返回空表，不抛。"""
    try:
        merged = _from_index(index_file_override or index_file())
        # 挂载目录后写：同一技能以它为准。
        merged.update(_from_dir(skills_dir_override or skills_dir()))
        return sorted(merged.values(), key=lambda skill: skill["name"])
    except Exception:
        logger.exception("skills_index: 读取技能失败")
        return []


# ── 候选行 ───────────────────────────────────────────────────────


ROW_CAP = 7


def _row(skill: dict) -> dict:
    return {
        "kind": "skill",
        "text": skill["path"],
        "name": skill["name"],
        "keywords": list(skill["keywords"]),
        "description": skill["description"],
        "path": skill["path"],
    }


def match_rows(query: str, skills: list[dict], limit: int = ROW_CAP) -> list[dict]:
    """按查询词筛技能：空查询列全部，否则关键词或名字子串命中（中英都认）。"""
    rows, _more = match_rows_with_more(query, skills, limit)
    return rows


def match_rows_with_more(
    query: str, skills: list[dict], limit: int = ROW_CAP
) -> tuple[list[dict], int]:
    """同 `match_rows`，另外返回**被截掉几条**。

    为什么要把这个数带出来：面板只留四行，`#` 空查询会把 14 个技能截成 7 个。
    不告诉人「还有 7 个」，人会以为总共就这么多，也就不会想到继续打字缩小。

    不用「提高 limit」来解决——面板高度是固定的，多出来的行会盖住正文。
    """
    ordered = sorted(skills or [], key=lambda skill: skill["name"])
    needle = (query or "").strip().casefold()
    if not needle:
        matched = ordered
    else:
        matched = [
            skill
            for skill in ordered
            if any(
                needle in part
                for part in [skill["name"].casefold()]
                + [word.casefold() for word in skill["keywords"]]
            )
        ]
    return (
        [_row(skill) for skill in matched[:limit]],
        max(0, len(matched) - limit),
    )
