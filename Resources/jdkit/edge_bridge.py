# -*- coding: utf-8 -*-
"""签名浏览器和接口请求。各活动脚本共用，青龙不要给这个文件加定时任务。

安卓版：不再启动 node + Chromium，而是通过本机 127.0.0.1 的 JD_BRIDGE_PORT
端口，把同样的 JSON 行协议交给 App 内置的 WebView 签名桥（Java 端）。
操作名、入参、返回格式与原 utils/farm_edge_sign.js 完全一致。
"""

import json
import os
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import requests

from proxy_pool import pool
from account_common import REQUEST_GAP_SECONDS, ROOT_DIR, in_author_task, pause

EDGE_SIGN_SCRIPT = os.path.join(ROOT_DIR, "utils", "farm_edge_sign.js")
HEADLESS_TIP = "请安装虚拟显示和字体: apk add --no-cache xvfb ttf-freefont font-noto"
DEFAULT_PAGE = (
    "https://pro.m.jd.com/mall/active/42HV4J3Q87B2xFQMJk81PCc1mEs3/index.html"
    "?hdFrom=homePage&babelChannel=ttt6&linkTag=dongdongnongchang"
)
_PASS_ENV = (
    "FARM_SCREEN",
    "FARM_DESKTOP",
    "FARM_WEBGL",
    "FARM_LANDSCAPE",
    "FARM_VIEW_HEIGHT",
    "FARM_SNIFF",
)


def _bridge_env() -> Dict[str, str]:
    """只把签名桥需要的几个变量带过去，不带整段 JD_COOKIE。"""
    env: Dict[str, str] = {}
    for key in _PASS_ENV:
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


class ApiError(RuntimeError):
    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class H5stError(RuntimeError):
    """签名浏览器出错，或没有返回 h5st。"""


class _ClosedProc:
    """兼容脚本里把 bridge.proc 当 Popen 用的地方（poll/wait/kill）。"""

    returncode = 0

    def poll(self) -> int:
        return 0

    def wait(self, timeout: Optional[float] = None) -> int:
        return 0

    def kill(self) -> None:
        return None


