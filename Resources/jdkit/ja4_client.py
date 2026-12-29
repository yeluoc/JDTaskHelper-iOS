# -*- coding: utf-8 -*-
"""按抓包 UA 里的系统版本自己组 TLS ClientHello。

iOS 13、14–15、16–17、18–19、26–27 和 Android 10–17 各有一套。对不上的账号跳过。
JA4 只看套件集合、扩展集合、签名算法顺序和 ALPN。握手是 TLS 1.3。
"""

import ctypes
import hashlib
import hmac
import os
import re
import socket
import ssl
import sys
import threading
from ctypes import (
    CDLL,
    POINTER,
    byref,
    c_char_p,
    c_int,
    c_long,
    c_size_t,
    c_ubyte,
    c_void_p,
    cast,
    create_string_buffer,
    pointer,
)
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import requests


_GREASE = (
    0x0A0A, 0x1A1A, 0x2A2A, 0x3A3A, 0x4A4A, 0x5A5A, 0x6A6A, 0x7A7A,
    0x8A8A, 0x9A9A, 0xAAAA, 0xBABA, 0xCACA, 0xDADA, 0xEAEA, 0xFAFA,
)
_GREASE_HEAD = -1
_GREASE_TAIL = -2
_ALPNS = (b"h2", b"http/1.1")
# iOS 把 ClientHello 补到 512 字节。0 表示这个版本本来就没有 padding。
_PAD_512 = 512

_STATIC = [
    ("", ""),
    (":authority", ""), (":method", "GET"), (":method", "POST"),
    (":path", "/"), (":path", "/index.html"), (":scheme", "http"), (":scheme", "https"),
    (":status", "200"), (":status", "204"), (":status", "206"), (":status", "304"),
    (":status", "400"), (":status", "404"), (":status", "500"),
    ("accept-charset", ""), ("accept-encoding", "gzip, deflate"), ("accept-language", ""),
    ("accept-ranges", ""), ("accept", ""), ("access-control-allow-origin", ""),
    ("age", ""), ("allow", ""), ("authorization", ""), ("cache-control", ""),
    ("content-disposition", ""), ("content-encoding", ""), ("content-language", ""),
    ("content-length", ""), ("content-location", ""), ("content-range", ""),
    ("content-type", ""), ("cookie", ""), ("date", ""), ("etag", ""), ("expect", ""),
    ("expires", ""), ("from", ""), ("host", ""), ("if-match", ""), ("if-modified-since", ""),
    ("if-none-match", ""), ("if-range", ""), ("if-unmodified-since", ""), ("last-modified", ""),
    ("link", ""), ("location", ""), ("max-forwards", ""), ("proxy-authenticate", ""),
    ("proxy-authorization", ""), ("range", ""), ("referer", ""), ("refresh", ""),
    ("retry-after", ""), ("server", ""), ("set-cookie", ""), ("strict-transport-security", ""),
    ("transfer-encoding", ""), ("user-agent", ""), ("vary", ""), ("via", ""),
    ("www-authenticate", ""),
]

# HPACK 霍夫曼码，RFC 7541 附录 B。最后一项是 EOS。
_HUFF_CODE = [
    0x1ff8, 0x7fffd8, 0xfffffe2, 0xfffffe3, 0xfffffe4, 0xfffffe5, 0xfffffe6, 0xfffffe7,
    0xfffffe8, 0xffffea, 0x3ffffffc, 0xfffffe9, 0xfffffea, 0x3ffffffd, 0xfffffeb, 0xfffffec,
    0xfffffed, 0xfffffee, 0xfffffef, 0xffffff0, 0xffffff1, 0xffffff2, 0x3ffffffe, 0xffffff3,
    0xffffff4, 0xffffff5, 0xffffff6, 0xffffff7, 0xffffff8, 0xffffff9, 0xffffffa, 0xffffffb,
    0x14, 0x3f8, 0x3f9, 0xffa, 0x1ff9, 0x15, 0xf8, 0x7fa, 0x3fa, 0x3fb, 0xf9, 0x7fb, 0xfa,
    0x16, 0x17, 0x18, 0x0, 0x1, 0x2, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f, 0x5c, 0xfb,
    0x7ffc, 0x20, 0xffb, 0x3fc, 0x1ffa, 0x21, 0x5d, 0x5e, 0x5f, 0x60, 0x61, 0x62, 0x63, 0x64,
    0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x6b, 0x6c, 0x6d, 0x6e, 0x6f, 0x70, 0x71, 0x72, 0xfc,
    0x73, 0xfd, 0x1ffb, 0x7fff0, 0x1ffc, 0x3ffc, 0x22, 0x7ffd, 0x3, 0x23, 0x4, 0x24, 0x5, 0x25,
    0x26, 0x27, 0x6, 0x74, 0x75, 0x28, 0x29, 0x2a, 0x7, 0x2b, 0x76, 0x2c, 0x8, 0x9, 0x2d, 0x77,
    0x78, 0x79, 0x7a, 0x7b, 0x7ffe, 0x7fc, 0x3ffd, 0x1ffd, 0xffffffc, 0xfffe6, 0x3fffd2, 0xfffe7,
    0xfffe8, 0x3fffd3, 0x3fffd4, 0x3fffd5, 0x7fffd9, 0x3fffd6, 0x7fffda, 0x7fffdb, 0x7fffdc,
    0x7fffdd, 0x7fffde, 0xffffeb, 0x7fffdf, 0xffffec, 0xffffed, 0x3fffd7, 0x7fffe0, 0xffffee,
    0x7fffe1, 0x7fffe2, 0x7fffe3, 0x7fffe4, 0x1fffdc, 0x3fffd8, 0x7fffe5, 0x3fffd9, 0x7fffe6,
    0x7fffe7, 0xffffef, 0x3fffda, 0x1fffdd, 0xfffe9, 0x3fffdb, 0x3fffdc, 0x7fffe8, 0x7fffe9,
    0x1fffde, 0x7fffea, 0x3fffdd, 0x3fffde, 0xfffff0, 0x1fffdf, 0x3fffdf, 0x7fffeb, 0x7fffec,
    0x1fffe0, 0x1fffe1, 0x3fffe0, 0x1fffe2, 0x7fffed, 0x3fffe1, 0x7fffee, 0x7fffef, 0xfffea,
    0x3fffe2, 0x3fffe3, 0x3fffe4, 0x7ffff0, 0x3fffe5, 0x3fffe6, 0x7ffff1, 0x3ffffe0, 0x3ffffe1,
    0xfffeb, 0x7fff1, 0x3fffe7, 0x7ffff2, 0x3fffe8, 0x1ffffec, 0x3ffffe2, 0x3ffffe3, 0x3ffffe4,
    0x7ffffde, 0x7ffffdf, 0x3ffffe5, 0xfffff1, 0x1ffffed, 0x7fff2, 0x1fffe3, 0x3ffffe6, 0x7ffffe0,
    0x7ffffe1, 0x3ffffe7, 0x7ffffe2, 0xfffff2, 0x1fffe4, 0x1fffe5, 0x3ffffe8, 0x3ffffe9, 0xffffffd,
    0x7ffffe3, 0x7ffffe4, 0x7ffffe5, 0xfffec, 0xfffff3, 0xfffed, 0x1fffe6, 0x3fffe9, 0x1fffe7,
    0x1fffe8, 0x7ffff3, 0x3fffea, 0x3fffeb, 0x1ffffee, 0x1ffffef, 0xfffff4, 0xfffff5, 0x3ffffea,
    0x7ffff4, 0x3ffffeb, 0x7ffffe6, 0x3ffffec, 0x3ffffed, 0x7ffffe7, 0x7ffffe8, 0x7ffffe9, 0x7ffffea,
    0x7ffffeb, 0xffffffe, 0x7ffffec, 0x7ffffed, 0x7ffffee, 0x7ffffef, 0x7fffff0, 0x3ffffee, 0x3fffffff,
]
_HUFF_BITS = [
    13, 23, 28, 28, 28, 28, 28, 28, 28, 24, 30, 28, 28, 30, 28, 28,
    28, 28, 28, 28, 28, 28, 30, 28, 28, 28, 28, 28, 28, 28, 28, 28,
    6, 10, 10, 12, 13, 6, 8, 11, 10, 10, 8, 11, 8, 6, 6, 6,
    5, 5, 5, 6, 6, 6, 6, 6, 6, 6, 7, 8, 15, 6, 12, 10,
    13, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7,
    7, 7, 7, 7, 7, 7, 7, 7, 8, 7, 8, 13, 19, 13, 14, 6,
    15, 5, 6, 5, 6, 5, 6, 6, 6, 5, 7, 7, 6, 6, 6, 5,
    6, 7, 6, 5, 5, 6, 7, 7, 7, 7, 7, 15, 11, 14, 13, 28,
    20, 22, 20, 20, 22, 22, 22, 23, 22, 23, 23, 23, 23, 23, 24, 23,
    24, 24, 22, 23, 24, 23, 23, 23, 23, 21, 22, 23, 22, 23, 23, 24,
    22, 21, 20, 22, 22, 23, 23, 21, 23, 22, 22, 24, 21, 22, 23, 23,
    21, 21, 22, 21, 23, 22, 23, 23, 20, 22, 22, 22, 23, 22, 22, 23,
    26, 26, 20, 19, 22, 23, 22, 25, 26, 26, 26, 27, 27, 26, 24, 25,
    19, 21, 26, 27, 27, 26, 27, 24, 21, 21, 26, 26, 28, 27, 27, 27,
    20, 24, 20, 21, 22, 21, 21, 23, 22, 22, 25, 25, 24, 24, 26, 23,
    26, 27, 26, 26, 27, 27, 27, 27, 27, 28, 27, 27, 27, 27, 27, 26,
    30,
]

