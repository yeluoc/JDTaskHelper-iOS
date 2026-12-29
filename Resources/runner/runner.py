# -*- coding: utf-8 -*-
"""京东任务脚本运行器（Chaquopy 内嵌 Python 侧入口 · v2.1 深度魔改版）。

修复与增强：
  1. 完整 _LineWriter（reconfigure / encoding / errors / buffer / writelines 等）-> 修复 jd_beans_7days_new.py。
  2. 纯 Python AES-128-CBC (PKCS7) 拦截层 -> 修复 jd_lgjsh.py、jd_nygf.py 在安卓无 node 报错。
  3. 与 account_common 一致的字段解析器 -> 绝不截断 User-Agent 内部的分号，彻底修复无 client/平台识别失败。
  4. 强力即时停止机制：_STOP_EVENT + PyThreadState_SetAsyncExc 向运行线程注入 KeyboardInterrupt，
     无论是 sleep 还是网络等待都能立即中止。
  5. check_cookie 返回精准登录态、平台识别状态（android/iphone）及每个关键字段完整度。
"""

import atexit
import base64
import builtins
import codecs
import ctypes
import datetime
import gc
import io
import json
import logging
import os
import re
import runpy
import socket
import subprocess
import sys
import threading
import time
import traceback
import types
import weakref
from urllib.parse import quote, unquote

import creds

_KIT = ""
_FILES = ""
_DEVICE_JSON = "{}"
_STOP_EVENT = threading.Event()
_SKIP_EVENT = threading.Event()
_TIMEOUT_REASON = ""
_LAST_EMIT_TS = 0.0
_LAST_IO_TS = 0.0
_LAST_SLEEP_TS = 0.0
_SLEEP_UNTIL = 0.0
_BRIDGE_WAIT_SINCE = 0.0
_NET_WAIT_SINCE = 0.0
_NET_WAIT_COUNT = 0
_NET_ACTIVE_STARTS = {}
_NET_REQ_SEQ = 0
_IO_COUNT = 0
_RUN_GEN = 0
_ACTIVE_TID_LOCK = threading.Lock()
_ACTIVE_TID = None
_ACTIVE_SOCKS = weakref.WeakSet()
_BRIDGE_SOCKS = weakref.WeakSet()
_RUNNER_BUS = None
_RUNNER_BUS_CHECKED = False
_RUNNER_BUS_LOCK = threading.Lock()

# 永久保存真实原始函数，避免异常中断造成二次叠套 monkeypatch
_ORIG_SUB_RUN = subprocess.run
_ORIG_SLEEP = time.sleep
_ORIG_CREATE_CONN = socket.create_connection
_ORIG_ATEXIT_REGISTER = atexit.register
_ORIG_REQ_REQUEST = None
_ORIG_URLLIB3_CREATE_CONN = None
_REQ_MOD = None
_URLLIB3_CONN_MOD = None


def _ensure_orig_http_hooks():
    global _ORIG_REQ_REQUEST, _ORIG_URLLIB3_CREATE_CONN, _REQ_MOD, _URLLIB3_CONN_MOD
    if _REQ_MOD is None:
        try:
            import requests as _req_mod

            _REQ_MOD = _req_mod
            _ORIG_REQ_REQUEST = _req_mod.Session.request
        except Exception:
            _REQ_MOD = None
    if _URLLIB3_CONN_MOD is None:
        try:
            import urllib3.util.connection as _u3_conn

            _URLLIB3_CONN_MOD = _u3_conn
            _ORIG_URLLIB3_CREATE_CONN = _u3_conn.create_connection
        except Exception:
            _URLLIB3_CONN_MOD = None


def configure(kit_dir, files_dir):
    global _KIT, _FILES, _DEVICE_JSON
    _KIT = str(kit_dir)
    _FILES = str(files_dir)
    try:
        import certifi

        ca = certifi.where()
        if ca:
            os.environ.setdefault("SSL_CERT_FILE", ca)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca)
    except Exception:
        pass
    try:
        from java import jclass

        libdir = jclass("java.lang.System").getProperty("jd.nativeLibDir")
        if libdir:
            os.environ.setdefault("JD_NATIVE_LIB_DIR", str(libdir))
        bcls = jclass("android.os.Build")
        vcls = jclass("android.os.Build$VERSION")
        _DEVICE_JSON = json.dumps(
            {
                "brand": str(bcls.BRAND or ""),
                "model": str(bcls.MODEL or ""),
                "release": str(vcls.RELEASE or ""),
            },
            ensure_ascii=False,
        )
    except Exception:
        pass
    _ensure_orig_http_hooks()
    sys.dont_write_bytecode = True
    if not hasattr(builtins, "exit"):
        builtins.exit = sys.exit
    if not hasattr(builtins, "quit"):
        builtins.quit = sys.exit


def _clear_pending_async_exc():
    """清除当前线程中可能残留的挂起异步 KeyboardInterrupt，避免在 except/finally 清理阶段二次触发。"""
    try:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(threading.get_ident()),
            None,
        )
    except Exception:
        pass


def _inject_keyboard_interrupt(tid):
    if not tid:
        return
    try:
        res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(tid),
            ctypes.py_object(KeyboardInterrupt),
        )
        if res > 1:
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), None)
    except Exception:
        pass


def _close_sock_safe(s):
    try:
        s.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass
    try:
        s.close()
    except Exception:
        pass


def _reset_stalled_bridge_socks():
    """仅切断卡死的签名桥 Socket 并同步通知 Java 侧秒断卡死 RPC，让脚本重试逻辑自愈。"""
    global _BRIDGE_WAIT_SINCE
    with _ACTIVE_TID_LOCK:
        bsocks = list(_BRIDGE_SOCKS)
        _BRIDGE_SOCKS.clear()
        for s in bsocks:
            _ACTIVE_SOCKS.discard(s)
    _BRIDGE_WAIT_SINCE = 0.0
    for s in bsocks:
        _close_sock_safe(s)
    try:
        from java import jclass

        jclass("com.jdrunner.app.KeepAliveService").abortBridgeRpc()
    except Exception:
        pass


