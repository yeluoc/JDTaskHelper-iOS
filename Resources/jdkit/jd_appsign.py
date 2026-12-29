# -*- coding: utf-8 -*-
"""京东 App 请求签名（sign）与 ep 的纯 Python 复现。

算法来源（静态反编译 classes7.dex，非猜测）：

  Lcom/jingdong/jdsdk/network/toolbox/GatewaySignatureHelper;->signature2(...)
      1. 取 URL 的 query 参数名集合（okhttp queryParameterNames）
      2. body 非空且不在集合里 -> 加 "body"
      3. 额外 Map（getCustomBodyParam）里非空的 key 也加进来
      4. 放进 TreeSet 排序（字典序）
      5. 逐个拼 "k=v"，值优先取 URL，取不到再取额外 Map；空值跳过；每段后跟 "&"
      6. 去掉结尾的 "&" 得到 raw
      7. sign = HMAC-SHA256(key = secretKey, msg = raw)，小写 hex
         （HMACSHA256 -> Mac("HmacSHA256") + SecretKeySpec(secret) + doFinal(raw) + byte2hex 转小写）
      8. 结果以 "&sign=<hex>" 形式拼回 URL

  Lcom/jingdong/jdsdk/network/toolbox/ParamBuilderForThirdApp;->signatureFromJava(...)
      secretKey 取自 HttpSetting.getSecretKey()，为空则取
      JDHttpTookit.getEngine().getSecretKey()；host 是 api.jdtest.net 时取 getTestSecretKey()

  Les/f;->c()  ep 生成：
      JSON{did, skey, ciphertype, version, ts} -> getBytes("UTF-8")
      -> PHCNativeLoader.g(内嵌 RSA 公钥, bytes)   // RSA 加密
      -> Base64 -> {"cipher":{"dsecret_req_cipher": b64}, "ciphertype": 5}

注意：sign 只差一个 secretKey（运行时值，用 Frida 抓一次即可）；ep 的 RSA 公钥是硬编码的，
已在下面给出，纯 Python 可以直接加密。
"""

import argparse
import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.parse
from typing import Dict, Optional