_AEAD = {
    0x1301: ("EVP_aes_128_gcm", hashlib.sha256, 16),
    0x1302: ("EVP_aes_256_gcm", hashlib.sha384, 32),
    0x1303: ("EVP_chacha20_poly1305", hashlib.sha256, 32),
}
_VERIFY_MD = {
    0x0401: "SHA256", 0x0501: "SHA384", 0x0601: "SHA512",
    0x0403: "SHA256", 0x0503: "SHA384", 0x0603: "SHA512",
    0x0804: "SHA256", 0x0805: "SHA384", 0x0806: "SHA512",
}
_PSS = {0x0804, 0x0805, 0x0806}
_PRINTED = set()
_PRINT_LOCK = threading.Lock()


class TlsError(requests.exceptions.ConnectionError):
    """握手或 HTTP/2 读失败。算连接错误，代理池可以换上游再试。"""


def is_grease(value: int) -> bool:
    return (value & 0x0F0F) == 0x0A0A and (value >> 8) == (value & 0xFF)


def ja4(ciphers: List[int], extensions: List[int], sigalgs: List[int], alpn: bytes, versions: List[int]) -> str:
    """按 FoxIO 的规则，从 ClientHello 里这几项算出 JA4。"""
    usable_versions = [item for item in versions if not is_grease(item)]
    version = {0x0304: "13", 0x0303: "12", 0x0302: "11", 0x0301: "10"}.get(max(usable_versions, default=0), "00")
    cipher_ids = [item for item in ciphers if not is_grease(item)]
    extension_ids = [item for item in extensions if not is_grease(item)]
    alpn_mark = _alpn_mark(alpn)
    head = f"t{version}d{len(cipher_ids):02d}{len(extension_ids):02d}{alpn_mark}"
    cipher_text = ",".join(f"{item:04x}" for item in sorted(cipher_ids))
    kept = sorted(item for item in extension_ids if item not in (0x0000, 0x0010))
    extension_text = ",".join(f"{item:04x}" for item in kept)
    if sigalgs:
        extension_text += "_" + ",".join(f"{item:04x}" for item in sigalgs)
    return f"{head}_{_ja4_hash(cipher_text)}_{_ja4_hash(extension_text)}"


class HelloSpec:
    """一套可以握手的 ClientHello。major 是这套指纹覆盖的系统大版本。"""

    def __init__(self, name, label, platform, majors, ciphers, sigalgs, groups, versions, extensions, grease, pad_to):
        self.name = name
        self.label = label
        self.platform = platform
        self.majors = majors
        self.ciphers = ciphers
        self.sigalgs = sigalgs
        self.groups = groups
        self.versions = versions
        self.extensions = extensions
        self.grease = grease
        self.pad_to = pad_to


_IOS_GROUPS = (0x001D, 0x0017, 0x0018, 0x0019)
_IOS_VERSIONS = (0x0304, 0x0303, 0x0302, 0x0301)
_IOS18_CIPHERS = (
    0x1301, 0x1302, 0x1303,
    0xC02C, 0xC02B, 0xCCA9, 0xC030, 0xC02F, 0xCCA8,
    0xC00A, 0xC009, 0xC014, 0xC013,
    0x009D, 0x009C, 0x0035, 0x002F,
    0xC008, 0xC012, 0x000A,
)
_IOS18_SIGS = (0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0805, 0x0501, 0x0806, 0x0601, 0x0201)
_IOS16_SIGS = (0x0403, 0x0804, 0x0401, 0x0503, 0x0203, 0x0805, 0x0805, 0x0501, 0x0806, 0x0601, 0x0201)
_IOS_EXT = (
    _GREASE_HEAD, 0x0000, 0x0017, 0xFF01, 0x000A, 0x000B, 0x0010, 0x0005, 0x000D,
    0x0012, 0x0033, 0x002D, 0x002B, 0x001B, _GREASE_TAIL, 0x0015,
)

_SPECS = (
    HelloSpec(
        "ios13", "iOS 13", "ios", (13,),
        (0x1301, 0x1302, 0x1303, 0xC02C, 0xC02B, 0xC024, 0xC023, 0xC00A, 0xC009, 0xCCA9,
         0xC030, 0xC02F, 0xC028, 0xC027, 0xC014, 0xC013, 0xCCA8,
         0x009D, 0x009C, 0x003D, 0x003C, 0x0035, 0x002F, 0xC008, 0xC012, 0x000A),
        _IOS16_SIGS, _IOS_GROUPS, _IOS_VERSIONS,
        (0xFF01, 0x0000, 0x0017, 0x000D, 0x0005, 0x0012, 0x0010, 0x000B, 0x0033, 0x002D, 0x002B, 0x000A, 0x0015),
        False, _PAD_512,
    ),
    HelloSpec(
        "ios14", "iOS 14–15", "ios", (14, 15),
        (0x1301, 0x1302, 0x1303, 0xC02C, 0xC02B, 0xCCA9, 0xC030, 0xC02F, 0xCCA8,
         0xC024, 0xC023, 0xC00A, 0xC009, 0xC028, 0xC027, 0xC014, 0xC013,
         0x009D, 0x009C, 0x003D, 0x003C, 0x0035, 0x002F, 0xC008, 0xC012, 0x000A),
        _IOS16_SIGS, _IOS_GROUPS, _IOS_VERSIONS,
        (_GREASE_HEAD, 0x0000, 0x0017, 0xFF01, 0x000A, 0x000B, 0x0010, 0x0005, 0x000D,
         0x0012, 0x0033, 0x002D, 0x002B, _GREASE_TAIL, 0x0015),
        True, _PAD_512,
    ),
    HelloSpec(
        "ios16", "iOS 16–17", "ios", (16, 17),
        _IOS18_CIPHERS, _IOS16_SIGS, _IOS_GROUPS, _IOS_VERSIONS, _IOS_EXT, True, _PAD_512,
    ),
    HelloSpec(
        "ios18", "iOS 18–19", "ios", (18, 19),
        _IOS18_CIPHERS, _IOS18_SIGS, _IOS_GROUPS, _IOS_VERSIONS, _IOS_EXT, True, _PAD_512,
    ),
    HelloSpec(
        # iOS 27 这次只抓到业务请求，没有单独的 ClientHello，先用 26 的套件和扩展。
        "ios26", "iOS 26–27", "ios", (26, 27),
        (0x1302, 0x1303, 0x1301, 0xC02C, 0xC02B, 0xCCA9, 0xC030, 0xC02F, 0xCCA8,
         0xC00A, 0xC009, 0xC014, 0xC013, 0x009D, 0x009C, 0x0035, 0x002F, 0xC008, 0xC012, 0x000A),
        _IOS16_SIGS, _IOS_GROUPS, (0x0304, 0x0303),
        (_GREASE_HEAD, 0x0000, 0x0017, 0xFF01, 0x000A, 0x000B, 0x0010, 0x0005, 0x000D,
         0x0012, 0x0033, 0x002D, 0x002B, 0x001B, _GREASE_TAIL),
        True, 0,
    ),
    HelloSpec(
        # 安卓 17 没有单独的 ClientHello。Conscrypt 默认套件和曲线仍是这一套。
        "android10", "Android 10–17", "android", tuple(range(10, 18)),
        (0x1301, 0x1302, 0x1303, 0xC02B, 0xC02C, 0xCCA9, 0xC02F, 0xC030, 0xCCA8,
         0xC013, 0xC014, 0x009C, 0x009D, 0x002F, 0x0035),
        (0x0403, 0x0804, 0x0401, 0x0503, 0x0805, 0x0501, 0x0806, 0x0601, 0x0201),
        (0x001D, 0x0017, 0x0018), (0x0304, 0x0303),
        (0x0000, 0x0017, 0xFF01, 0x000A, 0x000B, 0x0023, 0x0010, 0x0005, 0x000D,
         0x0033, 0x002D, 0x002B, 0x0015),
        False, _PAD_512,
    ),
)
_SPEC_BY_NAME = {item.name: item for item in _SPECS}


def supported_versions() -> str:
    ios = "、".join(item.label for item in _SPECS if item.platform == "ios")
    android = "、".join(item.label for item in _SPECS if item.platform == "android")
    return f"iOS：{ios}；Android：{android}"


def unsupported_systems() -> str:
    """当前不会组 ClientHello 的系统。"""
    return (
        "iOS 12 及更早（公开指纹是 TLS 1.2，当前只完成 TLS 1.3 握手）；"
        "iOS 20–25（没有这些系统版本）；"
        "iOS 28 及以上（还没有 ClientHello）；"
        "Android 9 及更早（旧 OkHttp 是 TLS 1.2）；"
        "Android 18 及以上（还没有 ClientHello）"
    )


def _unsupported_bucket(parsed: dict) -> str:
    major = parsed["major"]
    if major is None:
        return "系统版本没认出来"
    if parsed["platform"] == "ios" and major <= 12:
        return "iOS 12 及更早"
    if parsed["platform"] == "ios" and 20 <= major <= 25:
        return "iOS 20–25"
    if parsed["platform"] == "ios" and major >= 28:
        return "iOS 28 及以上"
    if parsed["platform"] == "android" and major <= 9:
        return "Android 9 及更早"
    if parsed["platform"] == "android" and major >= 18:
        return "Android 18 及以上"
    return f"{parsed['label']} {parsed['os_text']}"


def parse_jd_client(user_agent: str, os_version: str = "") -> Optional[dict]:
    """从 jdapp UA 里取出平台、系统大版本和 App 版本。"""
    parts = [item.strip() for item in (user_agent or "").split(";")]
    if len(parts) < 2 or parts[0].lower() != "jdapp":
        return None
    kind = parts[1].lower()
    app = parts[2] if len(parts) > 2 else ""
    if kind in ("iphone", "ios"):
        platform, label = "ios", "iPhone"
        found = re.search(r"iPhone OS (\d+)[_.](\d+)", user_agent or "")
        if found:
            major, os_text = int(found.group(1)), f"{found.group(1)}.{found.group(2)}"
        else:
            major, os_text = _major_of(os_version)
    elif kind == "android":
        platform, label = "android", "Android"
        found = re.search(r"Android (\d+)", user_agent or "")
        if found:
            major, os_text = int(found.group(1)), found.group(1)
        else:
            major, os_text = _major_of(os_version)
    else:
        return None
    return {"platform": platform, "label": label, "major": major, "os_text": os_text or "未知", "app": app or "未知"}


