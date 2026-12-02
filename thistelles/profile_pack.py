"""用户资料包：把 ~/.voice-input/ 里的六个文本文件打成一个 zip，或反向导入。

这里只做纯文件操作，不碰 AppKit。数据仍是文件，不是数据库。

允许进出的名字固定为下面六个；app.log、app.lock、tmp、模型、声音一律不碰。
"""

import logging
import os
import tempfile
import zipfile

logger = logging.getLogger(__name__)

DATA_DIR = os.path.expanduser("~/.voice-input")

ALLOWED_FILES = (
    "config.json",
    "history.json",
    "ledger.json",
    "phrases.json",
    "corrections.md",
    "snippets.md",
)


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
    """把六个允许文件里存在的打进 zip；返回实际打包的文件名。"""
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
    """用 zip 里存在的允许文件覆盖本地同名文件；返回写入的文件名。

    zip 里没有的文件保持不变。一个允许文件都没有时不写盘，返回空列表（失败）。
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
    for name, data in payload.items():
        _atomic_write(os.path.join(dst, name), data)
    return sorted(payload)
