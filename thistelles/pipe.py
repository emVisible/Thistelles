"""从送出的话里长出可复用的刺。

账本只记录经过 Thistelles 送出的文本，不读其它应用的输入框或会话库。
重复到一定次数后由用户确认，才写进刺。短刺会回到听写的上下文里。
"""

import difflib
import json
import os
import re
import threading
import unicodedata
from datetime import datetime

from . import tok

DATA_DIR = os.path.expanduser("~/.voice-input")
LEDGER_FILE = os.path.join(DATA_DIR, "ledger.json")
PHRASES_FILE = os.path.join(DATA_DIR, "phrases.json")

LEDGER_LIMIT = 2000
RIPEN_MIN_COUNT = 3
RIPEN_MIN_CHARS = 8
NEAR_RATIO = 0.92
# 听写 initial_prompt 大约只有 220 字，长提示词会挤掉上一段上下文。
BIAS_MAX_CHARS = 24
BIAS_MAX_TERMS = 2
THORN_CAP = 3
RECENT_CAP = 3
ROW_CAP = 7

_lock = threading.Lock()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text.casefold()


def filter_query(draft: str) -> str | None:
    """短的单行是在回想；换行或写长了就是正文，不再拿来过滤。"""
    raw = draft or ""
    if "\n" in raw:
        return None
    s = raw.strip()
    if not s or len(s) > 40:
        return None
    return s.casefold()


def _now() -> str:
    return datetime.now().strftime("%m-%d %H:%M")


def _read(path: str) -> list:
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _write(path: str, data: list):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_ledger() -> list[dict]:
    with _lock:
        return _read(LEDGER_FILE)


def load_phrases() -> list[dict]:
    with _lock:
        return _read(PHRASES_FILE)


def record(text: str, origin: str, app_id: str = "", app_name: str = ""):
    """记一笔已经送出的话。若正文就是某根刺，给那根刺计一次使用。"""
    shown = (text or "").strip()
    norm = normalize(shown)
    if not norm:
        return
    with _lock:
        entries = _read(LEDGER_FILE)
        entries.insert(0, {
            "text": shown,
            "time": _now(),
            "origin": origin,
            "app": app_id,
            "app_name": app_name,
        })
        _write(LEDGER_FILE, entries[:LEDGER_LIMIT])
        phrases = _read(PHRASES_FILE)
        changed = False
        for phrase in phrases:
            if normalize(phrase.get("text") or "") != norm:
                continue
            phrase["uses"] = int(phrase.get("uses") or 0) + 1
            apps = [a for a in (phrase.get("apps") or []) if a and a != app_name]
            if app_name:
                apps.insert(0, app_name)
            phrase["apps"] = apps[:6]
            changed = True
            break
        if changed:
            _write(PHRASES_FILE, phrases)


def repetition(entries: list[dict], text: str) -> int:
    """整段重复次数。已有两次精确命中时，把很接近的句子并进来。"""
    norm = normalize(text)
    if len(norm) < RIPEN_MIN_CHARS:
        return 0
    exact = 0
    for entry in entries:
        if normalize(entry.get("text") or "") == norm:
            exact += 1
    if exact < 2:
        return exact
    near = 0
    for entry in entries[:50]:
        other = normalize(entry.get("text") or "")
        if not other or other == norm:
            continue
        if abs(len(other) - len(norm)) > max(8, int(len(norm) * 0.15)):
            continue
        if difflib.SequenceMatcher(None, norm, other).ratio() >= NEAR_RATIO:
            near += 1
    return exact + near


def _is_phrase(phrases: list[dict], text: str) -> bool:
    norm = normalize(text)
    return any(normalize(p.get("text") or "") == norm for p in phrases)


def _can_ripen(text: str, entries: list[dict], phrases: list[dict]) -> bool:
    if _is_phrase(phrases, text):
        return False
    return repetition(entries, text) >= RIPEN_MIN_COUNT


def can_ripen(text: str, entries: list[dict] | None = None, phrases: list[dict] | None = None) -> bool:
    if entries is None or phrases is None:
        with _lock:
            if entries is None:
                entries = _read(LEDGER_FILE)
            if phrases is None:
                phrases = _read(PHRASES_FILE)
    return _can_ripen(text, entries, phrases)


def ripen(text: str, app_name: str = "") -> bool:
    """用户确认后才留下。已经是刺则不动。"""
    shown = (text or "").strip()
    if not normalize(shown):
        return False
    with _lock:
        phrases = _read(PHRASES_FILE)
        if _is_phrase(phrases, shown):
            return False
        phrases.insert(0, {
            "text": shown,
            "created": _now(),
            "uses": 0,
            "apps": [app_name] if app_name else [],
        })
        _write(PHRASES_FILE, phrases)
    return True


def bias_terms() -> list[str]:
    """短刺注入下一次听写。长句留在面板里，不进识别上下文。"""
    with _lock:
        phrases = _read(PHRASES_FILE)
    phrases = sorted(phrases, key=lambda p: int(p.get("uses") or 0), reverse=True)
    out: list[str] = []
    for phrase in phrases:
        term = (phrase.get("text") or "").strip()
        if not term or "\n" in term or len(term) > BIAS_MAX_CHARS:
            continue
        out.append(term)
        if len(out) >= BIAS_MAX_TERMS:
            break
    return out