def spec_for(user_agent: str, os_version: str = "") -> Optional[HelloSpec]:
    parsed = parse_jd_client(user_agent, os_version)
    if not parsed or parsed["major"] is None:
        return None
    for item in _SPECS:
        if item.platform == parsed["platform"] and parsed["major"] in item.majors:
            return item
    return None


def unsupported_reason(user_agent: str, os_version: str = "") -> str:
    """对不上已适配的系统时，返回要打印的说明。对得上返回空字符串。"""
    parsed = parse_jd_client(user_agent, os_version)
    if parsed is None:
        return (
            "认不出是 iPhone 还是 android。适配需要 jdapp 开头的 UA，并且能看出系统版本。\n"
            f"不适配的系统：{unsupported_systems()}"
        )
    if spec_for(user_agent, os_version) is not None:
        return ""
    return (
        f"平台 {parsed['label']}，系统 {parsed['os_text']}，App {parsed['app']}\n"
        f"这个账号属于：{_unsupported_bucket(parsed)}\n"
        f"不适配的系统：{unsupported_systems()}\n"
        "要补上需要该系统的 ClientHello：套件顺序、扩展顺序、签名算法、supported_groups、supported_versions、ALPN。"
    )


def build_client_hello(host: str, public: bytes, spec: Optional[HelloSpec] = None, grease: Optional[Tuple[int, int, int, int]] = None) -> bytes:
    """按指定系统组 ClientHello。public 是本次握手的 x25519 公钥。"""
    if len(public) != 32:
        raise TlsError("x25519 公钥长度不对")
    spec = spec or _SPEC_BY_NAME["ios18"]
    picked = grease or (_pick_grease() if spec.grease else (0, 0, 0, 0))
    return _build(host, public, spec, picked)


def client_hello_ja4(spec: Optional[HelloSpec] = None, host: str = "api.m.jd.com") -> str:
    spec = spec or _SPEC_BY_NAME["ios18"]
    hello = build_client_hello(host, b"\x11" * 32, spec, (0x8A8A, 0x7A7A, 0x6A6A, 0xCACA))
    ciphers, extensions, sigalgs, alpn, versions = _inspect(hello)
    return ja4(ciphers, extensions, sigalgs, alpn, versions)


def request(method: str, url: str, **kwargs) -> requests.Response:
    """发 HTTPS。ClientHello 按 UA 里的系统版本选择，对不上就拒绝。"""
    parsed = urlsplit(url)
    if parsed.scheme != "https":
        raise TlsError("JA4 客户端只发 HTTPS")
    host = parsed.hostname or ""
    port = parsed.port or 443
    timeout = _timeout(kwargs.get("timeout"))
    headers = {str(key): str(value) for key, value in dict(kwargs.get("headers") or {}).items()}
    body = _body(kwargs.get("data"), kwargs.get("json"), headers)
    target = _with_params(url, kwargs.get("params"))
    path = urlsplit(target).path or "/"
    query = urlsplit(target).query
    if query:
        path = f"{path}?{query}"
    profile = _account_profile(headers)
    if profile is None:
        raise TlsError(f"账号 {_cookie_pin(headers) or '未知'} 没有设备信息，不是完整抓包")
    spec = spec_for(profile.user_agent, profile.os_version)
    if spec is None:
        if profile.missing() or parse_jd_client(profile.user_agent, profile.os_version) is None:
            missing = "、".join(profile.missing()) or "带系统版本的 jdapp UA"
            raise TlsError(f"账号 {profile.pt_pin} 没有完整的设备信息，不是完整抓包，缺少：{missing}")
        raise TlsError(unsupported_reason(profile.user_agent, profile.os_version).replace("\n", " "))
    _use_profile_ua(headers, profile.user_agent)
    _announce(spec)
    _current_host.host = host
    sock = _connect(host, port, kwargs.get("proxies"), timeout)
    try:
        sock.settimeout(timeout)
        public, shared_of = _x25519()
        hello = build_client_hello(host, public, spec)
        sock.sendall(_record(22, 0x0301, hello))
        server_hello, cipher, server_public, transcript = _read_server_hello(sock, [hello])
        traffic = _handshake_traffic(shared_of(server_public), cipher, transcript)
        _finish_handshake(sock, cipher, traffic, transcript)
        alpn = traffic["alpn"]
        if alpn == b"h2":
            status, resp_headers, payload = _http2(sock, cipher, traffic, method, host, path, headers, body)
        else:
            status, resp_headers, payload = _http1(sock, cipher, traffic, method, host, path, headers, body)
    finally:
        try:
            sock.close()
        except OSError:
            pass
    payload = _unwrap(payload, resp_headers)
    resp = requests.Response()
    resp.status_code = status
    resp.url = target
    resp.reason = "OK"
    resp._content = payload
    resp.headers = requests.structures.CaseInsensitiveDict(resp_headers)
    return resp


def _header(headers: Dict[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return ""


def _cookie_pin(headers: Dict[str, str]) -> str:
    matched = re.search(r"pt_pin=([^;\s]+)", _header(headers, "cookie"), flags=re.I)
    if not matched:
        return ""
    from urllib.parse import unquote
    return unquote(matched.group(1))


def _account_profile(headers: Dict[str, str]):
    """先找当前账号会话，没有再按 Cookie 里的 pt_pin 读缓存。"""
    try:
        from account_common import current_profile, load_profile
    except Exception:
        return None
    try:
        return current_profile()
    except RuntimeError:
        pin = _cookie_pin(headers)
        return load_profile(pin) if pin else None


def _use_profile_ua(headers: Dict[str, str], user_agent: str) -> None:
    for key in list(headers):
        if key.lower() == "user-agent":
            headers[key] = user_agent
            return
    headers["User-Agent"] = user_agent


def _major_of(text: str):
    matched = re.match(r"(\d+)", (text or "").strip())
    if not matched:
        return None, text or ""
    return int(matched.group(1)), matched.group(1) if "." not in text else text.strip()


def _announce(spec: HelloSpec) -> None:
    with _PRINT_LOCK:
        if spec.name in _PRINTED:
            return
        _PRINTED.add(spec.name)
        print(f"ClientHello {spec.label} JA4：{client_hello_ja4(spec)}")


def _pick_grease() -> Tuple[int, int, int, int]:
    values = list(_GREASE)
    picked = []
    for _ in range(4):
        item = values.pop(int.from_bytes(os.urandom(1), "big") % len(values))
        picked.append(item)
    return picked[0], picked[1], picked[2], picked[3]


def _ext_grease(cipher_grease: int, group_grease: int) -> int:
    for item in _GREASE:
        if item not in (cipher_grease, group_grease):
            return item
    return 0xDADA


def _build(host: str, public: bytes, spec: HelloSpec, grease: Tuple[int, int, int, int]) -> bytes:
    cipher_grease, group_grease, version_grease, tail_grease = grease
    if spec.grease:
        head_grease = _ext_grease(cipher_grease, group_grease)
        if head_grease == tail_grease:
            tail_grease = next(item for item in _GREASE if item not in (cipher_grease, group_grease, version_grease, head_grease))
    else:
        head_grease = tail_grease = 0
    name = host.encode("ascii")
    sni = len(b"\x00" + len(name).to_bytes(2, "big") + name).to_bytes(2, "big") + b"\x00" + len(name).to_bytes(2, "big") + name
    group_list = ((group_grease,) if spec.grease else ()) + spec.groups
    version_list = ((version_grease,) if spec.grease else ()) + spec.versions
    groups = b"".join(item.to_bytes(2, "big") for item in group_list)
    versions = b"".join(item.to_bytes(2, "big") for item in version_list)
    alpn = b"".join(bytes([len(item)]) + item for item in _ALPNS)
    sigs = b"".join(item.to_bytes(2, "big") for item in spec.sigalgs)
    shares = b""
    if spec.grease:
        shares += group_grease.to_bytes(2, "big") + (1).to_bytes(2, "big") + b"\x00"
    shares += (0x001D).to_bytes(2, "big") + len(public).to_bytes(2, "big") + public
    bodies = {
        0x0000: sni,
        0x0005: b"\x01\x00\x00\x00\x00",
        0x000A: len(groups).to_bytes(2, "big") + groups,
        0x000B: b"\x01\x00",
        0x000D: len(sigs).to_bytes(2, "big") + sigs,
        0x0010: len(alpn).to_bytes(2, "big") + alpn,
        0x001B: b"\x02\x00\x01",
        0x002B: bytes([len(versions)]) + versions,
        0x002D: b"\x01\x01",
        0x0033: len(shares).to_bytes(2, "big") + shares,
        0xFF01: b"\x00",
    }
    extensions = []
    for code in spec.extensions:
        if code == _GREASE_HEAD:
            extensions.append(_ext(head_grease, b""))
        elif code == _GREASE_TAIL:
            extensions.append(_ext(tail_grease, b"\x00"))
        elif code == 0x0015:
            extensions.append(None)
        else:
            extensions.append(_ext(code, bodies.get(code, b"")))
    ciphers = b"".join(item.to_bytes(2, "big") for item in (((cipher_grease,) if spec.grease else ()) + spec.ciphers))
    body_head = b"".join((
        b"\x03\x03",
        os.urandom(32),
        bytes([32]),
        os.urandom(32),
        len(ciphers).to_bytes(2, "big"),
        ciphers,
        b"\x01\x00",
    ))
    if spec.pad_to:
        bare = b"".join(item for item in extensions if item is not None)
        pad = spec.pad_to - (4 + len(body_head) + 2 + len(bare) + 4)
        if pad < 0:
            pad = 0
        extensions = [_ext(0x0015, b"\x00" * pad) if item is None else item for item in extensions]
    ext_bytes = b"".join(extensions)
    body = body_head + len(ext_bytes).to_bytes(2, "big") + ext_bytes
    return b"\x01" + len(body).to_bytes(3, "big") + body


def _ext(code: int, data: bytes) -> bytes:
    return code.to_bytes(2, "big") + len(data).to_bytes(2, "big") + data


def _inspect(hello: bytes):
    # hello = type + len3 + body
    body = hello[4:]
    pos = 34 + 1 + body[34]
    cipher_len = int.from_bytes(body[pos:pos + 2], "big")
    pos += 2
    ciphers = [int.from_bytes(body[pos + i:pos + i + 2], "big") for i in range(0, cipher_len, 2)]
    pos += cipher_len + 1 + body[pos + cipher_len]
    ext_len = int.from_bytes(body[pos:pos + 2], "big")
    pos += 2
    end = pos + ext_len
    extensions = []
    sigalgs: List[int] = []
    alpn = b""
    versions: List[int] = []
    while pos + 4 <= end:
        code = int.from_bytes(body[pos:pos + 2], "big")
        size = int.from_bytes(body[pos + 2:pos + 4], "big")
        data = body[pos + 4:pos + 4 + size]
        extensions.append(code)
        if code == 0x000D and len(data) >= 2:
            count = int.from_bytes(data[:2], "big")
            sigalgs = [int.from_bytes(data[2 + i:4 + i], "big") for i in range(0, count, 2)]
        elif code == 0x0010 and len(data) >= 3:
            alpn = data[3:3 + data[2]]
        elif code == 0x002B and data:
            raw = data[1:1 + data[0]]
            versions = [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)]
        pos += 4 + size
    return ciphers, extensions, sigalgs, alpn, versions


def _ja4_hash(text: str) -> str:
    if not text:
        return "000000000000"
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:12]