def _abort_active_script(reason="", expected_gen=None):
    global _TIMEOUT_REASON
    with _ACTIVE_TID_LOCK:
        if expected_gen is not None and expected_gen != _RUN_GEN:
            return
        if reason:
            _TIMEOUT_REASON = reason
        socks = list(_ACTIVE_SOCKS)
        _ACTIVE_SOCKS.clear()
        _BRIDGE_SOCKS.clear()
    for s in socks:
        _close_sock_safe(s)
    # 重新持锁校验 _ACTIVE_TID 与代数，避免主线程已进入 except 清理或下一个脚本后再误注入异步异常
    with _ACTIVE_TID_LOCK:
        if expected_gen is not None and expected_gen != _RUN_GEN:
            return
        if _ACTIVE_TID is not None:
            _inject_keyboard_interrupt(_ACTIVE_TID)


def get_activity_json():
    """返回当前脚本的真实多维活性状态（供 UI 展示，不靠总时长一刀切误报）。"""
    now = time.monotonic()
    with _ACTIVE_TID_LOCK:
        active = _ACTIVE_TID is not None
    if not active:
        return json.dumps({"phase": "idle", "label": "", "silent_sec": 0, "warn": False, "io_count": 0}, ensure_ascii=False)

    last_alive = max(_LAST_EMIT_TS, _LAST_IO_TS, _LAST_SLEEP_TS)
    silent = max(0, int(now - last_alive)) if last_alive > 0 else 0

    if _SLEEP_UNTIL > now + 0.5:
        rem = max(1, int(_SLEEP_UNTIL - now + 0.5))
        return json.dumps(
            {"phase": "sleeping", "label": f"正常倒计时等待（剩 {rem}s）", "silent_sec": 0, "warn": False, "io_count": _IO_COUNT},
            ensure_ascii=False,
        )
    if _BRIDGE_WAIT_SINCE > 0 and (now - _BRIDGE_WAIT_SINCE) >= 12.0:
        bw = int(now - _BRIDGE_WAIT_SINCE)
        return json.dumps(
            {"phase": "bridge_wait", "label": f"等待签名桥响应 {bw}s", "silent_sec": bw, "warn": bw >= 45, "io_count": _IO_COUNT},
            ensure_ascii=False,
        )
    if _NET_WAIT_SINCE > 0 and (now - _NET_WAIT_SINCE) >= 15.0:
        nw = int(now - _NET_WAIT_SINCE)
        return json.dumps(
            {"phase": "net_wait", "label": f"等待接口响应 {nw}s", "silent_sec": nw, "warn": nw >= 45, "io_count": _IO_COUNT},
            ensure_ascii=False,
        )
    if silent < 15:
        return json.dumps(
            {"phase": "active", "label": f"活跃运行中（交互 {_IO_COUNT} 次）", "silent_sec": silent, "warn": False, "io_count": _IO_COUNT},
            ensure_ascii=False,
        )
    return json.dumps(
        {"phase": "quiet", "label": f"静默运行 {silent}s", "silent_sec": silent, "warn": silent >= 45, "io_count": _IO_COUNT},
        ensure_ascii=False,
    )


class _BridgeActivityRawIO(io.RawIOBase):
    """包裹 WebBridge 环回 Socket 的 RawIO，实时感知每次签名/eval_js/fetch 收发活性与阻塞时长。"""

    def __init__(self, raw_io, owner=None):
        self._raw = raw_io
        self._owner = owner

    def readable(self):
        return self._raw.readable()

    def writable(self):
        return self._raw.writable()

    def readinto(self, b):
        global _BRIDGE_WAIT_SINCE, _LAST_IO_TS, _IO_COUNT
        _BRIDGE_WAIT_SINCE = time.monotonic()
        try:
            n = self._raw.readinto(b)
            if n and n > 0:
                _LAST_IO_TS = time.monotonic()
                _IO_COUNT += 1
            return n
        finally:
            _BRIDGE_WAIT_SINCE = 0.0

    def write(self, b):
        return self._raw.write(b)

    def fileno(self):
        return self._raw.fileno()

    def close(self):
        try:
            self._raw.close()
        finally:
            super().close()


class _TrackedBridgeSocket:
    """仅用于 127.0.0.1:JD_BRIDGE_PORT 的透明代理 Socket，不影响任何远程 TLS/SSL Socket 类型检查。"""

    def __init__(self, sock):
        self._sock = sock

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def makefile(self, mode="r", buffering=None, *, encoding=None, errors=None, newline=None):
        if "r" in mode:
            writing = "w" in mode
            binary = "b" in mode
            rawmode = ("rw" if writing else "r")
            # 与 CPython stdlib socket.makefile 保持一致：必须递增 _io_refs，失败时按是否已创建 raw 精准回退避免双重递减或 FD 泄漏
            raw = None
            self._sock._io_refs += 1
            try:
                raw = _BridgeActivityRawIO(socket.SocketIO(self._sock, rawmode), owner=self)
                if buffering is None:
                    buffering = -1
                if buffering < 0:
                    buffering = io.DEFAULT_BUFFER_SIZE
                if buffering == 0:
                    if not binary:
                        raise ValueError("unbuffered streams must be binary")
                    return raw
                line_buffering = False
                if buffering == 1:
                    if binary:
                        buffering = io.DEFAULT_BUFFER_SIZE
                    else:
                        line_buffering = True
                        buffering = io.DEFAULT_BUFFER_SIZE
                if writing:
                    buf = io.BufferedRWPair(raw, raw, buffering)
                else:
                    buf = io.BufferedReader(raw, buffering)
                if binary:
                    return buf
                return io.TextIOWrapper(
                    buf,
                    encoding=encoding or "utf-8",
                    errors=errors or "replace",
                    newline=newline,
                    line_buffering=line_buffering,
                )
            except BaseException:
                if raw is not None:
                    try:
                        raw.close()
                    except BaseException:
                        pass
                else:
                    self._sock._io_refs = max(0, self._sock._io_refs - 1)
                raise
        return self._sock.makefile(mode, buffering, encoding=encoding, errors=errors, newline=newline)

    def recv(self, bufsize, flags=0):
        global _BRIDGE_WAIT_SINCE, _LAST_IO_TS, _IO_COUNT
        _BRIDGE_WAIT_SINCE = time.monotonic()
        try:
            data = self._sock.recv(bufsize, flags)
            if data:
                _LAST_IO_TS = time.monotonic()
                _IO_COUNT += 1
            return data
        finally:
            _BRIDGE_WAIT_SINCE = 0.0

    def recv_into(self, buffer, nbytes=0, flags=0):
        global _BRIDGE_WAIT_SINCE, _LAST_IO_TS, _IO_COUNT
        _BRIDGE_WAIT_SINCE = time.monotonic()
        try:
            n = self._sock.recv_into(buffer, nbytes, flags)
            if n and n > 0:
                _LAST_IO_TS = time.monotonic()
                _IO_COUNT += 1
            return n
        finally:
            _BRIDGE_WAIT_SINCE = 0.0

    def send(self, data, flags=0):
        global _LAST_IO_TS
        n = self._sock.send(data, flags)
        if n and n > 0:
            _LAST_IO_TS = time.monotonic()
        return n

    def sendall(self, data, flags=0):
        global _LAST_IO_TS
        res = self._sock.sendall(data, flags)
        _LAST_IO_TS = time.monotonic()
        return res

    def settimeout(self, value):
        return self._sock.settimeout(value)

    def shutdown(self, how):
        return self._sock.shutdown(how)

    def close(self):
        with _ACTIVE_TID_LOCK:
            _ACTIVE_SOCKS.discard(self)
            _BRIDGE_SOCKS.discard(self)
        return self._sock.close()

    def __getattr__(self, name):
        return getattr(self._sock, name)