def _suggest(draft: str, front_app: str, entries: list[dict], phrases: list[dict]) -> list[dict]:
    rows: list[dict] = []
    if _can_ripen(draft, entries, phrases):
        rows.append({
            "kind": "offer",
            "text": draft.strip(),
            "count": repetition(entries, draft),
            "app_name": "",
            "ripe": True,
        })

    query = filter_query(draft)

    def matches(text: str) -> bool:
        if query is None:
            return True
        return query in text.casefold()

    thorns = []
    for phrase in phrases:
        text = phrase.get("text") or ""
        if not matches(text):
            continue
        apps = [a for a in (phrase.get("apps") or []) if a]
        thorns.append({
            "kind": "thorn",
            "text": text,
            "count": repetition(entries, text) or int(phrase.get("uses") or 0),
            "app_name": apps[0] if apps else "",
            "ripe": False,
            "here": bool(front_app) and front_app in apps,
        })
    thorns.sort(key=lambda row: (row["here"], row["count"]), reverse=True)
    rows.extend(thorns[:THORN_CAP])

    seen = {normalize(row["text"]) for row in rows}
    recent = []
    for entry in entries:
        text = entry.get("text") or ""
        norm = normalize(text)
        if not norm or norm in seen or not matches(text):
            continue
        seen.add(norm)
        recent.append({
            "kind": "recent",
            "text": text,
            "count": repetition(entries, text),
            "app_name": entry.get("app_name") or "",
            "ripe": _can_ripen(text, entries, phrases),
        })
        if len(recent) >= RECENT_CAP:
            break
    rows.extend(recent)
    return rows[:ROW_CAP]


def _units(text: str) -> list[str]:
    """和 Tab 接受补全用同一套边界：空白、汉字、标点、英文词/标识符各成一段。

    tok.next_unit 对全角标点（如 `，`）可能不前进；这时把当前字符单独收成
    一段再继续，保证一定前进。
    """
    units: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        end = tok.next_unit(text, i)
        if end <= i:
            end = i + 1
        units.append(text[i:end])
        i = end
    return units


def _corpus(entries: list[dict], phrases: list[dict]):
    """产出 (text, age)：age 越小越新。

    账本 insert(0)，列表越靠前越新；短语接在账本后面，比账本旧。
    同一句既在账本又在短语里时只算账本那一次。
    """
    ledger_norms = {normalize(entry.get("text") or "") for entry in entries}
    age = 0
    for entry in entries:
        yield entry.get("text") or "", age
        age += 1
    for phrase in phrases:
        text = phrase.get("text") or ""
        norm = normalize(text)
        if norm and norm in ledger_norms:
            continue
        yield text, age
        age += 1


def _complete(draft: str, entries: list[dict], phrases: list[dict]) -> str:
    """只预测正文最后一个内容单位的下一段，不另做模型。

    语料按单位切分，统计「上下文 → 下一个单位」一起出现的次数；同一对至少
    两次才优先，只出现一次时退回下一个单位自己的出现次数（也要至少两次）。
    正文结尾是半截词就按整段相等去比，不做前缀匹配。
    """
    if not draft or not draft.strip():
        return ""
    draft_units = _units(draft)
    ends_with_space = draft_units[-1].isspace()
    context = ""
    for unit in reversed(draft_units):
        if not unit.isspace():
            context = unit.casefold()
            break
    if not context:
        return ""

    pairs: dict[tuple[str, str], dict] = {}
    unigram: dict[str, int] = {}
    for text, age in _corpus(entries, phrases):
        prev = None
        gap = ""
        for unit in _units(text):
            if unit.isspace():
                gap += unit
                continue
            key = unit.casefold()
            unigram[key] = unigram.get(key, 0) + 1
            if prev is not None:
                stats = pairs.get((prev, key))
                if stats is None:
                    pairs[(prev, key)] = {
                        "count": 1, "age": age, "sep": gap, "next": unit,
                    }
                else:
                    stats["count"] += 1
                    # 同一条语料里越靠后的位置越新，用它记下最近的写法
                    if age <= stats["age"]:
                        stats["age"] = age
                        stats["sep"] = gap
                        stats["next"] = unit
            prev = key
            gap = ""

    best_rank = None
    best = ""
    for (prev, key), stats in pairs.items():
        if prev != context:
            continue
        count = stats["count"]
        if count >= 2:
            score, tier = count, 1
        else:
            score = unigram.get(key, 0)
            if score < 2:
                continue
            tier = 0
        rank = (tier, score, -stats["age"])
        if best_rank is None or rank > best_rank:
            best_rank = rank
            sep = "" if ends_with_space else stats["sep"]
            best = sep + stats["next"]
    return best


def complete(
    draft: str,
    entries: list[dict] | None = None,
    phrases: list[dict] | None = None,
) -> str:
    if entries is None or phrases is None:
        with _lock:
            if entries is None:
                entries = _read(LEDGER_FILE)
            if phrases is None:
                phrases = _read(PHRASES_FILE)
    return _complete(draft, entries, phrases)


def suggest(
    draft: str,
    front_app: str = "",
    entries: list[dict] | None = None,
    phrases: list[dict] | None = None,
) -> list[dict]:
    if entries is None or phrases is None:
        with _lock:
            if entries is None:
                entries = _read(LEDGER_FILE)
            if phrases is None:
                phrases = _read(PHRASES_FILE)
    return _suggest(draft, front_app, entries, phrases)


def export_text(title: str = "已结的刺") -> str:
    with _lock:
        phrases = _read(PHRASES_FILE)
    if not phrases:
        return ""
    blocks = [title]
    for i, phrase in enumerate(phrases, 1):
        apps = " ".join(a for a in (phrase.get("apps") or []) if a)
        mark = f"  {apps}" if apps else ""
        blocks.append(f"{i}. ×{int(phrase.get('uses') or 0)}{mark}\n{phrase.get('text') or ''}")
    return "\n\n".join(blocks) + "\n"