class EdgeBridge:
    """一个账号一个签名会话。page 是打开的活动页，签名和页面请求都在这个页面里。

    user_agent 为 None 时不带手机 UA，用电脑页面。headless 只影响提示文案。
    """

    def __init__(
        self,
        user_agent: Optional[str],
        page: Optional[str] = None,
        cookie: Optional[str] = None,
        extra_env: Optional[Dict[str, str]] = None,
        headless: Optional[str] = "接口会被判定为 405",
    ):
        env = _bridge_env()
        env["FARM_UA"] = user_agent or ""
        env["FARM_PAGE"] = page or env.get("FARM_PAGE") or DEFAULT_PAGE
        env["FARM_COOKIE"] = cookie or ""
        for key, value in (extra_env or {}).items():
            env[str(key)] = "" if value is None else str(value)
        pool.install_browser(env)
        started = time.perf_counter()
        self._closed = False
        self._sock: Optional[socket.socket] = None
        self._rfile = None
        self._wfile = None
        self.proc: Any = _ClosedProc()
        port = int(os.environ.get("JD_BRIDGE_PORT") or "0")
        if port <= 0:
            raise H5stError("签名桥端口未配置（JD_BRIDGE_PORT）")
        try:
            self._sock = socket.create_connection(("127.0.0.1", port), timeout=30)
            self._sock.settimeout(None)
            self._rfile = self._sock.makefile("r", encoding="utf-8", errors="replace", newline="\n")
            self._wfile = self._sock.makefile("w", encoding="utf-8", errors="replace", newline="\n")
            self._send({"op": "init", "env": env})
            ready = self._read()
        except Exception:
            self.close()
            raise
        if not ready.get("ready"):
            self.close()
            raise H5stError(str(ready.get("error") or "签名浏览器没有启动"))
        elapsed = time.perf_counter() - started
        if not in_author_task():
            print(f"签名浏览器准备完成，用时 {elapsed:.1f} 秒")
        if ready.get("headless") and headless:
            print(f"签名浏览器在无头模式，{headless}。{HEADLESS_TIP}")

    def _send(self, payload: Dict[str, Any]) -> None:
        if self._wfile is None:
            raise H5stError("签名浏览器输入已关闭")
        try:
            self._wfile.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
            self._wfile.flush()
        except OSError as exc:
            raise H5stError(f"签名浏览器已断开: {exc}") from exc

    def _read(self) -> Dict[str, Any]:
        if self._rfile is None:
            raise H5stError("签名浏览器未连接")
        try:
            line = self._rfile.readline()
        except OSError as exc:
            raise H5stError(f"签名浏览器读取失败: {exc}") from exc
        if not line:
            raise H5stError("签名浏览器已断开")
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise H5stError(f"签名浏览器返回无法解析: {line[:200]}") from exc
        if not isinstance(data, dict):
            raise H5stError(f"签名浏览器返回异常: {data!r}")
        return data

    def ask(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self._closed:
            raise H5stError("签名浏览器输入已关闭")
        self._send(payload)
        data = self._read()
        if data.get("error"):
            raise H5stError(str(data["error"]))
        return data

    def sign(
        self,
        function_id: str,
        body: str,
        app_id: str,
        appid: str,
        client: str = "",
        client_version: str = "",
        t: str = "",
    ) -> str:
        """h5st 5.3。app_id 是签名用的 appId，appid 是表单里的 appid。"""
        data = self.ask(
            {
                "functionId": function_id,
                "appId": app_id,
                "appid": appid,
                "client": client,
                "clientVersion": client_version,
                "body": body,
                "t": t,
            }
        )
        h5st = str(data.get("h5st") or "")
        if h5st.count(";") < 5 or ";5.3;" not in h5st:
            raise H5stError(f"签名浏览器没有返回 h5st 5.3: {h5st[:200]}")
        return h5st

    def browser_post(
        self,
        url: str,
        form: Dict[str, str],
        cookie: str,
        method: str = "POST",
        raw: str = "",
    ) -> Dict[str, Any]:
        """从页面里发请求，返回 status、text、wl。raw 有内容时按原文发出，不再拼表单。"""
        payload: Dict[str, Any] = {"op": "fetch", "url": url, "form": form, "cookie": cookie, "method": method}
        if raw:
            payload["raw"] = raw
        return self.ask(payload)

    def aar(self, payload: Dict[str, Any]) -> Dict[str, str]:
        """金融网关的 AAR 签名。"""
        data = self.ask({"op": "aar", "payload": payload})
        signature = str(data.get("signature") or "")
        if not signature:
            raise H5stError(f"金融签名失败: {data}")
        return {
            "nonce": str(data.get("nonce") or ""),
            "signData": str(data.get("signData") or ""),
            "signature": signature,
        }

    def eval_js(self, source: str) -> Any:
        return self.ask({"op": "eval", "source": source}).get("value")

    def goto(self, url: str, marker: str = "") -> None:
        """在当前浏览器里打开京东活动页，地址里出现 marker 才算打开。"""
        self.ask({"op": "goto", "url": url, "marker": marker})

    def open_page(self, url: str, wait: int = 2000) -> None:
        """打开金融页面并停留 wait 毫秒。"""
        self.ask({"op": "open", "url": url, "wait": wait})

    def listen(self, url: str, match: str, cookie: str, wait: int = 10000) -> Dict[str, Any]:
        """打开金融页面，等页面自己发出地址里带 match 的 POST，返回它的 status 和 text。"""
        return self.ask({"op": "listen", "url": url, "match": match, "cookie": cookie, "wait": wait})

    def sniff(self, url: str, cookie: str, wait: int = 6000) -> List[Dict[str, Any]]:
        """打开页面后收集页面发出的接口和返回。需要启动时带 FARM_SNIFF=1。"""
        rows = self.ask({"op": "sniff", "url": url, "cookie": cookie, "wait": wait}).get("rows") or []
        return rows if isinstance(rows, list) else []

    def page_info(self) -> Dict[str, Any]:
        return self.ask({"op": "page"})

    def eid(self) -> str:
        """网页设备令牌。"""
        token = str(self.ask({"op": "eid"}).get("eid") or "")
        if not token or token.startswith("__empty__"):
            raise H5stError(f"没有拿到网页设备令牌: {token[:180]}")
        return token

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._wfile is not None:
                self._send({"op": "close"})
        except Exception:
            pass
        for name in ("_wfile", "_rfile", "_sock"):
            obj = getattr(self, name, None)
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass
            setattr(self, name, None)
        self.proc = _ClosedProc()


Sent = Union[Tuple[int, str], Tuple[int, str, str]]


def page_send(
    bridge: EdgeBridge,
    url: str,
    form: Dict[str, str],
    cookie: str,
    method: str = "POST",
    raw: str = "",
    *,
    watch_hot: bool = True,
) -> Tuple[int, str, str]:
    """从浏览器页面发请求，返回状态码、正文和 x-api-wl-message。"""
    posted = pool.attempt(
        lambda: bridge.browser_post(url, form, cookie, method, raw),
        watch_hot=watch_hot,
    )
    return int(posted.get("status") or 0), str(posted.get("text") or ""), str(posted.get("wl") or "")


def request_json(
    label: str,
    send: Callable[[int], Sent],
    retries: int,
    *,
    network_retry: bool = True,
    zero_retry: bool = True,
    http_prefix: str = "",
    http_note: Optional[Callable[[str], str]] = None,
    check: Optional[Callable[[Dict[str, Any], int], Optional[str]]] = None,
    gap: float = REQUEST_GAP_SECONDS,
) -> Dict[str, Any]:
    """发请求直到拿到 JSON 对象。

    send(attempt) 返回 (状态码, 正文) 或 (状态码, 正文, wl)。5xx、网络错误、页面请求失败按次数退避重试，其他非 200 直接抛错。
    页面请求失败是浏览器 fetch 没拿到响应，例如 Failed to fetch。直连时没有代理可换，也在这里重试，并重新签名。
    network_retry 为 False 时网络错误和页面请求失败直接往外抛。zero_retry 为 False 时状态码 0 当普通非 200。
    http_note(wl) 返回接在状态码后面的说明。check(data, attempt) 返回字符串表示这次要重试，打印这段文字。
    成功后停 gap 秒。
    """
    last_error: Optional[BaseException] = None
    for attempt in range(1, retries + 1):
        try:
            sent = send(attempt)
        except requests.RequestException as exc:
            if not network_retry:
                raise
            last_error = exc
            print(f"[重试 {attempt}/{retries}] {label} 网络错误: {exc}")
            time.sleep(min(2 * attempt, 6))
            continue
        except H5stError as exc:
            if not network_retry or "页面请求失败" not in str(exc):
                raise
            last_error = exc
            detail = str(exc).splitlines()[0]
            print(f"[重试 {attempt}/{retries}] {label} {detail}")
            time.sleep(min(2 * attempt, 6))
            continue
        status, text = int(sent[0] or 0), str(sent[1] or "")
        note = http_note(str(sent[2] if len(sent) > 2 else "")) if http_note else ""
        if status >= 500 or (zero_retry and status == 0):
            last_error = ApiError(f"HTTP {status}", status, text[:300])
            print(f"[重试 {attempt}/{retries}] {label} HTTP {status}")
            time.sleep(min(2 * attempt, 6))
            continue
        if status != 200:
            raise ApiError(f"{http_prefix}HTTP {status}{note}: {text[:300]}", status)
        try:
            data = json.loads(text)
        except ValueError as exc:
            last_error = exc
            print(f"[重试 {attempt}/{retries}] {label} 响应不是 JSON")
            time.sleep(1)
            continue
        if not isinstance(data, dict):
            raise ApiError(f"响应格式异常: {data!r}")
        if check is not None:
            retry = check(data, attempt)
            if retry is not None:
                print(f"[重试 {attempt}/{retries}] {label} {retry}")
                time.sleep(min(2 * attempt, 6))
                continue
        if gap:
            pause(gap)
        return data
    if isinstance(last_error, H5stError):
        raise H5stError(f"{label} 重试 {retries} 次后仍失败: {last_error}")
    raise ApiError(f"{label} 重试 {retries} 次后仍失败: {last_error}")