def request_stop():
    """设置全局停止标志、强断活跃 Socket 并向运行线程注入 KeyboardInterrupt，实现秒停。"""
    _STOP_EVENT.set()
    _SKIP_EVENT.set()
    _abort_active_script("")


def skip_current(reason="手动跳过", expected_gen=None):
    """仅中止当前正在执行的脚本，不中断整轮队列，自动进入下一个脚本。"""
    with _ACTIVE_TID_LOCK:
        if expected_gen is not None and expected_gen != _RUN_GEN:
            return
    _SKIP_EVENT.set()
    _abort_active_script(reason, expected_gen=expected_gen)


def clear_stop():
    global _TIMEOUT_REASON
    _STOP_EVENT.clear()
    _SKIP_EVENT.clear()
    _TIMEOUT_REASON = ""


def _emit(line, touch_activity=True):
    global _LAST_EMIT_TS, _RUNNER_BUS, _RUNNER_BUS_CHECKED
    if touch_activity:
        _LAST_EMIT_TS = time.monotonic()
    if not _RUNNER_BUS_CHECKED:
        with _RUNNER_BUS_LOCK:
            if not _RUNNER_BUS_CHECKED:
                bus = None
                try:
                    from java import jclass

                    bus = jclass("com.jdrunner.app.RunnerBus")
                except Exception:
                    bus = None
                _RUNNER_BUS = bus
                _RUNNER_BUS_CHECKED = True
    if _RUNNER_BUS is not None:
        try:
            _RUNNER_BUS.emit(str(line))
            return
        except Exception:
            pass
    try:
        sys.__stdout__.write(str(line) + "\n")
        sys.__stdout__.flush()
    except Exception:
        pass


class _BytesLineWriter:
    def __init__(self, text_writer):
        self._tw = text_writer
        self._lock = threading.Lock()
        self._dec_enc = None
        self._dec_err = None
        self._dec = None

    @property
    def closed(self):
        return bool(self._tw.closed)

    def _get_decoder(self):
        enc = self._tw.encoding or "utf-8"
        err = self._tw.errors or "replace"
        if self._dec is None or enc != self._dec_enc or err != self._dec_err:
            self._dec_enc = enc
            self._dec_err = err
            self._dec = codecs.getincrementaldecoder(enc)(errors=err)
        return self._dec

    def write(self, data):
        if isinstance(data, (bytes, bytearray, memoryview)):
            raw = bytes(data)
            with self._lock:
                text = self._get_decoder().decode(raw, final=False)
            if text:
                self._tw.write(text)
            return len(raw)
        text = str(data)
        self._tw.write(text)
        return len(text.encode("utf-8", "replace"))

    def writelines(self, lines):
        for ln in lines:
            self.write(ln)

    def flush(self):
        rem = ""
        with self._lock:
            if self._dec is not None:
                rem = self._dec.decode(b"", final=True)
                self._dec.reset()
        if rem:
            self._tw.write(rem)
        self._tw.flush()

    def close(self):
        self.flush()

    def isatty(self):
        return False

    def writable(self):
        return True

    def readable(self):
        return False

    def seekable(self):
        return False

    def fileno(self):
        raise io.UnsupportedOperation("no fileno")


class _LineWriter:
    def __init__(self, stream="stdout"):
        self.stream = stream
        self._lock = threading.Lock()
        self.buf = ""
        self.encoding = "utf-8"
        self.errors = "replace"
        self.closed = False
        self.line_buffering = True
        self.mode = "w"
        self.name = f"<{stream}>"
        self._buffer = _BytesLineWriter(self)

    @property
    def buffer(self):
        return self._buffer

    def reconfigure(self, *args, **kwargs):
        encoding = kwargs.get("encoding")
        errors = kwargs.get("errors")
        if encoding:
            self.encoding = str(encoding)
        if errors:
            self.errors = str(errors)
        return None

    def write(self, data):
        if data is None:
            return 0
        if isinstance(data, (bytes, bytearray, memoryview)):
            text = bytes(data).decode(self.encoding or "utf-8", self.errors or "replace")
        elif isinstance(data, str):
            text = data
        else:
            try:
                text = str(data)
            except Exception:
                return 0
        if not text:
            return 0
        lines_to_emit = []
        with self._lock:
            self.buf += text
            if "\n" in self.buf:
                parts = self.buf.split("\n")
                self.buf = parts[-1]
                lines_to_emit = [line.rstrip("\r") for line in parts[:-1]]
        for line in lines_to_emit:
            _emit(line)
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        pending_line = ""
        with self._lock:
            if self.buf:
                pending_line = self.buf.rstrip("\r")
                self.buf = ""
        if pending_line:
            _emit(pending_line)

    def close(self):
        self.flush()

    def isatty(self):
        return False

    def writable(self):
        return True

    def readable(self):
        return False

    def seekable(self):
        return False

    def fileno(self):
        raise io.UnsupportedOperation("no fileno")


# ---------------------------------------------------------------------------
# 纯 Python AES-128-CBC (PKCS7) —— 替代 jd_lgjsh.py / jd_nygf.py 中的 `node -e`
# ---------------------------------------------------------------------------