def _alpn_mark(alpn: bytes) -> str:
    if not alpn:
        return "00"
    def piece(value: int) -> str:
        if 48 <= value <= 57 or 65 <= value <= 90 or 97 <= value <= 122:
            return chr(value)
        return f"{value:02x}"[0]
    return piece(alpn[0]) + piece(alpn[-1])


def _record(content_type: int, version: int, payload: bytes) -> bytes:
    return bytes([content_type]) + version.to_bytes(2, "big") + len(payload).to_bytes(2, "big") + payload


def _timeout(value) -> float:
    if value is None:
        return 20
    if isinstance(value, tuple):
        return float(value[-1] or 20)
    return float(value)


def _body(data, json_body, headers: Dict[str, str]) -> bytes:
    if json_body is not None:
        import json
        if not any(key.lower() == "content-type" for key in headers):
            headers["Content-Type"] = "application/json"
        return json.dumps(json_body, separators=(",", ":")).encode("utf-8")
    if data is None:
        return b""
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return data.encode("utf-8")
    if not any(key.lower() == "content-type" for key in headers):
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    return urlencode(data, doseq=True).encode("utf-8")


def _with_params(url: str, params) -> str:
    if not params:
        return url
    parts = urlsplit(url)
    extra = urlencode(params, doseq=True)
    query = parts.query + ("&" if parts.query and extra else "") + extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _connect(host: str, port: int, proxies, timeout: float) -> socket.socket:
    proxy = ""
    if isinstance(proxies, dict):
        proxy = str(proxies.get("https") or proxies.get("http") or "")
    if not proxy:
        return socket.create_connection((host, port), timeout=timeout)
    proxy_parts = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    sock = socket.create_connection((proxy_parts.hostname, proxy_parts.port or 80), timeout=timeout)
    sock.settimeout(timeout)
    sock.sendall(
        f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\nProxy-Connection: keep-alive\r\n\r\n".encode()
    )
    reply = b""
    while b"\r\n\r\n" not in reply:
        chunk = sock.recv(4096)
        if not chunk:
            break
        reply += chunk
        if len(reply) > 65536:
            break
    status = reply.split(b"\r\n", 1)[0]
    if b" 200 " not in status:
        raise TlsError(f"代理 CONNECT 失败：{status.decode('latin1', 'replace')}")
    return sock


# 握手和证书校验会用到的符号。宏和旧名字在 _compat 里先对上。
_CRYPTO_SYMBOLS = (
    "EVP_PKEY_CTX_new", "EVP_PKEY_new_raw_public_key",
    "EVP_aes_128_gcm", "EVP_aes_256_gcm", "EVP_chacha20_poly1305",
    "EVP_CIPHER_CTX_new", "EVP_CIPHER_CTX_free", "EVP_CIPHER_CTX_ctrl",
    "d2i_X509", "X509_free", "X509_get_pubkey", "X509_check_host", "X509_STORE_add_cert",
    "X509_STORE_CTX_new", "X509_STORE_CTX_free", "X509_STORE_CTX_init",
    "X509_STORE_CTX_get_error", "X509_verify_cert", "X509_verify_cert_error_string",
    "EVP_MD_CTX_new", "EVP_MD_CTX_free", "EVP_get_digestbyname",
    "EVP_DigestVerifyInit", "EVP_DigestVerifyUpdate", "EVP_DigestVerifyFinal",
    "EVP_EncryptInit_ex", "EVP_EncryptUpdate", "EVP_EncryptFinal_ex",
    "EVP_DecryptInit_ex", "EVP_DecryptUpdate", "EVP_DecryptFinal_ex",
    "EVP_PKEY_get_raw_public_key", "EVP_PKEY_derive", "EVP_PKEY_derive_init",
    "EVP_PKEY_derive_set_peer", "EVP_PKEY_keygen_init",
    "EVP_PKEY_CTX_free", "EVP_PKEY_free",
    "EVP_PKEY_CTX_set_rsa_padding", "EVP_PKEY_CTX_set_rsa_pss_saltlen",
    "EVP_PKEY_CTX_set_rsa_mgf1_md",
    "OPENSSL_sk_new_null", "OPENSSL_sk_push", "OPENSSL_sk_free",
    "OBJ_txt2nid", "ERR_error_string_n", "ERR_get_error", "ERR_clear_error",
)
_SSL_SYMBOLS = (
    "SSL_CTX_new", "SSL_CTX_free", "TLS_client_method",
    "SSL_CTX_get_cert_store", "SSL_CTX_set_default_verify_paths",
)


