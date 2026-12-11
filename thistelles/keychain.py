"""表单密码：只进系统钥匙串，不进 SQLite。

**为什么不是 SQLite 加密列**：加密列需要一个密钥，密钥最终还是要放在
Keychain 或一个主密码里。既然 Thistelles 已经有稳定签名（重建不换身份），
Keychain 是成本最低、系统级、无需用户每次输密码的存放处。

条目形状：
    class    = generic password
    service  = com.thistelles.forms
    account  = <form ref>         例如 "login"
    data     = UTF-8 字节

不记录值，不写日志。读取失败返回 None，由调用方决定提示什么。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

SERVICE = "com.thistelles.forms"


def _api():
    from Security import (
        SecItemAdd,
        SecItemCopyMatching,
        SecItemDelete,
        kSecAttrAccount,
        kSecAttrAccessible,
        kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        kSecAttrService,
        kSecClass,
        kSecClassGenericPassword,
        kSecReturnData,
        kSecValueData,
    )

    return {
        "add": SecItemAdd,
        "get": SecItemCopyMatching,
        "delete": SecItemDelete,
        "account": kSecAttrAccount,
        "accessible": kSecAttrAccessible,
        "accessible_value": kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        "service": kSecAttrService,
        "class": kSecClass,
        "class_value": kSecClassGenericPassword,
        "return_data": kSecReturnData,
        "value_data": kSecValueData,
    }


def _query(ref: str) -> dict:
    api = _api()
    return {
        api["class"]: api["class_value"],
        api["service"]: SERVICE,
        api["account"]: ref,
    }


def get(ref: str) -> str | None:
    """读一条密码；没有或读不到返回 None。"""
    try:
        from Foundation import NSData

        api = _api()
        q = _query(ref)
        q[api["return_data"]] = True
        err, data = api["get"](q, None)
        if err != 0 or data is None:
            return None
        raw = bytes(data)
        return raw.decode("utf-8")
    except Exception:
        logger.warning("keychain: read failed (%s)", ref, exc_info=True)
        return None


def set(ref: str, secret: str) -> bool:
    """写入或覆盖一条密码。"""
    try:
        from Foundation import NSData

        api = _api()
        delete(ref)
        q = _query(ref)
        raw = secret.encode("utf-8")
        q[api["value_data"]] = NSData.dataWithBytes_length_(raw, len(raw))
        q[api["accessible"]] = api["accessible_value"]
        err, _ = api["add"](q, None)
        if err != 0:
            logger.warning("keychain: write failed (%s) err=%s", ref, err)
            return False
        return True
    except Exception:
        logger.warning("keychain: write exception (%s)", ref, exc_info=True)
        return False


def delete(ref: str) -> bool:
    try:
        api = _api()
        err = api["delete"](_query(ref))
        return err == 0
    except Exception:
        logger.warning("keychain: delete failed (%s)", ref, exc_info=True)
        return False