# ---- 从 Les/f;->c() 的 const-string 里原样抄出来的 RSA 公钥（2048 位） ----
EP_PUBLIC_KEY_PEM = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAz3oqi/nn8hYjzV+KS3o/
NIMOCZlmyMgxQgor/c3B3S5YtGqZVWsTkhcF2OnuHRB5GJaSIdyihiCrYLzwgiUq
U1NKUuws6VphK04VILgYVeR7VuED9rumuWiH0iFiCRuI7QaUnjR+peVhUnsRU6vz
edtKfwZ7IhYLFk4rYWlQJP3A52pfEPL1wsz3HMchjY56MS/BPvT6wvNRyVuQ60c3
La8NOffcnwVRfve1vUJT1XHI5LHrNs0CRIKZWMQ03tQI3h11d8uMUfJWHYJ0IoeS
LGqTuzC/KtQet5so/XHeEAVMerwwyTujjXUh4CNjawB+cr8C4jNEu0hWg4xW2mVl
LwIDAQAB
-----END PUBLIC KEY-----"""


# ------------------------------------------------------------------ sign
def _query_items(url: str) -> Dict[str, str]:
    """okhttp 的 queryParameter(name) 取第一个值；同名多值只算第一个。"""
    out: Dict[str, str] = {}
    for key, value in urllib.parse.parse_qsl(urllib.parse.urlparse(url).query,
                                             keep_blank_values=True):
        out.setdefault(key, value)
    return out


def canonical_string(url: str, extra: Optional[Dict[str, str]] = None) -> str:
    """还原 signature2 里被签的那串 raw（不含尾随 &）。"""
    params = _query_items(url)
    names = set(params.keys())
    if extra:
        for key, value in extra.items():
            if key and value is not None and str(value) != "":
                names.add(key)
    if not names:
        return ""
    parts = []
    for key in sorted(names):
        value = params.get(key, "")
        if not value and extra:
            value = str(extra.get(key, "") or "")
        if key and value:
            parts.append("%s=%s" % (key, value))
    return "&".join(parts)


def sign(url: str, secret: str, extra: Optional[Dict[str, str]] = None) -> str:
    """返回小写 hex 签名。secret 就是 HttpSetting/Engine 的 secretKey。"""
    raw = canonical_string(url, extra)
    if not raw:
        return ""
    return hmac.new(secret.encode("utf-8"), raw.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def sign_url(url: str, secret: str, extra: Optional[Dict[str, str]] = None) -> str:
    value = sign(url, secret, extra)
    if not value:
        return url
    return url + ("&" if "?" in url else "?") + "sign=" + value


def verify(url: str, secret: str, extra: Optional[Dict[str, str]] = None) -> bool:
    """用 URL 里现有的 sign 反验 secret 对不对（Frida 抓到的 URL 直接丢进来）。"""
    parsed = urllib.parse.urlparse(url)
    got = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)).get("sign", "")
    if not got:
        print("URL 里没有 sign 参数")
        return False
    trimmed = url.replace("&sign=" + got, "").replace("?sign=" + got, "?")
    expect = sign(trimmed, secret, extra)
    ok = got.lower() == expect
    print("抓到的 sign :", got)
    print("算出 的 sign :", expect)
    print("secret 校验 :", "✅ 命中" if ok else "❌ 不对")
    return ok


# -------------------------------------------------------------------- ep
def _der_read(data: bytes, pos: int):
    """极简 DER：读一个 TLV，返回 (tag, content, next_pos)。"""
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, data[pos:pos + length], pos + length


def rsa_public_numbers(pem: str = EP_PUBLIC_KEY_PEM):
    body = "".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))
    der = base64.b64decode(body)
    _, spki, _ = _der_read(der, 0)          # SubjectPublicKeyInfo
    _, _, pos = _der_read(spki, 0)          # algorithm
    _, bitstring, _ = _der_read(spki, pos)  # BIT STRING
    rsa = bitstring[1:]                     # 去掉 unused-bits 字节
    _, seq, _ = _der_read(rsa, 0)           # RSAPublicKey SEQUENCE
    _, n_bytes, p2 = _der_read(seq, 0)
    _, e_bytes, _ = _der_read(seq, p2)
    return int.from_bytes(n_bytes, "big"), int.from_bytes(e_bytes, "big")


def rsa_encrypt_pkcs1v15(data: bytes, pem: str = EP_PUBLIC_KEY_PEM) -> bytes:
    """RSA/ECB/PKCS1Padding（公钥加密）。纯 Python，不依赖 cryptography。"""
    n, e = rsa_public_numbers(pem)
    k = (n.bit_length() + 7) // 8
    if len(data) > k - 11:
        raise ValueError("明文太长：%d > %d" % (len(data), k - 11))
    import os
    pad = bytearray()
    while len(pad) < k - len(data) - 3:
        b = os.urandom(1)
        if b != b"\x00":
            pad += b
    em = b"\x00\x02" + bytes(pad) + b"\x00" + data
    m = int.from_bytes(em, "big")
    c = pow(m, e, n)
    return c.to_bytes(k, "big")


def build_ep(did: str, skey: str = "", version: str = "", ts: Optional[int] = None,
             ciphertype: int = 0) -> str:
    """拼 ep。字段名与顺序按 Les/f;->c() 反编译结果；skey/version 用抓包或 Frida 日志里的值。"""
    payload = {
        "did": did,
        "skey": skey,
        "ciphertype": ciphertype,
        "version": version,
        "ts": ts if ts is not None else int(time.time() * 1000),
    }
    cipher = rsa_encrypt_pkcs1v15(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return json.dumps({
        "cipher": {"dsecret_req_cipher": base64.b64encode(cipher).decode()},
        "ciphertype": 5,
    }, separators=(",", ":"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="京东 App sign / ep 复现")
    parser.add_argument("--url", help="URL；带 sign 时做反验，不带时直接算")
    parser.add_argument("--secret", default="", help="secretKey（从 Frida 日志里拿）")
    parser.add_argument("--extra", default="", help='额外参与签名的参数，JSON，如 {"body":"{}"}')
    parser.add_argument("--ep", metavar="DID", help="生成 ep，需要 did")
    parser.add_argument("--skey", default="")
    parser.add_argument("--version", default="")
    args = parser.parse_args(argv)

    extra = json.loads(args.extra) if args.extra else None

    if args.ep:
        print(build_ep(args.ep, args.skey, args.version))
        return 0
    if not args.url:
        parser.print_help()
        return 2
    if "sign=" in args.url and args.secret:
        return 0 if verify(args.url, args.secret, extra) else 1
    if not args.secret:
        print("需要 --secret（Frida 日志里 [jd-hook] [sign] 那行会带出来）")
        return 2
    print("raw :", canonical_string(args.url, extra))
    print("sign:", sign(args.url, args.secret, extra))
    print("url :", sign_url(args.url, args.secret, extra))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