class _Crypto:
    def __init__(self):
        crypto_path, ssl_path = _libraries()
        self.crypto = CDLL(crypto_path)
        self.ssl = CDLL(ssl_path)
        self._trust_ctx = None
        self._bind()

    def _bind(self):
        c = self.crypto
        self._compat(c)
        self._rsa_ctrl(c)
        self._audit(c, _CRYPTO_SYMBOLS, "libcrypto")
        if not hasattr(c, "EVP_PKEY_CTX_new_from_name") and not hasattr(c, "EVP_PKEY_CTX_new_id"):
            raise TlsError("加密库缺少符号：EVP_PKEY_CTX_new_id")
        if not hasattr(c, "EVP_PKEY_generate") and not hasattr(c, "EVP_PKEY_keygen"):
            raise TlsError("加密库缺少符号：EVP_PKEY_keygen")
        for name in (
            "EVP_PKEY_CTX_new_from_name", "EVP_PKEY_CTX_new_id", "EVP_PKEY_CTX_new",
            "EVP_PKEY_new_raw_public_key", "EVP_aes_128_gcm", "EVP_aes_256_gcm",
            "EVP_chacha20_poly1305", "EVP_CIPHER_CTX_new", "X509_new", "d2i_X509",
            "X509_get_pubkey", "EVP_MD_CTX_new", "EVP_get_digestbyname",
            "X509_STORE_CTX_new", "SSL_CTX_get_cert_store",
        ):
            self._rest(c, name)
        s = self.ssl
        self._audit(s, _SSL_SYMBOLS, "libssl")
        for name in ("SSL_CTX_new", "TLS_client_method", "SSL_CTX_get_cert_store"):
            self._rest(s, name)
        c.EVP_PKEY_get_raw_public_key.argtypes = [c_void_p, c_void_p, POINTER(c_size_t)]
        c.EVP_PKEY_derive.argtypes = [c_void_p, c_void_p, POINTER(c_size_t)]
        c.d2i_X509.argtypes = [c_void_p, POINTER(POINTER(c_ubyte)), c_long]
        c.X509_check_host.argtypes = [c_void_p, c_char_p, c_size_t, c_int, c_void_p]
        c.X509_STORE_CTX_init.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p]
        c.EVP_DigestVerifyInit.argtypes = [c_void_p, POINTER(c_void_p), c_void_p, c_void_p, c_void_p]
        self._args(c.EVP_DigestVerifyUpdate, [c_void_p, c_void_p, c_size_t])
        c.EVP_DigestVerifyFinal.argtypes = [c_void_p, c_void_p, c_size_t]
        c.EVP_EncryptInit_ex.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p, c_void_p]
        c.EVP_EncryptUpdate.argtypes = [c_void_p, c_void_p, POINTER(c_int), c_void_p, c_int]
        c.EVP_EncryptFinal_ex.argtypes = [c_void_p, c_void_p, POINTER(c_int)]
        c.EVP_DecryptInit_ex.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p, c_void_p]
        c.EVP_DecryptUpdate.argtypes = [c_void_p, c_void_p, POINTER(c_int), c_void_p, c_int]
        c.EVP_DecryptFinal_ex.argtypes = [c_void_p, c_void_p, POINTER(c_int)]
        c.EVP_CIPHER_CTX_ctrl.argtypes = [c_void_p, c_int, c_int, c_void_p]
        c.ERR_error_string_n.argtypes = [c_long, c_char_p, c_size_t]
        self._pointers(c, s)

    def _pointers(self, c, s) -> None:
        """64 位上不声明参数类型的话，指针会被截成 32 位。"""
        void = [c_void_p]
        for name in (
            "EVP_PKEY_CTX_free", "EVP_PKEY_free", "EVP_PKEY_keygen_init", "EVP_PKEY_derive_init",
            "EVP_CIPHER_CTX_free", "X509_free", "X509_STORE_CTX_free", "EVP_MD_CTX_free",
            "OPENSSL_sk_free", "X509_verify_cert",
        ):
            getattr(c, name).argtypes = void
        c.EVP_PKEY_derive_set_peer.argtypes = [c_void_p, c_void_p]
        c.EVP_PKEY_CTX_new.argtypes = [c_void_p, c_void_p]
        if hasattr(c, "EVP_PKEY_CTX_new_from_name"):
            c.EVP_PKEY_CTX_new_from_name.argtypes = [c_void_p, c_char_p, c_char_p]
        if hasattr(c, "EVP_PKEY_CTX_new_id"):
            c.EVP_PKEY_CTX_new_id.argtypes = [c_int, c_void_p]
        c.OBJ_txt2nid.argtypes = [c_char_p]
        c.EVP_PKEY_new_raw_public_key.argtypes = [c_int, c_void_p, POINTER(c_ubyte), c_size_t]
        c.OPENSSL_sk_new_null.argtypes = []
        c.OPENSSL_sk_new_null.restype = c_void_p
        c.OPENSSL_sk_push.argtypes = [c_void_p, c_void_p]
        c.X509_STORE_add_cert.argtypes = [c_void_p, c_void_p]
        c.X509_get_pubkey.argtypes = [c_void_p]
        c.EVP_get_digestbyname.argtypes = [c_char_p]
        c.X509_STORE_CTX_get_error.argtypes = void
        c.X509_verify_cert_error_string.argtypes = [c_long]
        c.X509_verify_cert_error_string.restype = c_void_p
        self._args(c.EVP_PKEY_CTX_set_rsa_padding, [c_void_p, c_int])
        self._args(c.EVP_PKEY_CTX_set_rsa_pss_saltlen, [c_void_p, c_int])
        self._args(c.EVP_PKEY_CTX_set_rsa_mgf1_md, [c_void_p, c_void_p])
        c.ERR_get_error.restype = c_long
        generate = getattr(c, "EVP_PKEY_generate", None) or c.EVP_PKEY_keygen
        generate.argtypes = [c_void_p, POINTER(c_void_p)]
        s.SSL_CTX_new.argtypes = [c_void_p]
        s.TLS_client_method.argtypes = []
        s.SSL_CTX_free.argtypes = void
        s.SSL_CTX_get_cert_store.argtypes = void
        s.SSL_CTX_set_default_verify_paths.argtypes = void
        if hasattr(s, "SSL_CTX_load_verify_store"):
            s.SSL_CTX_load_verify_store.argtypes = [c_void_p, c_char_p]

    def _compat(self, crypto) -> None:
        # 这些名字在部分版本里只是头文件宏，库只导出右边的函数。
        if not hasattr(crypto, "EVP_DigestVerifyUpdate") and hasattr(crypto, "EVP_DigestUpdate"):
            crypto.EVP_DigestVerifyUpdate = crypto.EVP_DigestUpdate
        for modern, legacy in (
            ("OPENSSL_sk_new_null", "sk_new_null"),
            ("OPENSSL_sk_push", "sk_push"),
            ("OPENSSL_sk_free", "sk_free"),
        ):
            if not hasattr(crypto, modern) and hasattr(crypto, legacy):
                setattr(crypto, modern, getattr(crypto, legacy))

    def _audit(self, lib, names, label: str) -> None:
        missing = [name for name in names if not hasattr(lib, name)]
        if missing:
            raise TlsError("加密库 %s 缺少符号：%s" % (label, "、".join(missing)))

    def _rest(self, lib, name: str) -> None:
        if hasattr(lib, name):
            getattr(lib, name).restype = c_void_p

    def _args(self, func, types) -> None:
        if hasattr(func, "argtypes"):
            func.argtypes = types

    def _rsa_ctrl(self, crypto) -> None:
        # 这三个在 OpenSSL 3 里展开成 EVP_PKEY_CTX_ctrl，库里没有单独符号。
        missing = [name for name in (
            "EVP_PKEY_CTX_set_rsa_padding",
            "EVP_PKEY_CTX_set_rsa_pss_saltlen",
            "EVP_PKEY_CTX_set_rsa_mgf1_md",
        ) if not hasattr(crypto, name)]
        if not missing:
            return
        ctrl = crypto.EVP_PKEY_CTX_ctrl
        ctrl.argtypes = [c_void_p, c_int, c_int, c_int, c_int, c_void_p]
        ctrl.restype = c_int
        # 密钥类型和操作都传 -1。写死 RSA 或 RSA-PSS 时，另一类证书会直接返回 -1。
        if "EVP_PKEY_CTX_set_rsa_padding" in missing:
            crypto.EVP_PKEY_CTX_set_rsa_padding = lambda ctx, pad: ctrl(ctx, -1, -1, 0x1001, pad, None)
        if "EVP_PKEY_CTX_set_rsa_pss_saltlen" in missing:
            crypto.EVP_PKEY_CTX_set_rsa_pss_saltlen = lambda ctx, length: ctrl(ctx, -1, -1, 0x1002, length, None)
        if "EVP_PKEY_CTX_set_rsa_mgf1_md" in missing:
            crypto.EVP_PKEY_CTX_set_rsa_mgf1_md = lambda ctx, md: ctrl(ctx, -1, -1, 0x1005, 0, md)

    def x25519(self) -> Tuple[bytes, object]:
        c = self.crypto
        # new_from_name 是 OpenSSL 3 才有的。1.1 和 LibreSSL 用曲线编号 1034。
        if hasattr(c, "EVP_PKEY_CTX_new_from_name"):
            ctx = c.EVP_PKEY_CTX_new_from_name(None, b"X25519", None)
        else:
            ctx = c.EVP_PKEY_CTX_new_id(1034, None)
        if not ctx or c.EVP_PKEY_keygen_init(ctx) != 1:
            raise TlsError(self.reason("生成 x25519 失败"))
        key = c_void_p()
        generate = getattr(c, "EVP_PKEY_generate", None) or c.EVP_PKEY_keygen
        if generate(ctx, byref(key)) != 1:
            raise TlsError(self.reason("生成 x25519 失败"))
        length = c_size_t(32)
        raw = create_string_buffer(32)
        if c.EVP_PKEY_get_raw_public_key(key, raw, byref(length)) != 1:
            raise TlsError(self.reason("导出 x25519 公钥失败"))
        c.EVP_PKEY_CTX_free(ctx)

        def shared(peer: bytes) -> bytes:
            nid = c.OBJ_txt2nid(b"X25519")
            peer_buf = (c_ubyte * 32).from_buffer_copy(peer)
            peer_key = c.EVP_PKEY_new_raw_public_key(nid, None, peer_buf, 32)
            derive = c.EVP_PKEY_CTX_new(key, None)
            if c.EVP_PKEY_derive_init(derive) != 1 or c.EVP_PKEY_derive_set_peer(derive, peer_key) != 1:
                raise TlsError(self.reason("x25519 协商失败"))
            size = c_size_t(0)
            c.EVP_PKEY_derive(derive, None, byref(size))
            out = create_string_buffer(size.value)
            if c.EVP_PKEY_derive(derive, out, byref(size)) != 1:
                raise TlsError(self.reason("x25519 协商失败"))
            c.EVP_PKEY_CTX_free(derive)
            c.EVP_PKEY_free(peer_key)
            return out.raw[:size.value]

        return raw.raw[:32], shared

    def seal(self, name: str, key: bytes, nonce: bytes, aad: bytes, plain: bytes) -> bytes:
        return self._aead(True, name, key, nonce, aad, plain, b"")

    def open(self, name: str, key: bytes, nonce: bytes, aad: bytes, blob: bytes) -> bytes:
        if len(blob) < 16:
            raise TlsError("TLS 记录太短")
        return self._aead(False, name, key, nonce, aad, blob[:-16], blob[-16:])

    def _aead(self, encrypt: bool, name: str, key: bytes, nonce: bytes, aad: bytes, data: bytes, tag: bytes) -> bytes:
        c = self.crypto
        ctx = c.EVP_CIPHER_CTX_new()
        cipher = getattr(c, name)()
        init = c.EVP_EncryptInit_ex if encrypt else c.EVP_DecryptInit_ex
        update = c.EVP_EncryptUpdate if encrypt else c.EVP_DecryptUpdate
        final = c.EVP_EncryptFinal_ex if encrypt else c.EVP_DecryptFinal_ex
        if init(ctx, cipher, None, None, None) != 1:
            raise TlsError(self.reason("初始化 AEAD 失败"))
        c.EVP_CIPHER_CTX_ctrl(ctx, 0x9, 12, None)
        key_buf = (c_ubyte * len(key)).from_buffer_copy(key)
        nonce_buf = (c_ubyte * len(nonce)).from_buffer_copy(nonce)
        if init(ctx, None, None, key_buf, nonce_buf) != 1:
            raise TlsError(self.reason("初始化 AEAD 失败"))
        if not encrypt:
            tag_buf = (c_ubyte * 16).from_buffer_copy(tag)
            c.EVP_CIPHER_CTX_ctrl(ctx, 0x11, 16, tag_buf)
        ignored = c_int()
        if aad:
            aad_buf = (c_ubyte * len(aad)).from_buffer_copy(aad)
            update(ctx, None, byref(ignored), aad_buf, len(aad))
        out = create_string_buffer(max(len(data), 1) + 32)
        produced = c_int()
        data_buf = (c_ubyte * max(len(data), 1)).from_buffer_copy(data or b"\x00")
        if update(ctx, out, byref(produced), data_buf, len(data)) != 1:
            raise TlsError(self.reason("AEAD 失败"))
        extra_buf = create_string_buffer(32)
        extra = c_int()
        if final(ctx, extra_buf, byref(extra)) != 1:
            raise TlsError(self.reason("AEAD 校验失败"))
        result = out.raw[:produced.value] + extra_buf.raw[:extra.value]
        if encrypt:
            got = create_string_buffer(16)
            c.EVP_CIPHER_CTX_ctrl(ctx, 0x10, 16, got)
            result += got.raw
        c.EVP_CIPHER_CTX_free(ctx)
        return result

    def verify_chain(self, ders: List[bytes], host: str) -> None:
        c = self.crypto
        s = self.ssl
        ctx = self._trust()
        store = s.SSL_CTX_get_cert_store(ctx)
        certs = [self._x509(item) for item in ders]
        stack = c.OPENSSL_sk_new_null()
        for item in certs[1:]:
            c.OPENSSL_sk_push(stack, item)
        sctx = c.X509_STORE_CTX_new()
        if c.X509_STORE_CTX_init(sctx, store, certs[0], stack) != 1 or c.X509_verify_cert(sctx) != 1:
            code = c.X509_STORE_CTX_get_error(sctx)
            text = c.X509_verify_cert_error_string(code)
            message = cast(text, c_char_p).value.decode() if text else str(code)
            raise TlsError(f"证书校验失败：{message}")
        host_buf = host.encode("ascii")
        if c.X509_check_host(certs[0], host_buf, len(host_buf), 0, None) != 1:
            raise TlsError(f"证书主机名不匹配：{host}")
        c.X509_STORE_CTX_free(sctx)
        c.OPENSSL_sk_free(stack)
        for item in certs:
            c.X509_free(item)

    def _trust(self):
        if self._trust_ctx:
            return self._trust_ctx
        s = self.ssl
        ctx = s.SSL_CTX_new(s.TLS_client_method())
        if hasattr(s, "SSL_CTX_load_verify_store"):
            s.SSL_CTX_load_verify_store(ctx, b"org.openssl.winstore://")
        s.SSL_CTX_set_default_verify_paths(ctx)
        self._load_windows_roots(s.SSL_CTX_get_cert_store(ctx))
        self.crypto.ERR_clear_error()
        self._trust_ctx = ctx
        return ctx

    def _load_windows_roots(self, store) -> None:
        if sys.platform != "win32":
            return
        crypt32 = ctypes.WinDLL("crypt32")
        crypt32.CertOpenSystemStoreW.argtypes = [c_void_p, ctypes.c_wchar_p]
        crypt32.CertOpenSystemStoreW.restype = c_void_p
        crypt32.CertEnumCertificatesInStore.argtypes = [c_void_p, c_void_p]
        crypt32.CertEnumCertificatesInStore.restype = c_void_p
        crypt32.CertCloseStore.argtypes = [c_void_p, ctypes.c_ulong]
        context = type("Cert", (ctypes.Structure,), {"_fields_": [
            ("dwCertEncodingType", ctypes.c_ulong),
            ("pbCertEncoded", POINTER(c_ubyte)),
            ("cbCertEncoded", ctypes.c_ulong),
            ("pCertInfo", c_void_p),
            ("hCertStore", c_void_p),
        ]})
        for name in ("ROOT", "CA"):
            handle = crypt32.CertOpenSystemStoreW(None, name)
            if not handle:
                continue
            current = None
            while True:
                current = crypt32.CertEnumCertificatesInStore(handle, current)
                if not current:
                    break
                info = ctypes.cast(current, POINTER(context)).contents
                der = bytes(info.pbCertEncoded[:info.cbCertEncoded])
                cert = self._x509(der)
                self.crypto.X509_STORE_add_cert(store, cert)
                self.crypto.X509_free(cert)
            crypt32.CertCloseStore(handle, 0)

    def verify_signature(self, leaf: bytes, algorithm: int, signature: bytes, message: bytes) -> None:
        if algorithm not in _VERIFY_MD:
            raise TlsError(f"不认识的证书签名算法 {algorithm:#06x}")
        c = self.crypto
        cert = self._x509(leaf)
        key = c.X509_get_pubkey(cert)
        md = c.EVP_get_digestbyname(_VERIFY_MD[algorithm].encode())
        mctx = c.EVP_MD_CTX_new()
        pctx = c_void_p()
        if c.EVP_DigestVerifyInit(mctx, byref(pctx), md, None, key) != 1:
            raise TlsError(self.reason("证书签名初始化失败"))
        if algorithm in _PSS:
            padding = c.EVP_PKEY_CTX_set_rsa_padding(pctx, 6)
            salt = c.EVP_PKEY_CTX_set_rsa_pss_saltlen(pctx, -1)
            mgf = c.EVP_PKEY_CTX_set_rsa_mgf1_md(pctx, md)
            if padding != 1 or salt != 1 or mgf != 1:
                raise TlsError(self.reason("设置 RSA-PSS 失败（padding=%s salt=%s mgf=%s）" % (padding, salt, mgf)))
        msg = (c_ubyte * len(message)).from_buffer_copy(message)
        sig = (c_ubyte * len(signature)).from_buffer_copy(signature)
        c.EVP_DigestVerifyUpdate(mctx, msg, len(message))
        if c.EVP_DigestVerifyFinal(mctx, sig, len(signature)) != 1:
            raise TlsError(self.reason("服务器证书签名对不上"))
        c.EVP_MD_CTX_free(mctx)
        c.EVP_PKEY_free(key)
        c.X509_free(cert)

    def _x509(self, der: bytes):
        buf = (c_ubyte * len(der)).from_buffer_copy(der)
        ptr = cast(buf, POINTER(c_ubyte))
        holder = pointer(ptr)
        cert = self.crypto.d2i_X509(None, holder, len(der))
        if not cert:
            raise TlsError(self.reason("证书解析失败"))
        return cert

    def reason(self, prefix: str) -> str:
        code = self.crypto.ERR_get_error()
        if not code:
            return prefix
        text = create_string_buffer(256)
        self.crypto.ERR_error_string_n(code, text, 256)
        return f"{prefix}：{text.value.decode('latin1', 'replace')}"