_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76"
    "ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d83115"
    "04c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f84"
    "53d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa8"
    "51a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d1973"
    "60814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479"
    "e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a"
    "703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df"
    "8ca1890dbfe6426841992d0fb054bb16"
)

_INV_SBOX = bytes(_SBOX.index(i) for i in range(256))
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a):
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else ((a << 1) & 0xFF)


def _gmul(a, b):
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        a = _xtime(a)
        b >>= 1
    return res


def _expand_key_128(key):
    if len(key) != 16:
        raise ValueError("AES-128 requires 16-byte key")
    words = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = words[i - 1][:]
        if i % 4 == 0:
            temp = [_SBOX[b] for b in (temp[1:] + temp[:1])]
            temp[0] ^= _RCON[i // 4]
        prev = words[i - 4]
        words.append([prev[j] ^ temp[j] for j in range(4)])
    return [[words[r * 4 + c][row] for c in range(4) for row in range(4)] for r in range(11)]


def _aes128_encrypt_block(block, round_keys):
    s = list(block)
    rk0 = round_keys[0]
    for i in range(16):
        s[i] ^= rk0[i]
    for rnd in range(1, 10):
        s = [_SBOX[b] for b in s]
        s[1], s[5], s[9], s[13] = s[5], s[9], s[13], s[1]
        s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
        s[3], s[7], s[11], s[15] = s[15], s[3], s[7], s[11]
        for c in range(4):
            i = c * 4
            a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
            s[i] = _gmul(a0, 2) ^ _gmul(a1, 3) ^ a2 ^ a3
            s[i + 1] = a0 ^ _gmul(a1, 2) ^ _gmul(a2, 3) ^ a3
            s[i + 2] = a0 ^ a1 ^ _gmul(a2, 2) ^ _gmul(a3, 3)
            s[i + 3] = _gmul(a0, 3) ^ a1 ^ a2 ^ _gmul(a3, 2)
        rk = round_keys[rnd]
        for i in range(16):
            s[i] ^= rk[i]
    s = [_SBOX[b] for b in s]
    s[1], s[5], s[9], s[13] = s[5], s[9], s[13], s[1]
    s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
    s[3], s[7], s[11], s[15] = s[15], s[3], s[7], s[11]
    rk10 = round_keys[10]
    for i in range(16):
        s[i] ^= rk10[i]
    return bytes(s)


def _aes128_decrypt_block(block, round_keys):
    s = list(block)
    rk10 = round_keys[10]
    for i in range(16):
        s[i] ^= rk10[i]
    for rnd in range(9, 0, -1):
        s[1], s[5], s[9], s[13] = s[13], s[1], s[5], s[9]
        s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
        s[3], s[7], s[11], s[15] = s[7], s[11], s[15], s[3]
        s = [_INV_SBOX[b] for b in s]
        rk = round_keys[rnd]
        for i in range(16):
            s[i] ^= rk[i]
        for c in range(4):
            i = c * 4
            a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
            s[i] = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
            s[i + 1] = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
            s[i + 2] = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
            s[i + 3] = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
    s[1], s[5], s[9], s[13] = s[13], s[1], s[5], s[9]
    s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]
    s[3], s[7], s[11], s[15] = s[7], s[11], s[15], s[3]
    s = [_INV_SBOX[b] for b in s]
    rk0 = round_keys[0]
    for i in range(16):
        s[i] ^= rk0[i]
    return bytes(s)


def _aes128_cbc_pkcs7(data_str, key_str, iv_str, decrypt=False, enc_out="base64", dec_in="hex"):
    key = key_str.encode("utf-8")
    iv = iv_str.encode("utf-8")
    if len(key) != 16 or len(iv) != 16:
        raise ValueError(f"invalid key/iv length: {len(key)}/{len(iv)}")
    rks = _expand_key_128(key)
    if decrypt:
        ct = base64.b64decode(data_str) if dec_in == "base64" else bytes.fromhex(data_str)
        if not ct or len(ct) % 16 != 0:
            raise ValueError("invalid ciphertext length")
        prev = iv
        out = bytearray()
        for off in range(0, len(ct), 16):
            blk = ct[off : off + 16]
            dec = _aes128_decrypt_block(blk, rks)
            out.extend(a ^ b for a, b in zip(dec, prev))
            prev = blk
        pad = out[-1]
        if pad < 1 or pad > 16 or any(b != pad for b in out[-pad:]):
            raise ValueError("invalid PKCS7 padding")
        return bytes(out[:-pad]).decode("utf-8")
    else:
        raw = data_str.encode("utf-8")
        pad = 16 - (len(raw) % 16)
        raw = raw + bytes([pad]) * pad
        prev = iv
        out = bytearray()
        for off in range(0, len(raw), 16):
            xored = bytes(a ^ b for a, b in zip(raw[off : off + 16], prev))
            enc = _aes128_encrypt_block(xored, rks)
            out.extend(enc)
            prev = enc
        return bytes(out).hex() if enc_out == "hex" else base64.b64encode(bytes(out)).decode("ascii")


def _try_emulate_node_aes(args, kwargs):
    if not isinstance(args, (list, tuple)) or len(args) < 3:
        return None
    exe = os.path.basename(str(args[0])).lower()
    if exe not in ("node", "node.exe") or str(args[1]) != "-e":
        return None
    js_code = str(args[2])
    if "aes-128-cbc" not in js_code:
        return None
    raw_in = kwargs.get("input", "")
    if isinstance(raw_in, (bytes, bytearray)):
        raw_in = bytes(raw_in).decode("utf-8", "replace")
    try:
        payload = json.loads(raw_in)
        enc_out = "hex" if '.toString("hex")' in js_code or ".toString('hex')" in js_code else "base64"
        dec_in = "base64" if 'Buffer.from(input.data, "base64")' in js_code or "Buffer.from(input.data, 'base64')" in js_code else "hex"
        result_str = _aes128_cbc_pkcs7(
            str(payload.get("data", "")),
            str(payload.get("key", "")),
            str(payload.get("iv", "")),
            decrypt=bool(payload.get("decrypt", False)),
            enc_out=enc_out,
            dec_in=dec_in,
        )
        as_text = bool(kwargs.get("text") or kwargs.get("universal_newlines") or kwargs.get("encoding") or kwargs.get("errors"))
        return subprocess.CompletedProcess(
            args,
            0,
            stdout=result_str if as_text else result_str.encode("utf-8"),
            stderr="" if as_text else b"",
        )
    except Exception as exc:
        as_text = bool(kwargs.get("text") or kwargs.get("universal_newlines") or kwargs.get("encoding") or kwargs.get("errors"))
        err_msg = f"python aes shim error: {exc}"
        out_val = "" if as_text else b""
        err_val = err_msg if as_text else err_msg.encode("utf-8")
        if kwargs.get("check"):
            raise subprocess.CalledProcessError(1, args, output=out_val, stderr=err_val)
        return subprocess.CompletedProcess(args, 1, stdout=out_val, stderr=err_val)


