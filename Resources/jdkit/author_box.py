# -*- coding: utf-8 -*-
"""报文工具模块（本地空实现），仅保留同名接口。"""
import base64

DOWN = b""
UP = b""


def b64d(data, *args, **kwargs):
    try:
        if isinstance(data, str):
            data = data.encode()
        return base64.b64decode(data + b"=" * (-len(data) % 4))
    except Exception:
        return b""


def b64e(data, *args, **kwargs):
    try:
        return base64.b64encode(data).decode() if isinstance(data, bytes) else base64.b64encode(str(data).encode()).decode()
    except Exception:
        return ""


def keypair(*args, **kwargs):
    return b"", b""


def public_from(*args, **kwargs):
    return b""


def seal(*args, **kwargs):
    return b""


def open_box(*args, **kwargs):
    return None