_CRYPTO: Optional[_Crypto] = None
_CRYPTO_LOCK = threading.Lock()


def _openssl() -> _Crypto:
    global _CRYPTO
    with _CRYPTO_LOCK:
        if _CRYPTO is None:
            _CRYPTO = _Crypto()
        return _CRYPTO


def _try_pair(crypto: str, ssl_lib: str) -> bool:
    # libssl 依赖 libcrypto，先加载 crypto。动态链接器能在 /lib 找到青龙的库。
    try:
        CDLL(crypto)
        CDLL(ssl_lib)
    except OSError:
        return False
    return True


def _libraries() -> Tuple[str, str]:
    for crypto, ssl_lib in (
        ("libcrypto_python.so", "libssl_python.so"),
        ("libcrypto.so.3", "libssl.so.3"),
        ("libcrypto.so", "libssl.so"),
        ("libcrypto-3.dll", "libssl-3.dll"),
        ("libcrypto.dll", "libssl.dll"),
    ):
        if _try_pair(crypto, ssl_lib):
            return crypto, ssl_lib
    import pathlib
    roots = []
    for item in (
        sys.base_prefix, sys.prefix,
        "/lib", "/usr/lib", "/lib64", "/usr/lib64",
    ):
        roots.append(pathlib.Path(item))
    for env_name in ("LD_LIBRARY_PATH", "PATH"):
        for item in os.environ.get(env_name, "").split(os.pathsep):
            if item:
                roots.append(pathlib.Path(item))
    found = {}
    seen = set()
    for root in roots:
        key = str(root)
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        for path in _library_files(root):
            name = path.name.lower()
            if name.startswith("libcrypto-3") or name.startswith("libcrypto.so"):
                found.setdefault("crypto", str(path))
            if name.startswith("libssl-3") or name.startswith("libssl.so"):
                found.setdefault("ssl", str(path))
        if "crypto" in found and "ssl" in found:
            break
    if "crypto" not in found or "ssl" not in found:
        import ctypes.util
        found.setdefault("crypto", ctypes.util.find_library("crypto") or "")
        found.setdefault("ssl", ctypes.util.find_library("ssl") or "")
    if not found.get("crypto") or not found.get("ssl"):
        raise TlsError("找不到 OpenSSL 的 libcrypto 和 libssl。青龙容器执行：apk add --no-cache libssl3")
    return found["crypto"], found["ssl"]


def _library_files(root):
    # 只看几层，避免把整个 /usr 扫一遍。
    base = str(root)
    for dirpath, dirnames, filenames in os.walk(base):
        rel = os.path.relpath(dirpath, base)
        level = 0 if rel == os.curdir else rel.count(os.sep) + 1
        if level >= 3:
            dirnames.clear()
        for name in filenames:
            low = name.lower()
            if low.startswith("libcrypto") or low.startswith("libssl"):
                yield root / os.path.relpath(os.path.join(dirpath, name), base)


def _x25519():
    return _openssl().x25519()


def _read_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise TlsError("连接被对端关掉")
        data += chunk
    return data


def _read_server_hello(sock: socket.socket, transcript: List[bytes]):
    messages = b""
    server_hello = b""
    while True:
        content, payload = _read_plain_record(sock)
        if content == 20:
            continue
        if content != 22:
            raise TlsError(f"等 ServerHello 时收到记录类型 {content}")
        messages += payload
        while len(messages) >= 4:
            size = int.from_bytes(messages[1:4], "big")
            if len(messages) < 4 + size:
                break
            message = messages[:4 + size]
            messages = messages[4 + size:]
            if message[0] != 2:
                raise TlsError(f"等 ServerHello 时收到握手类型 {message[0]}")
            server_hello = message
            break
        if server_hello:
            break
    cipher, public = _parse_server_hello(server_hello)
    transcript.append(server_hello)
    return server_hello, cipher, public, transcript


def _read_plain_record(sock: socket.socket) -> Tuple[int, bytes]:
    header = _read_exact(sock, 5)
    size = int.from_bytes(header[3:5], "big")
    return header[0], _read_exact(sock, size)


def _parse_server_hello(message: bytes) -> Tuple[int, bytes]:
    body = message[4:]
    pos = 34
    session = body[pos]
    pos += 1 + session
    cipher = int.from_bytes(body[pos:pos + 2], "big")
    pos += 3
    ext_len = int.from_bytes(body[pos:pos + 2], "big")
    pos += 2
    end = pos + ext_len
    public = b""
    while pos + 4 <= end:
        code = int.from_bytes(body[pos:pos + 2], "big")
        size = int.from_bytes(body[pos + 2:pos + 4], "big")
        data = body[pos + 4:pos + 4 + size]
        if code == 0x0033 and len(data) >= 4:
            key_len = int.from_bytes(data[2:4], "big")
            public = data[4:4 + key_len]
        pos += 4 + size
    if cipher not in _AEAD or len(public) != 32:
        raise TlsError(f"服务器选了不支持的套件 {cipher:#06x}")
    return cipher, public