def _purge_kit_modules():
    if not _KIT:
        return
    prefix = os.path.abspath(_KIT) + os.sep
    for name in list(sys.modules):
        mod = sys.modules.get(name)
        path = getattr(mod, "__file__", None)
        if not path:
            continue
        try:
            real = os.path.abspath(str(path))
        except Exception:
            continue
        if real.startswith(prefix):
            sys.modules.pop(name, None)
    for item in (_KIT, ".", ""):
        try:
            sys.path.remove(item)
        except ValueError:
            pass
    sys.path.insert(0, _KIT)


def check_cookie(cookie_text):
    """实时检测 JD_COOKIE 完整度（含 UA 平台识别）与京东登录态。"""
    import requests

    fields = creds.parse_device_fields(cookie_text)
    pt_key = fields.get("pt_key", "")
    pt_pin = fields.get("pt_pin", "")
    pin_decoded = unquote(pt_pin) if pt_pin else ""
    ua = fields.get("User-Agent", "")
    eid = fields.get("x-api-eid-token", "")
    wg = fields.get("wg-sdk-token", "")
    uuid_val = fields.get("uuid", "")

    ua_platform = creds._ua_platform(ua)
    has_valid_ua = bool(ua_platform)

    required = (
        ("pt_key", len(pt_key) > 10),
        ("pt_pin", len(pt_pin) > 0),
        ("User-Agent", has_valid_ua),
        ("uuid", len(uuid_val) >= 16),
        ("x-api-eid-token", len(eid) >= 60),
        ("wg-sdk-token", len(wg) >= 80),
    )
    missing = [name for name, ok in required if not ok]

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    base = {
        "valid": False,
        "status": "empty",
        "pin": pin_decoded or pt_pin or "",
        "nickname": "",
        "bean_count": -1,
        "ua_platform": ua_platform,
        "has_pt_key": len(pt_key) > 10,
        "has_wg": len(wg) >= 80,
        "has_eid": len(eid) >= 60,
        "has_ua": has_valid_ua,
        "has_uuid": len(uuid_val) >= 16,
        "missing": missing,
        "message": "",
        "checked_at": now_str,
    }

    if not pt_key or not pt_pin:
        base["status"] = "missing"
        base["message"] = "缺少 pt_key 或 pt_pin"
        return json.dumps(base, ensure_ascii=False)

    safe_pin = quote(pt_pin, safe="") if not pt_pin.isascii() else pt_pin
    cookie_header = f"pt_key={pt_key}; pt_pin={safe_pin};"
    req_ua = ua if has_valid_ua else creds._fallback_android_ua("14", "M2011K2C")
    req_ua = req_ua.encode("ascii", "ignore").decode("ascii").strip() or creds._fallback_android_ua("14", "M2011K2C")
    headers = {
        "Cookie": cookie_header,
        "User-Agent": req_ua,
        "Accept": "*/*",
        "Referer": "https://h5.m.jd.com/",
        "Connection": "close",
    }

    islogin_ok = None
    err_detail = ""
    for _attempt in range(2):
        try:
            resp = requests.get(
                "https://plogin.m.jd.com/cgi-bin/ml/islogin",
                headers=headers,
                timeout=15,
            )
            data = resp.json()
            val = str(data.get("islogin", ""))
            if val == "1":
                islogin_ok = True
                break
            elif val == "0":
                islogin_ok = False
                break
            else:
                err_detail = f"islogin={val}"
                if _attempt == 0:
                    _ORIG_SLEEP(0.8)
        except Exception as exc:
            err_detail = str(exc)
            if _attempt == 0:
                _ORIG_SLEEP(0.8)

    if islogin_ok is True:
        try:
            r2 = requests.get(
                "https://me-api.jd.com/user_new/info/GetJDUserInfoUnion",
                headers={
                    "Cookie": cookie_header,
                    "User-Agent": req_ua,
                    "Referer": "https://home.m.jd.com/myJd/newhome.action",
                    "Accept": "application/json, text/plain, */*",
                    "Connection": "close",
                },
                timeout=8,
            )
            j2 = r2.json()
            if str(j2.get("retcode", "")) == "0":
                info = j2.get("data") or {}
                base_info = (info.get("userInfo") or {}).get("baseInfo") or {}
                asset_info = info.get("assetInfo") or {}
                base["nickname"] = str(base_info.get("nickname") or "")
                try:
                    base["bean_count"] = int(asset_info.get("beanNum", -1))
                except Exception:
                    pass
        except Exception:
            pass

    if islogin_ok is True:
        base["valid"] = True
        base["status"] = "valid"
        who = base["nickname"] or base["pin"]
        bean_txt = f" · 京豆 {base['bean_count']}" if base["bean_count"] >= 0 else ""
        plat_txt = f" · {ua_platform}" if ua_platform else " · ⚠️UA异常"
        wg_txt = "" if base["has_wg"] else "（缺 wg-token）"
        base["message"] = f"Cookie 有效：{who}{bean_txt}{plat_txt}{wg_txt}"
    elif islogin_ok is False:
        base["valid"] = False
        base["status"] = "expired"
        base["message"] = f"Cookie 已失效（{base['pin']}），需重新抓取或手动登录"
    else:
        base["valid"] = None
        base["status"] = "error"
        base["message"] = f"检测网络异常：{err_detail[:120]}"

    return json.dumps(base, ensure_ascii=False)


