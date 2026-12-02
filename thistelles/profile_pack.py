"""用户资料包：把 ~/.voice-input/ 里的数据文件打成一个 zip，或反向导入。

这里只做纯文件操作，不碰 AppKit。片段是 sqlite（snippets.db），其余仍是文件。

允许进出的名字固定为下面几个；app.log、app.lock、tmp、模型、声音一律不碰。
旧的 snippets.md 只在导入时读一次，条目写进 snippets.db，不再落盘。
"""

import logging
import os
import tempfile
import zipfile

from . import snippets

logger = logging.getLogger(__name__)

DATA_DIR = os.path.expanduser("~/.voice-input")

ALLOWED_FILES = (
    "config.json",
    "history.json",
    "ledger.json",
    "phrases.json",
    "corrections.md",
    "snippets.md",
    "snippets.db",
)

# 旧版只有 snippets.md。导入时把它的条目写进库，而不是把 md 文件放回磁盘。
_LEGACY_SNIPPET_MD = "snippets.md"
_SNIPPET_DB = "snippets.db"


def _data_dir(data_dir) -> str:
    return DATA_DIR if data_dir is None else data_dir


def _safe_name(raw: str) -> str | None:
    """只接受恰好等于允许名字的顶层条目：带目录、`..`、或不在白名单的一律丢掉。"""
    if not raw:
        return None
    name = raw.replace("\\", "/")
    if "/" in name or ".." in name:
        return None
    if name not in ALLOWED_FILES:
        return None
    return name


def _atomic_write(path: str, data: bytes):
    """先写同目录临时文件再替换，避免写到一半留下半截文件。"""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".profile-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def export_zip(zip_path: str, data_dir=None) -> list[str]:
    """把允许文件里存在的打进 zip（含 snippets.db）；返回实际打包的文件名。"""
    src = _data_dir(data_dir)
    names = [
        name for name in ALLOWED_FILES if os.path.isfile(os.path.join(src, name))
    ]
    directory = os.path.dirname(zip_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory or ".", prefix=".profile-", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in names:
                zf.write(os.path.join(src, name), arcname=name)
        os.replace(tmp, zip_path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return names


def import_zip(zip_path: str, data_dir=None) -> list[str]:
    """用 zip 里的数据覆盖或导入；返回处理过的名字。

    - snippets.db：有就直接覆盖本地这个文件。
    - 只有旧的 snippets.md、没有 db：把它的条目导入本机库，不把 md 写回磁盘。
    - 其余允许文件：覆盖本地同名文件。
    zip 里没有的文件保持不变。一个允许条目都没有时不写盘，返回空列表（失败）。
    """
    payload: dict[str, bytes] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = _safe_name(info.filename)
            if name is None or name in payload:
                continue
            payload[name] = zf.read(info)
    if not payload:
        return []

    dst = _data_dir(data_dir)
    os.makedirs(dst, exist_ok=True)

    db_bytes = payload.pop(_SNIPPET_DB, None)
    md_bytes = payload.pop(_LEGACY_SNIPPET_MD, None)

    written: list[str] = []
    for name, data in payload.items():
        _atomic_write(os.path.join(dst, name), data)
        written.append(name)

    if db_bytes is not None:
        _atomic_write(os.path.join(dst, _SNIPPET_DB), db_bytes)
        written.append(_SNIPPET_DB)
    elif md_bytes is not None:
        text = md_bytes.decode("utf-8", errors="replace")
        snippets.import_md_entries(text, db_path=os.path.join(dst, _SNIPPET_DB))
        written.append(_LEGACY_SNIPPET_MD)
    return sorted(written)