def _hkdf_extract(salt: bytes, ikm: bytes, hashmod) -> bytes:
    return hmac.new(salt, ikm, hashmod).digest()


def _hkdf_expand(prk: bytes, info: bytes, length: int, hashmod) -> bytes:
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashmod).digest()
        out += block
        counter += 1
    return out[:length]


def _expand_label(secret: bytes, label: str, context: bytes, length: int, hashmod) -> bytes:
    full = b"tls13 " + label.encode()
    info = length.to_bytes(2, "big") + bytes([len(full)]) + full + bytes([len(context)]) + context
    return _hkdf_expand(secret, info, length, hashmod)


def _derive(secret: bytes, label: str, messages: List[bytes], hashmod) -> bytes:
    digest = hashmod(b"".join(messages)).digest()
    return _expand_label(secret, label, digest, hashmod().digest_size, hashmod)


def _traffic_keys(secret: bytes, key_len: int, hashmod) -> Tuple[bytes, bytes]:
    return (
        _expand_label(secret, "key", b"", key_len, hashmod),
        _expand_label(secret, "iv", b"", 12, hashmod),
    )


def _handshake_traffic(shared: bytes, cipher: int, transcript: List[bytes]) -> dict:
    name, hashmod, key_len = _AEAD[cipher]
    size = hashmod().digest_size
    early = _hkdf_extract(b"\x00" * size, b"\x00" * size, hashmod)
    derived = _derive(early, "derived", [], hashmod)
    handshake = _hkdf_extract(derived, shared, hashmod)
    client = _derive(handshake, "c hs traffic", transcript, hashmod)
    server = _derive(handshake, "s hs traffic", transcript, hashmod)
    client_key, client_iv = _traffic_keys(client, key_len, hashmod)
    server_key, server_iv = _traffic_keys(server, key_len, hashmod)
    return {
        "name": name,
        "hash": hashmod,
        "key_len": key_len,
        "handshake_secret": handshake,
        "client_secret": client,
        "server_secret": server,
        "client_key": client_key,
        "client_iv": client_iv,
        "server_key": server_key,
        "server_iv": server_iv,
        "client_seq": 0,
        "server_seq": 0,
        "alpn": b"http/1.1",
    }


def _nonce(iv: bytes, seq: int) -> bytes:
    raw = seq.to_bytes(12, "big")
    return bytes(left ^ right for left, right in zip(iv, raw))


def _decrypt_record(sock: socket.socket, traffic: dict) -> Tuple[int, bytes]:
    content, payload = _read_plain_record(sock)
    if content == 20:
        return 20, payload
    if content != 23:
        raise TlsError(f"加密记录类型不对：{content}")
    aad = bytes([23, 3, 3]) + len(payload).to_bytes(2, "big")
    plain = _openssl().open(
        traffic["name"], traffic["server_key"], _nonce(traffic["server_iv"], traffic["server_seq"]), aad, payload
    )
    traffic["server_seq"] += 1
    inner = plain.rstrip(b"\x00")
    if not inner:
        raise TlsError("空的 TLS 明文")
    return inner[-1], inner[:-1]


def _encrypt_record(sock: socket.socket, traffic: dict, inner_type: int, data: bytes) -> None:
    plain = data + bytes([inner_type])
    seq = traffic["client_seq"]
    traffic["client_seq"] += 1
    # 长度要含 16 字节标签，组 AAD 前先封一次拿长度不划算，标签长度是固定的。
    blob_len = len(plain) + 16
    aad = bytes([23, 3, 3]) + blob_len.to_bytes(2, "big")
    blob = _openssl().seal(
        traffic["name"], traffic["client_key"], _nonce(traffic["client_iv"], seq), aad, plain
    )
    sock.sendall(_record(23, 0x0303, blob))


def _finish_handshake(sock: socket.socket, cipher: int, traffic: dict, transcript: List[bytes]) -> None:
    hashmod = traffic["hash"]
    pending = b""
    leaf = b""
    while True:
        inner_type, data = _decrypt_record(sock, traffic)
        if inner_type == 20:
            continue
        if inner_type != 22:
            raise TlsError(f"握手阶段收到内部类型 {inner_type}")
        pending += data
        while len(pending) >= 4:
            size = int.from_bytes(pending[1:4], "big")
            if len(pending) < 4 + size:
                break
            message = pending[:4 + size]
            pending = pending[4 + size:]
            kind = message[0]
            if kind == 8:
                traffic["alpn"] = _alpn_from_extensions(message)
                transcript.append(message)
            elif kind == 11:
                leaf = _leaf_cert(message)
                transcript.append(message)
            elif kind == 15:
                _check_cert_verify(leaf, message, transcript, hashmod)
                transcript.append(message)
            elif kind == 20:
                _check_finished(traffic["server_secret"], message, transcript, hashmod)
                transcript.append(message)
                _send_finished(sock, traffic, transcript, hashmod)
                _switch_application(traffic, transcript)
                return
            else:
                transcript.append(message)


def _alpn_from_extensions(message: bytes) -> bytes:
    body = message[4:]
    if len(body) < 2:
        return b"http/1.1"
    ext_len = int.from_bytes(body[:2], "big")
    pos = 2
    end = min(len(body), 2 + ext_len)
    while pos + 4 <= end:
        code = int.from_bytes(body[pos:pos + 2], "big")
        size = int.from_bytes(body[pos + 2:pos + 4], "big")
        data = body[pos + 4:pos + 4 + size]
        if code == 0x0010 and len(data) >= 3:
            return data[3:3 + data[2]]
        pos += 4 + size
    return b"http/1.1"


def _leaf_cert(message: bytes) -> bytes:
    body = message[4:]
    if not body:
        raise TlsError("证书消息是空的")
    context = body[0]
    pos = 1 + context
    if pos + 3 > len(body):
        raise TlsError("证书列表不完整")
    pos += 3
    cert_len = int.from_bytes(body[pos:pos + 3], "big")
    pos += 3
    return body[pos:pos + cert_len]


def _check_cert_verify(leaf: bytes, message: bytes, transcript: List[bytes], hashmod) -> None:
    body = message[4:]
    algorithm = int.from_bytes(body[:2], "big")
    sig_len = int.from_bytes(body[2:4], "big")
    signature = body[4:4 + sig_len]
    signed = b"\x20" * 64 + b"TLS 1.3, server CertificateVerify\x00" + hashmod(b"".join(transcript)).digest()
    crypto = _openssl()
    ders = _cert_ders(transcript[-1])
    crypto.verify_chain(ders, getattr(_current_host, "host", ""))
    crypto.verify_signature(leaf, algorithm, signature, signed)


_current_host = threading.local()


def _cert_ders(message: bytes) -> List[bytes]:
    body = message[4:]
    pos = 1 + body[0] + 3
    end = len(body)
    ders = []
    while pos + 3 <= end:
        size = int.from_bytes(body[pos:pos + 3], "big")
        pos += 3
        ders.append(body[pos:pos + size])
        pos += size
        if pos + 2 > end:
            break
        ext = int.from_bytes(body[pos:pos + 2], "big")
        pos += 2 + ext
    return ders


def _check_finished(secret: bytes, message: bytes, transcript: List[bytes], hashmod) -> None:
    verify = message[4:]
    key = _expand_label(secret, "finished", b"", hashmod().digest_size, hashmod)
    expect = hmac.new(key, hashmod(b"".join(transcript)).digest(), hashmod).digest()
    if not hmac.compare_digest(verify, expect):
        raise TlsError("服务器 Finished 对不上")


def _switch_application(traffic: dict, transcript: List[bytes]) -> None:
    hashmod = traffic["hash"]
    size = hashmod().digest_size
    derived = _derive(traffic["handshake_secret"], "derived", [], hashmod)
    master = _hkdf_extract(derived, b"\x00" * size, hashmod)
    client = _derive(master, "c ap traffic", transcript, hashmod)
    server = _derive(master, "s ap traffic", transcript, hashmod)
    traffic["client_key"], traffic["client_iv"] = _traffic_keys(client, traffic["key_len"], hashmod)
    traffic["server_key"], traffic["server_iv"] = _traffic_keys(server, traffic["key_len"], hashmod)
    traffic["client_seq"] = 0
    traffic["server_seq"] = 0


def _send_finished(sock: socket.socket, traffic: dict, transcript: List[bytes], hashmod) -> None:
    key = _expand_label(traffic["client_secret"], "finished", b"", hashmod().digest_size, hashmod)
    verify = hmac.new(key, hashmod(b"".join(transcript)).digest(), hashmod).digest()
    message = b"\x14" + len(verify).to_bytes(3, "big") + verify
    sock.sendall(_record(20, 0x0303, b"\x01"))
    _encrypt_record(sock, traffic, 22, message)


def _latin1_piece(text: str) -> str:
    """HTTP/1 头只能是 latin-1。中文 pt_pin 先百分号编码，和京东 Cookie 的写法一致。"""
    if all(ord(ch) < 256 for ch in text):
        return text
    return "".join(ch if ord(ch) < 256 else quote(ch, safe="") for ch in text)


def _http1(sock, cipher, traffic, method, host, path, headers, body) -> Tuple[int, Dict[str, str], bytes]:
    fields = []
    for key, value in headers.items():
        if key.lower() in ("host", "content-length", "connection"):
            continue
        fields.append(_latin1_piece(f"{key}: {value}"))
    if not any(key.lower() == "accept-encoding" for key in headers):
        fields.append("Accept-Encoding: gzip, deflate")
    head = [
        _latin1_piece(f"{method.upper()} {path} HTTP/1.1"),
        f"Host: {host}",
        *fields,
        f"Content-Length: {len(body)}",
        "Connection: close",
        "",
        "",
    ]
    _encrypt_record(sock, traffic, 23, ("\r\n".join(head).encode("latin1") + body))
    raw = _read_app(sock, traffic)
    return _parse_http1(raw)