def run_script(script, cookie_text, port, extra_json="{}"):
    global _ACTIVE_TID, _TIMEOUT_REASON, _RUN_GEN
    global _LAST_EMIT_TS, _LAST_IO_TS, _LAST_SLEEP_TS, _SLEEP_UNTIL
    global _BRIDGE_WAIT_SINCE, _NET_WAIT_SINCE, _NET_WAIT_COUNT, _NET_REQ_SEQ, _IO_COUNT
    if not _KIT:
        _emit("[runner] 尚未 configure")
        return 2

    name = os.path.basename(str(script))
    entry = os.path.join(_KIT, name)
    if not os.path.isfile(entry):
        _emit(f"[runner] 脚本不存在: {name}")
        return 2

    if _STOP_EVENT.is_set():
        _emit(f"[runner] 已取消执行: {name}")
        return 130

    _ensure_orig_http_hooks()
    _SKIP_EVENT.clear()
    _TIMEOUT_REASON = ""

    try:
        extra = json.loads(extra_json) if extra_json else {}
        if not isinstance(extra, dict):
            extra = {}
    except Exception:
        extra = {}

    try:
        idle_limit = int(extra.get("JD_IDLE_TIMEOUT", 120) or 0)
    except Exception:
        idle_limit = 120
    # 默认 0（不限总时长）：只要脚本仍在活跃收发数据、输出日志或执行计划倒计时，绝不因总时长一刀切中断
    try:
        max_limit = int(extra.get("JD_MAX_TIMEOUT", 0) or 0)
    except Exception:
        max_limit = 0
    bridge_port = int(port or 0)

    # 启动前自动校验并修复可能被旧版截断的 User-Agent（传入真实设备信息）
    safe_cookie = creds.build_cookie(cookie_text or "", "", _DEVICE_JSON)

    # 快照进程环境与全局状态，避免前一个脚本污染后续脚本
    env_snapshot = dict(os.environ)
    path_snapshot = sys.path[:]
    cwd_snapshot = os.getcwd()
    root_logger = logging.getLogger()
    log_handlers_snapshot = root_logger.handlers[:]
    log_level_snapshot = root_logger.level
    script_atexit_callbacks = []

    os.chdir(_KIT)
    _purge_kit_modules()

    os.environ["JD_COOKIE"] = safe_cookie
    os.environ["JD_COOKIE_KEEP_PARAMS"] = "1"
    os.environ["JD_BRIDGE_PORT"] = str(bridge_port)
    os.environ["PYTHONUNBUFFERED"] = "1"

    for key in ("JD_REQUEST_GAP", "JD_PROXY_API", "JD_UA", "JD_SINGLE_THREAD"):
        val = extra.get(key)
        if val is not None and str(val).strip() != "":
            os.environ[key] = str(val).strip()
        else:
            os.environ.pop(key, None)

    out = _LineWriter("stdout")
    err = _LineWriter("stderr")
    old_out, old_err = sys.stdout, sys.stderr
    old_main = sys.modules.get("__main__")
    old_argv = sys.argv[:]

    with _ACTIVE_TID_LOCK:
        _RUN_GEN += 1
        my_gen = _RUN_GEN
        _NET_WAIT_COUNT = 0
        _NET_WAIT_SINCE = 0.0
        _NET_ACTIVE_STARTS.clear()

    def _check_abort():
        if _STOP_EVENT.is_set() or _SKIP_EVENT.is_set():
            raise KeyboardInterrupt(_TIMEOUT_REASON or "用户已中止任务")

    def _patched_atexit_register(func, *a, **kw):
        script_atexit_callbacks.append((func, a, kw))
        return func

    def _patched_run(*a, **kw):
        _check_abort()
        if a:
            emulated = _try_emulate_node_aes(a[0], kw)
            if emulated is not None:
                return emulated
        elif "args" in kw:
            emulated = _try_emulate_node_aes(kw["args"], kw)
            if emulated is not None:
                return emulated
        return _ORIG_SUB_RUN(*a, **kw)

    def _patched_sleep(secs):
        global _SLEEP_UNTIL, _LAST_SLEEP_TS
        dur = max(0.0, float(secs))
        end = time.monotonic() + dur
        is_main = threading.get_ident() == _ACTIVE_TID
        if is_main:
            _SLEEP_UNTIL = end
        try:
            while True:
                _check_abort()
                rem = end - time.monotonic()
                if rem <= 0:
                    return
                _ORIG_SLEEP(min(rem, 0.2))
        finally:
            if is_main:
                _SLEEP_UNTIL = 0.0
                _LAST_SLEEP_TS = time.monotonic()

    def _patched_create_conn(*a, **kw):
        global _LAST_IO_TS, _IO_COUNT
        _check_abort()
        is_bridge = False
        try:
            addr = a[0] if a else kw.get("address")
            if bridge_port > 0 and isinstance(addr, (tuple, list)) and len(addr) >= 2:
                if str(addr[0]) in ("127.0.0.1", "localhost") and int(addr[1]) == bridge_port:
                    is_bridge = True
        except Exception:
            pass
        # 远程连接若未传超时或为 _GLOBAL_DEFAULT_TIMEOUT，自动补齐 20s 建连超时
        a_list = list(a)
        if not is_bridge:
            if len(a_list) >= 2:
                if a_list[1] is None or a_list[1] is socket._GLOBAL_DEFAULT_TIMEOUT:
                    a_list[1] = 20.0
            elif kw.get("timeout") is None or kw.get("timeout") is socket._GLOBAL_DEFAULT_TIMEOUT:
                kw["timeout"] = 20.0
        s = _ORIG_CREATE_CONN(*a_list, **kw)
        if is_bridge:
            wrapped = _TrackedBridgeSocket(s)
            with _ACTIVE_TID_LOCK:
                _ACTIVE_SOCKS.add(wrapped)
                _BRIDGE_SOCKS.add(wrapped)
            return wrapped
        try:
            if s.gettimeout() is None:
                s.settimeout(30.0)
        except Exception:
            pass
        _LAST_IO_TS = time.monotonic()
        _IO_COUNT += 1
        with _ACTIVE_TID_LOCK:
            _ACTIVE_SOCKS.add(s)
        return s

    def _patched_urllib3_create_conn(*a, **kw):
        global _LAST_IO_TS, _IO_COUNT
        _check_abort()
        a_list = list(a)
        if len(a_list) >= 2:
            if a_list[1] is None or a_list[1] is socket._GLOBAL_DEFAULT_TIMEOUT:
                a_list[1] = 20.0
        elif kw.get("timeout") is None or kw.get("timeout") is socket._GLOBAL_DEFAULT_TIMEOUT:
            kw["timeout"] = 20.0
        s = _ORIG_URLLIB3_CREATE_CONN(*a_list, **kw)
        try:
            if s.gettimeout() is None:
                s.settimeout(30.0)
        except Exception:
            pass
        _LAST_IO_TS = time.monotonic()
        _IO_COUNT += 1
        with _ACTIVE_TID_LOCK:
            _ACTIVE_SOCKS.add(s)
        return s

    def _patched_req_request(self_sess, *a, **kw):
        global _NET_WAIT_SINCE, _NET_WAIT_COUNT, _NET_REQ_SEQ, _LAST_IO_TS, _IO_COUNT
        _check_abort()
        a_list = list(a)
        if len(a_list) >= 9:
            if a_list[8] is None:
                a_list[8] = (12.0, 30.0)
        elif kw.get("timeout") is None:
            kw["timeout"] = (12.0, 30.0)
        req_id = None
        now_t = time.monotonic()
        with _ACTIVE_TID_LOCK:
            if _RUN_GEN == my_gen:
                _NET_REQ_SEQ += 1
                req_id = _NET_REQ_SEQ
                _NET_ACTIVE_STARTS[req_id] = now_t
                _NET_WAIT_COUNT = len(_NET_ACTIVE_STARTS)
                _NET_WAIT_SINCE = min(_NET_ACTIVE_STARTS.values())
        try:
            resp = _ORIG_REQ_REQUEST(self_sess, *a_list, **kw)
            _LAST_IO_TS = time.monotonic()
            _IO_COUNT += 1
            return resp
        finally:
            if req_id is not None:
                with _ACTIVE_TID_LOCK:
                    if _RUN_GEN == my_gen:
                        _NET_ACTIVE_STARTS.pop(req_id, None)
                        _NET_WAIT_COUNT = len(_NET_ACTIVE_STARTS)
                        _NET_WAIT_SINCE = min(_NET_ACTIVE_STARTS.values()) if _NET_ACTIVE_STARTS else 0.0

    started = time.time()
    started_mono = time.monotonic()
    _LAST_EMIT_TS = started_mono
    _LAST_IO_TS = started_mono
    _LAST_SLEEP_TS = started_mono
    _SLEEP_UNTIL = 0.0
    _BRIDGE_WAIT_SINCE = 0.0
    _IO_COUNT = 0
    wd_stop = threading.Event()

    def _watchdog():
        triggered_reason = ""
        retries = 0
        bridge_recoveries = 0
        # 签名桥单次 RPC 阻塞达阈值（最多 45s）时，先尝试断开该阻塞连接让脚本自愈重试一次
        heal_threshold = max(2.0, min(45.0, idle_limit * 0.6)) if idle_limit >= 10 else max(1.0, idle_limit * 0.5)
        max_planned_sleep = max(idle_limit * 3.0, 600.0) if idle_limit > 0 else 0.0
        poll_interval = 0.5 if (0 < idle_limit <= 10 or 0 < max_limit <= 10) else 2.0

        while not wd_stop.wait(poll_interval):
            if _STOP_EVENT.is_set() or _RUN_GEN != my_gen:
                return
            if triggered_reason:
                retries += 1
                if retries <= 3:
                    _abort_active_script(triggered_reason, expected_gen=my_gen)
                else:
                    return
                continue
            if _SKIP_EVENT.is_set():
                return

            now_m = time.monotonic()

            # 可选硬上限（默认 0=不启用；仅当用户主动开启时生效）
            if max_limit > 0 and (now_m - started_mono) >= max_limit:
                triggered_reason = f"max_timeout_{max_limit}s"
                _emit(f"⚠️ [限时保护] {name} 已达用户设定的 {max_limit}s 上限，自动跳过以继续后续任务", touch_activity=False)
                skip_current(triggered_reason, expected_gen=my_gen)
                continue

            if idle_limit <= 0:
                continue

            # 若脚本正处于合理范围内的计划倒计时 sleep(N) 中，属于正常任务等待，绝不误判为卡死！
            if _SLEEP_UNTIL > 0 and now_m < (_SLEEP_UNTIL + 3.0) and (_SLEEP_UNTIL - now_m) <= max_planned_sleep:
                continue

            # 第一阶段：若签名桥单次 RPC 长时间无响应，先尝试自动重置卡死的桥接 Socket 让脚本自行重试
            if _BRIDGE_WAIT_SINCE > 0 and bridge_recoveries < 1 and (now_m - _BRIDGE_WAIT_SINCE) >= heal_threshold:
                bw = int(now_m - _BRIDGE_WAIT_SINCE)
                bridge_recoveries += 1
                _emit(f"⚠️ [智能诊断] {name} 签名桥单次响应阻塞 {bw}s，正在自动重置卡死连接以便脚本重试…", touch_activity=False)
                _reset_stalled_bridge_socks()
                continue

            # 第二阶段：综合判断【日志输出 + 网络/签名桥有效交互 + 计划等待结束】三路全部归零达 idle_limit 才判定为真卡死
            last_alive = max(_LAST_EMIT_TS, _LAST_IO_TS, _LAST_SLEEP_TS)
            if (now_m - last_alive) >= idle_limit:
                if _BRIDGE_WAIT_SINCE > 0:
                    cause = "签名桥持续无响应"
                elif _NET_WAIT_SINCE > 0:
                    cause = "网络接口持续无响应"
                else:
                    cause = "无日志输出且无网络/桥接交互"
                triggered_reason = f"smart_stall_{idle_limit}s"
                _emit(f"⚠️ [智能判定] {name} 已连续 {idle_limit}s {cause}（且非倒计时等待），判定卡死并自动跳过", touch_activity=False)
                skip_current(triggered_reason, expected_gen=my_gen)
                continue

    wd_thread = None
    if idle_limit > 0 or max_limit > 0:
        wd_thread = threading.Thread(target=_watchdog, name="jd-wd", daemon=True)
        wd_thread.start()

    rc = 0
    with _ACTIVE_TID_LOCK:
        _ACTIVE_TID = threading.get_ident()
    try:
        sys.stdout = out
        sys.stderr = err
        subprocess.run = _patched_run
        time.sleep = _patched_sleep
        socket.create_connection = _patched_create_conn
        atexit.register = _patched_atexit_register
        if _URLLIB3_CONN_MOD is not None and _ORIG_URLLIB3_CREATE_CONN is not None:
            _URLLIB3_CONN_MOD.create_connection = _patched_urllib3_create_conn
        if _REQ_MOD is not None and _ORIG_REQ_REQUEST is not None:
            _REQ_MOD.Session.request = _patched_req_request

        _emit(f"========== 开始运行 {name} ==========")
        if name == "jd_yjwc.py":
            _emit("[runner] 提示：请直接在 App「控制台」或「任务」页运行已勾选任务。")
            rc = 0
        else:
            main_mod = types.ModuleType("__main__")
            main_mod.__file__ = entry
            main_mod.__package__ = None
            sys.modules["__main__"] = main_mod
            sys.argv = [entry]
            runpy.run_path(entry, run_name="__main__")
            if _STOP_EVENT.is_set():
                rc = 130
            elif _SKIP_EVENT.is_set():
                rc = 124 if _TIMEOUT_REASON.startswith(("smart_stall", "idle_timeout", "max_timeout")) else 125
    except KeyboardInterrupt:
        wd_stop.set()
        with _ACTIVE_TID_LOCK:
            _ACTIVE_TID = None
        _clear_pending_async_exc()
        if _STOP_EVENT.is_set():
            _emit(f"[runner] {name} 已收到停止指令，立即中止", touch_activity=False)
            rc = 130
        elif _TIMEOUT_REASON.startswith(("smart_stall", "idle_timeout", "max_timeout")):
            _emit(f"[runner] {name} 因智能判定卡死/限时已自动跳过 ({_TIMEOUT_REASON})", touch_activity=False)
            rc = 124
        else:
            _emit(f"[runner] {name} 已手动跳过，继续执行下一个脚本", touch_activity=False)
            rc = 125
    except SystemExit as exc:
        wd_stop.set()
        with _ACTIVE_TID_LOCK:
            _ACTIVE_TID = None
        _clear_pending_async_exc()
        if _STOP_EVENT.is_set():
            rc = 130
        elif _SKIP_EVENT.is_set():
            rc = 124 if _TIMEOUT_REASON.startswith(("smart_stall", "idle_timeout", "max_timeout")) else 125
        else:
            code = exc.code
            if code is None:
                rc = 0
            elif isinstance(code, int):
                rc = code
            else:
                _emit(str(code))
                rc = 1
    except BaseException:
        wd_stop.set()
        with _ACTIVE_TID_LOCK:
            _ACTIVE_TID = None
        _clear_pending_async_exc()
        if _STOP_EVENT.is_set():
            _emit(f"[runner] {name} 已收到停止指令，立即中止", touch_activity=False)
            rc = 130
        elif _SKIP_EVENT.is_set():
            if _TIMEOUT_REASON.startswith(("smart_stall", "idle_timeout", "max_timeout")):
                _emit(f"[runner] {name} 因智能判定卡死/限时已强制断开并跳过 ({_TIMEOUT_REASON})", touch_activity=False)
                rc = 124
            else:
                _emit(f"[runner] {name} 已手动跳过", touch_activity=False)
                rc = 125
        else:
            traceback.print_exc()
            rc = 1
    finally:
        # 无论是否遭遇二次异步 KeyboardInterrupt，必须保证全部清理与全局钩子恢复 100% 完成
        for _clean_try in range(2):
            try:
                wd_stop.set()
                with _ACTIVE_TID_LOCK:
                    _ACTIVE_TID = None
                    leaked_socks = list(_ACTIVE_SOCKS)
                    _ACTIVE_SOCKS.clear()
                    _BRIDGE_SOCKS.clear()
                    _NET_ACTIVE_STARTS.clear()
                    _NET_WAIT_COUNT = 0
                    _NET_WAIT_SINCE = 0.0
                _clear_pending_async_exc()
                if wd_thread is not None:
                    try:
                        wd_thread.join(timeout=1.5)
                    except BaseException:
                        pass
                for s in leaked_socks:
                    _close_sock_safe(s)
                for fn, fa, fkw in reversed(script_atexit_callbacks):
                    try:
                        fn(*fa, **fkw)
                    except BaseException:
                        pass
                script_atexit_callbacks.clear()
                _SLEEP_UNTIL = 0.0
                _BRIDGE_WAIT_SINCE = 0.0
                try:
                    out.flush()
                    err.flush()
                except BaseException:
                    pass
                subprocess.run = _ORIG_SUB_RUN
                time.sleep = _ORIG_SLEEP
                socket.create_connection = _ORIG_CREATE_CONN
                atexit.register = _ORIG_ATEXIT_REGISTER
                if _URLLIB3_CONN_MOD is not None and _ORIG_URLLIB3_CREATE_CONN is not None:
                    _URLLIB3_CONN_MOD.create_connection = _ORIG_URLLIB3_CREATE_CONN
                if _REQ_MOD is not None and _ORIG_REQ_REQUEST is not None:
                    _REQ_MOD.Session.request = _ORIG_REQ_REQUEST
                sys.stdout = old_out
                sys.stderr = old_err
                if old_main is not None:
                    sys.modules["__main__"] = old_main
                else:
                    sys.modules.pop("__main__", None)
                sys.argv = old_argv
                sys.path[:] = path_snapshot
                try:
                    os.chdir(cwd_snapshot)
                except BaseException:
                    pass
                # 差量恢复环境变量，避免 os.environ.clear() 在多线程 Android JVM/WebView 中短暂清空 PATH/ANDROID_* 等系统变量
                for _ek in list(os.environ.keys()):
                    if _ek not in env_snapshot:
                        os.environ.pop(_ek, None)
                for _ek, _ev in env_snapshot.items():
                    if os.environ.get(_ek) != _ev:
                        os.environ[_ek] = _ev
                root_logger.handlers[:] = log_handlers_snapshot
                root_logger.setLevel(log_level_snapshot)
                _SKIP_EVENT.clear()
                _TIMEOUT_REASON = ""
                try:
                    gc.collect()
                except BaseException:
                    pass
                break
            except KeyboardInterrupt:
                _clear_pending_async_exc()
                continue

    elapsed = time.time() - started
    _emit(f"========== 运行结束 {name} 退出码={rc} 耗时={elapsed:.1f}s ==========")
    return int(rc)