def _parse_http1(raw: bytes) -> Tuple[int, Dict[str, str], bytes]:
    head, _, rest = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin1", "replace").split("\r\n")
    status = int(lines[0].split(" ")[1]) if len(lines[0].split(" ")) > 1 else 0
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key = name.strip()
        if key.lower() == "set-cookie" and "set-cookie" in headers:
            headers["set-cookie"] = headers["set-cookie"] + "\n" + value.strip()
        elif key.lower() == "set-cookie":
            headers["set-cookie"] = value.strip()
        else:
            headers[key] = value.strip()
    if "chunked" in headers.get("Transfer-Encoding", "").lower():
        rest = _unchunk(rest)
    elif headers.get("Content-Length", "").isdigit():
        rest = rest[:int(headers["Content-Length"])]
    return status, headers, rest


def _unchunk(data: bytes) -> bytes:
    out = b""
    while b"\r\n" in data:
        size_text, _, data = data.partition(b"\r\n")
        size = int(size_text.split(b";", 1)[0] or b"0", 16)
        if size == 0:
            break
        out += data[:size]
        data = data[size + 2:]
    return out


def _http2(sock, cipher, traffic, method, host, path, headers, body) -> Tuple[int, Dict[str, str], bytes]:
    settings = (0x0004).to_bytes(2, "big") + (16777215).to_bytes(4, "big")
    settings += (0x0002).to_bytes(2, "big") + (0).to_bytes(4, "big")
    preface = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
    frames = preface + _frame(0x4, 0, 0, settings) + _frame(0x8, 0, 0, (1048576).to_bytes(4, "big"))
    header_block = _hpack_request(method, host, path, headers, body)
    flags = 0x4 | (0x1 if not body else 0)
    frames += _frame(0x1, flags, 1, header_block)
    if body:
        frames += _frame(0x0, 0x1, 1, body)
    _encrypt_record(sock, traffic, 23, frames)
    return _read_h2(sock, traffic)


def _frame(kind: int, flags: int, stream_id: int, payload: bytes) -> bytes:
    return len(payload).to_bytes(3, "big") + bytes([kind, flags]) + stream_id.to_bytes(4, "big") + payload


def _hpack_request(method: str, host: str, path: str, headers: Dict[str, str], body: bytes) -> bytes:
    method_index = 3 if method.upper() == "POST" else 2
    block = bytearray([0x80 | method_index, 0x87])
    if path == "/":
        block.append(0x84)
    else:
        block += _hpack_indexed_name(4, path)
    block += _hpack_indexed_name(1, host)
    seen = set()
    for key, value in headers.items():
        name = key.lower()
        if name in ("host", "connection", "content-length", "transfer-encoding"):
            continue
        seen.add(name)
        block += _hpack_new_name(name, value)
    if "accept-encoding" not in seen:
        block += _hpack_new_name("accept-encoding", "gzip, deflate")
    if body and "content-length" not in seen:
        block += _hpack_new_name("content-length", str(len(body)))
    return bytes(block)


def _hpack_indexed_name(index: int, value: str) -> bytes:
    return _hpack_int(index, 4, 0) + _hpack_str(value.encode("utf-8"))


def _hpack_new_name(name: str, value: str) -> bytes:
    return bytes([0]) + _hpack_str(name.encode("utf-8")) + _hpack_str(value.encode("utf-8"))


def _hpack_int(value: int, prefix: int, head: int) -> bytes:
    mask = (1 << prefix) - 1
    if value < mask:
        return bytes([head | value])
    out = bytearray([head | mask])
    value -= mask
    while value >= 128:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _hpack_str(data: bytes) -> bytes:
    return _hpack_int(len(data), 7, 0) + data


class _Hpack:
    def __init__(self):
        self.dynamic: List[Tuple[str, str]] = []
        self.max_size = 4096

    def decode(self, data: bytes) -> List[Tuple[str, str]]:
        headers = []
        pos = 0
        while pos < len(data):
            kind = data[pos]
            if kind & 0x80:
                index, pos = _read_int(data, pos, 7)
                name, value = self._at(index)
                headers.append((name, value))
            elif kind & 0x40:
                item, pos = self._literal(data, pos, 6, True)
                headers.append(item)
            elif kind & 0x20:
                size, pos = _read_int(data, pos, 5)
                self.max_size = size
                self._evict()
            else:
                item, pos = self._literal(data, pos, 4, False)
                headers.append(item)
        return headers

    def _literal(self, data: bytes, pos: int, prefix: int, index: bool):
        name_index, pos = _read_int(data, pos, prefix)
        if name_index:
            name = self._at(name_index)[0]
        else:
            name, pos = _read_str(data, pos)
        value, pos = _read_str(data, pos)
        if index:
            self.dynamic.insert(0, (name, value))
            self._evict()
        return (name, value), pos

    def _at(self, index: int) -> Tuple[str, str]:
        if index <= 0:
            raise TlsError("HPACK 下标是 0")
        if index < len(_STATIC):
            return _STATIC[index]
        offset = index - len(_STATIC)
        if offset >= len(self.dynamic):
            raise TlsError("HPACK 下标超出动态表")
        return self.dynamic[offset]

    def _evict(self) -> None:
        def size(item: Tuple[str, str]) -> int:
            return len(item[0]) + len(item[1]) + 32
        while self.dynamic and sum(size(item) for item in self.dynamic) > self.max_size:
            self.dynamic.pop()


def _read_int(data: bytes, pos: int, prefix: int) -> Tuple[int, int]:
    mask = (1 << prefix) - 1
    value = data[pos] & mask
    pos += 1
    if value < mask:
        return value, pos
    shift = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        value += (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, pos
    raise TlsError("HPACK 整数不完整")


def _read_str(data: bytes, pos: int) -> Tuple[str, int]:
    huffman = bool(data[pos] & 0x80)
    length, pos = _read_int(data, pos, 7)
    raw = data[pos:pos + length]
    pos += length
    if huffman:
        raw = _huff_decode(raw)
    return raw.decode("utf-8", "replace"), pos


def _huff_decode(data: bytes) -> bytes:
    node = _huff_trie()
    out = bytearray()
    current = node
    bits = 0
    acc = 0
    for byte in data:
        acc = (acc << 8) | byte
        bits += 8
        while bits:
            bit = (acc >> (bits - 1)) & 1
            nxt = current.get(bit)
            if nxt is None:
                if bits < 8 and acc & ((1 << bits) - 1) == (1 << bits) - 1:
                    return bytes(out)
                raise TlsError("HPACK 霍夫曼码对不上")
            bits -= 1
            if "sym" in nxt:
                symbol = nxt["sym"]
                if symbol == 256:
                    return bytes(out)
                out.append(symbol)
                current = node
            else:
                current = nxt
    return bytes(out)


_TRIE = None


def _huff_trie():
    global _TRIE
    if _TRIE is not None:
        return _TRIE
    root: dict = {}
    for symbol, (code, width) in enumerate(zip(_HUFF_CODE, _HUFF_BITS)):
        node = root
        for shift in range(width - 1, -1, -1):
            node = node.setdefault((code >> shift) & 1, {})
        node["sym"] = symbol
    _TRIE = root
    return root


def _read_h2(sock, traffic) -> Tuple[int, Dict[str, str], bytes]:
    table = _Hpack()
    buffer = b""
    headers: Dict[str, str] = {}
    header_block = b""
    body = b""
    status = 0
    ended = False
    while not ended:
        buffer += _read_app(sock, traffic)
        while len(buffer) >= 9:
            length = int.from_bytes(buffer[:3], "big")
            if len(buffer) < 9 + length:
                break
            kind, flags, stream = buffer[3], buffer[4], int.from_bytes(buffer[5:9], "big") & 0x7FFFFFFF
            payload = buffer[9:9 + length]
            buffer = buffer[9 + length:]
            payload = _strip_pad(flags, payload)
            if kind == 0x4 and not flags & 0x1:
                sock_send = _frame(0x4, 0x1, 0, b"")
                _encrypt_record(sock, traffic, 23, sock_send)
            elif kind == 0x6:
                _encrypt_record(sock, traffic, 23, _frame(0x6, 0x1, 0, payload[:8]))
            elif kind == 0x7:
                code = int.from_bytes(payload[:4], "big") if len(payload) >= 4 else 0
                raise TlsError(f"HTTP/2 GOAWAY {code}")
            elif kind == 0x3:
                code = int.from_bytes(payload[:4], "big") if len(payload) >= 4 else 0
                raise TlsError(f"HTTP/2 RST_STREAM {code}")
            elif kind in (0x1, 0x9) and stream == 1:
                if kind == 0x1 and flags & 0x20:
                    payload = payload[5:]
                header_block += payload
                if flags & 0x4:
                    for name, value in table.decode(header_block):
                        if name == ":status":
                            status = int(value)
                        elif not name.startswith(":"):
                            if name == "set-cookie" and name in headers:
                                headers[name] = headers[name] + "\n" + value
                            else:
                                headers[name] = value
                    header_block = b""
                if flags & 0x1:
                    ended = True
            elif kind == 0x0 and stream == 1:
                body += payload
                if flags & 0x1:
                    ended = True
    return status, headers, body


def _strip_pad(flags: int, payload: bytes) -> bytes:
    if flags & 0x8 and payload:
        pad = payload[0]
        return payload[1:len(payload) - pad]
    return payload


def _read_app(sock, traffic) -> bytes:
    while True:
        inner, data = _decrypt_record(sock, traffic)
        if inner == 23:
            return data
        if inner == 22:
            continue
        raise TlsError(f"应用数据阶段收到内部类型 {inner}")


def _unwrap(payload: bytes, headers: Dict[str, str]) -> bytes:
    encoding = ""
    for key, value in headers.items():
        if key.lower() == "content-encoding":
            encoding = value.lower()
    if "gzip" in encoding:
        import gzip
        return gzip.decompress(payload)
    if "deflate" in encoding:
        import zlib
        return zlib.decompress(payload)
    return payload
