# -*- coding: utf-8 -*-
'''
new Env('流感季守护');
28 9 * * * jd_lgjsh.py
版本：20261202
'''
"""
流感季守护：每个号给好友助力一次，再签到、浏览会场和商品。不抽奖，不兑换。

数据来自 流感季守护.har（2026-11-23）。
页面 https://pro.m.jd.com/mall/active/22waCSVVgE7bZ2PNR8EcuphmZAHd/index.html
业务在 gm-live-rc.isvjcloud.com/jd-h5-health-flupaly-backend-c/basic-client/api。
请求体和返回的 data 用固定 AES-128-CBC。密钥 yFLlWKWsfAMRoJAT，向量 dnivALWrCBWombcK。
登录之后的请求带 X-GM-SIGNATURE，密钥是 1234567890abcdef。

1. 活动  GET /activity/getActivityInfo
2. 登录  POST /user/login
   登录票是页面里的 requestIsvToken，地址固定为 https://midea-guanmei-isv.isvjcloud.com。
   脚本用 api.m.jd.com 的 isvObfuscator 换同一张票。
3. 用户  POST /user/getUserInfo
4. 助力  POST /user/inviteUser
   body 带好友的 inviteCode。每个号助力一次。和自己的邀请码相同就跳过。没成功也继续做任务。
5. 任务  GET /task/getTaskList、POST /task/doTask
   doTask 的 code 是任务 id。
   签到直接完成。浏览先打开链接或商品，离开活动页的时间要超过配置的秒数，再多等 2 秒后完成。
   逛逛好物、学习知识按配置里的目标轮流打开，做到上限为止。
   邀请守护人由其他号助力，自己不发分享。添加药师微信、防护指数自测只打印后跳过。

不做抽奖 /prize/lottery，也不做兑换 /prize/exchange。
好友的邀请码在 author_invite.py。
登录票从活动页里的浏览器去换。活动请求直接发。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import hashlib
import json
import random
import subprocess
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from account_common import apply_device, carried_earnings, pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from proxy_pool import HotSkip, pool
from task_common import compact, float_int, open_venue, titled

PAGE_ID = "22waCSVVgE7bZ2PNR8EcuphmZAHd"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html?has_native=0&hideNavi=1"
HOST = "https://gm-live-rc.isvjcloud.com/jd-h5-health-flupaly-backend-c/basic-client/api/"
ISV_URL = "https://midea-guanmei-isv.isvjcloud.com"
# isvObfuscator 的 sv=111 签名串末尾这一段。页面里的 requestIsvToken 走京东 App，脚本用同一张票。
SIGN_KEY = "12aea658f76e453faf803d15c40a72e0"
AES_KEY = "yFLlWKWsfAMRoJAT"
AES_IV = "dnivALWrCBWombcK"
GM_SECRET = "1234567890abcdef"
HOT_LIMIT = 3
BROWSE_EXTRA = 2
BROWSE_CODES = {"browseGoods", "browseKnowledge", "browse_url", "browse_sku"}
SKIP_REASON = {
    "invite": "由其他账号助力",
    "join": "需要添加微信",
    "test": "需要答题",
}
_AES_JS = r"""
const crypto = require("crypto");
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const key = Buffer.from(input.key, "utf8");
const iv = Buffer.from(input.iv, "utf8");
if (input.decrypt) {
  const decipher = crypto.createDecipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    decipher.update(Buffer.from(input.data, "hex")),
    decipher.final(),
  ]).toString("utf8"));
} else {
  const cipher = crypto.createCipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    cipher.update(Buffer.from(input.data, "utf8")),
    cipher.final(),
  ]).toString("base64"));
}
"""


def aes_box(data: str, decrypt: bool) -> str:
    """和页面 CryptoJS 一样：AES-128-CBC、PKCS7。加密结果是 base64，返回的 data 是 hex。"""
    try:
        done = subprocess.run(
            ["node", "-e", _AES_JS],
            input=json.dumps({"data": data, "key": AES_KEY, "iv": AES_IV, "decrypt": decrypt}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError(f"加密失败: {exc}") from exc
    if done.returncode != 0 or not (done.stdout or ""):
        detail = (done.stderr or done.stdout or "").strip()
        raise ApiError(f"加密失败: {detail[:180]}")
    return done.stdout


def signature(body: Dict[str, Any], open_id: str) -> str:
    """按字段名排序拼接非空值，再用 openId 和固定密钥做 MD5。"""
    pairs: Dict[str, str] = {}
    for name, value in body.items():
        if value is None or value == "":
            continue
        if isinstance(value, (dict, list)):
            pairs[name] = compact(value)
        else:
            pairs[name] = str(value)
    joined = "".join(name + pairs[name] for name in sorted(pairs))
    raw = f"{open_id}[{GM_SECRET}{joined}{GM_SECRET}]{open_id}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def query_text(body: Dict[str, Any]) -> str:
    """GET 只加密非对象字段，按字段名排序拼成 key=value。"""
    names = sorted(name for name, value in body.items() if not isinstance(value, (dict, list)) and value is not None and value != "")
    return "&".join(f"{name}={body[name]}" for name in names)


def sku_url(sku: str) -> str:
    return "https://item.m.jd.com/product/" + sku + ".html"


def targets_of(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = config.get("config")
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows:
        if isinstance(row, dict) and row.get("value") not in (None, ""):
            found.append(row)
    return found


class FluGuard:
    def __init__(self, cookie: str):
        apply_device(self)
        self.cookie = cookie
        self.beans = carried_earnings()[0]
        self.activity_id = 0
        self.activity_no = ""
        self.token = ""
        self.open_id = ""
        self.invite_code = ""
        self.score = 0
        self.configs: Dict[int, Dict[str, Any]] = {}
        self._offset = 0
        self._hot = 0
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def run(self) -> None:
        ready = False
        try:
            self.prepare()
            ready = True
            from author_tasks import author_open

            if author_open("流感季守护", True):
                self.assist()
            self.tasks()
            print(f"当前守护值：{self.score}")
        finally:
            self.close()
            if ready:
                print(f"账号收益：京豆🥔 x{self.beans}")
                save_script_earnings(self.cookie, self.beans)

    def prepare(self) -> None:
        self._bridge = EdgeBridge(self.user_agent, PAGE, headless="接口会被判定为失败")
        self._read("GET", "/activity/getServicTimestamp", {}, sign=False)
        info = self._read("GET", "/activity/getActivityInfo", {"containerId": 1}, sign=False)
        if not isinstance(info, dict):
            raise ApiError("活动信息获取失败")
        self.activity_id = float_int(info.get("activityId"))
        self.activity_no = str(info.get("activityNo") or "")
        if not self.activity_id or not self.activity_no:
            raise ApiError("活动信息获取失败")
        self._load_config(info.get("configUi"))
        logged = self._read("POST", "/user/login", self._login_body(self._isv_token()), sign=False)
        if not isinstance(logged, dict):
            raise ApiError("登录失败")
        self.token = str(logged.get("token") or "")
        self.open_id = str(logged.get("openId") or "")
        if not self.token or not self.open_id:
            raise ApiError("登录失败")
        self.close()
        user = self._read("POST", "/user/getUserInfo", {"jdRiskParamsDto": self._device()})
        if isinstance(user, dict):
            self.invite_code = str(user.get("inviteCode") or "")
            self.score = float_int(user.get("score"))

    def _load_config(self, raw: Any) -> None:
        if isinstance(raw, str) and raw:
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = {}
        general = raw.get("GENERAL") if isinstance(raw, dict) else None
        index = general.get("index") if isinstance(general, dict) else None
        rows = index.get("taskConfig") if isinstance(index, dict) else None
        if not isinstance(rows, list):
            return
        for row in rows:
            if isinstance(row, dict) and row.get("id") is not None:
                self.configs[float_int(row.get("id"))] = row

    def _device(self) -> Dict[str, Any]:
        model = str(getattr(self, "profile").d_model or "-1")
        return {
            "model": model,
            "uuid": str(self.uuid or "-1"),
            "envInfo": "",
            "jsVersion": "-1",
            "referer": PAGE,
            "clientType": "h5",
            "flowType": "1",
            "clientVersion": "-1",
            "osVersion": str(getattr(self, "profile").os_version or "-1"),
        }

    def _login_body(self, code: str) -> Dict[str, Any]:
        device = self._device()
        return {
            "activityId": self.activity_id,
            "activityUrlId": 0,
            "activityNo": self.activity_no,
            "code": code,
            "device": compact(device),
            "phoneModel": device["model"],
            "deviceId": device["uuid"],
            "referUrl": PAGE,
            "envInfo": "",
            "jsVersion": "-1",
            "client": "h5",
            "clientVersion": "-1",
            "osVersion": device["osVersion"],
        }

    def _isv_token(self) -> str:
        body = json.dumps({"url": ISV_URL, "id": ""}, separators=(",", ":"))
        plain = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": "wh5",
            "clientVersion": "1.0.0",
            "appid": "babelh5",
        }
        token = self._token_from(plain)
        if token:
            return token
        client = "apple"
        version = self.profile.client_version or "10.1.4"
        device = self.uuid or "".join(random.choice("0123456789abcdef") for _ in range(40))
        stamp = str(int(time.time() * 1000))
        raw = "&".join(
            [
                "functionId=isvObfuscator",
                f"body={body}",
                f"uuid={device}",
                f"client={client}",
                f"clientVersion={version}",
                f"st={stamp}",
                "sv=111",
                SIGN_KEY,
            ]
        )
        signed = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": client,
            "clientVersion": version,
            "uuid": device,
            "st": stamp,
            "sv": "111",
            "sign": hashlib.md5(raw.encode("utf-8")).hexdigest(),
        }
        token = self._token_from(signed)
        if token:
            return token
        raise ApiError("登录票获取失败")

    def _token_from(self, form: Dict[str, str]) -> str:
        if self._bridge is None:
            raise ApiError("登录票获取失败")
        posted = pool.attempt(
            lambda: self._bridge.browser_post(
                "https://api.m.jd.com/client.action?functionId=isvObfuscator",
                form,
                self.cookie,
            ),
            watch_hot=True,
        )
        text = str(posted.get("text") or "")
        if int(posted.get("status") or 0) != 200 or not text:
            return ""
        try:
            data = json.loads(text)
        except ValueError:
            return ""
        if not isinstance(data, dict):
            return ""
        token = str(data.get("token") or "")
        nested = data.get("data")
        if not token and isinstance(nested, dict):
            token = str(nested.get("token") or "")
        if token.startswith("AA"):
            return token
        return ""

    def assist(self) -> None:
        from author_tasks import author_code, note_author_assist

        code = author_code()

        pin = self.profile.pt_pin
        if not code:
            print("跳过 助力：没有好友邀请码")
            note_author_assist("流感季守护", pin, "skip", "没有好友邀请码")
            return
        if self.invite_code and self.invite_code == code:
            print("跳过 助力：不助力自己")
            note_author_assist("流感季守护", pin, "self", "不助力自己")
            return
        try:
            result = self._read("POST", "/user/inviteUser", {"inviteCode": code})
        except HotSkip:
            raise
        except ApiError as exc:
            print(f"助力 好友失败: {exc}")
            note_author_assist("流感季守护", pin, "fail", str(exc))
            return
        inner = result.get("code") if isinstance(result, dict) else None
        if inner not in (None, 200, "200"):
            message = ""
            if isinstance(result, dict):
                message = str(result.get("message") or result.get("msg") or inner)
            print(f"助力 好友失败: {message or inner}")
            note_author_assist("流感季守护", pin, "fail", message or str(inner or "失败"))
            return
        print("助力 好友：已完成")
        note_author_assist("流感季守护", pin, "ok", "已完成")

    def tasks(self) -> None:
        listed = self._task_list()
        for task in listed:
            if not isinstance(task, dict):
                continue
            try:
                self._one_task(task)
            except HotSkip:
                raise
            except ApiError as exc:
                print(exc)

    def _one_task(self, task: Dict[str, Any]) -> None:
        task_id = float_int(task.get("id"))
        config = self.configs.get(task_id) or {}
        kind = str(config.get("code") or task.get("taskType") or "")
        name = str(task.get("name") or config.get("name") or "任务")
        limit = max(float_int(task.get("totalCompletableCount")), 1)
        done = float_int(task.get("completedCount"))
        if done >= limit:
            return
        if kind in SKIP_REASON:
            print(f"跳过 {name}：{SKIP_REASON[kind]}")
            return
        if kind == "sign":
            self._read("POST", "/task/doTask", {"code": task_id})
            print("签到：已完成")
            self._refresh_score()
            return
        if kind not in BROWSE_CODES:
            print(f"跳过 {name}：{kind or '未知类型'}")
            return
        wait = float_int(config.get("duration")) or 5
        while done < limit:
            url = self._browse_url(kind, config, done)
            if not url:
                print(f"{titled('浏览', name)}：没有可打开的链接")
                return
            title = titled("浏览", name)
            if limit > 1:
                title = f"{title}({done + 1}/{limit})"
            open_venue(url, self.user_agent, self.cookie, PAGE, 20)
            pause(wait + BROWSE_EXTRA, title)
            self._read("POST", "/task/doTask", {"code": task_id})
            print(f"{title}：已完成")
            fresh = self._find_task(task_id)
            latest = float_int(fresh.get("completedCount")) if fresh else done + 1
            if latest <= done:
                break
            done = latest
        self._refresh_score()

    def _browse_url(self, kind: str, config: Dict[str, Any], done: int) -> str:
        if kind == "browse_url":
            return str(config.get("url") or "")
        if kind == "browse_sku":
            sku = str(config.get("sku") or "")
            return sku_url(sku) if sku else ""
        rows = targets_of(config)
        if not rows:
            return ""
        row = rows[done % len(rows)]
        value = str(row.get("value") or "")
        if kind == "browseGoods":
            return sku_url(value)
        return value

    def _task_list(self) -> List[Dict[str, Any]]:
        listed = self._read("GET", "/task/getTaskList", {})
        if not isinstance(listed, list):
            raise ApiError("任务列表获取失败")
        return [row for row in listed if isinstance(row, dict)]

    def _find_task(self, task_id: int) -> Optional[Dict[str, Any]]:
        for row in self._task_list():
            if float_int(row.get("id")) == task_id:
                return row
        return None

    def _refresh_score(self) -> None:
        user = self._read("POST", "/user/getUserInfo", {"jdRiskParamsDto": self._device()})
        if isinstance(user, dict):
            self.score = float_int(user.get("score"))

    def _now(self) -> int:
        return int(time.time() * 1000) + self._offset

    def _headers(self, body: Dict[str, Any], sign: bool) -> Dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://pro.m.jd.com",
            "Referer": "https://pro.m.jd.com/",
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = self.token
        if sign:
            if not self.open_id:
                raise ApiError("登录状态失效")
            headers["X-GM-SIGNATURE"] = signature(body, self.open_id)
        return headers

    def _read(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, sign: bool = True) -> Any:
        payload = dict(payload or {})
        for _ in range(6):
            body = {name: value for name, value in payload.items() if value is not None and value != ""}
            body["timestamp"] = self._now()
            headers = self._headers(body, sign)
            if method == "GET":
                headers.pop("Content-Type", None)
                key = aes_box(query_text(body), False)
                url = HOST + path + "?key=" + quote(key, safe="")
                kwargs: Dict[str, Any] = {"headers": headers, "timeout": 20, "plain": True}
                response = pool.request("get", url, **kwargs)
            else:
                raw = compact({"key": aes_box(compact(body), False)}).encode("utf-8")
                url = HOST + path
                response = pool.request("post", url, headers=headers, data=raw, timeout=20, plain=True)
            text = getattr(response, "text", "") or ""
            try:
                data = json.loads(text or "{}")
            except ValueError as exc:
                raise ApiError(f"{path}失败: 返回不是 JSON") from exc
            if not isinstance(data, dict):
                raise ApiError(f"{path}失败: 返回不是 JSON")
            opened = self._open(data)
            shown = compact(opened) if opened is not None else text
            if "火爆" in shown or "火爆" in text:
                self._hot += 1
                print(f"活动火爆（连续 {self._hot}/{HOT_LIMIT}）")
                if self._hot >= HOT_LIMIT:
                    raise HotSkip(f"连续火爆 {HOT_LIMIT} 次，跳过当前账号")
                pool.refresh("活动火爆，更换代理")
                time.sleep(5)
                continue
            self._hot = 0
            code = data.get("code")
            if code not in (200, "200", None):
                message = str(data.get("message") or "失败")
                raise ApiError(f"{path}失败: {message}", code, data)
            if path == "/activity/getServicTimestamp":
                self._sync_clock(opened)
            return opened
        raise ApiError(f"{path}失败")

    def _sync_clock(self, opened: Any) -> None:
        value = opened
        if isinstance(opened, dict):
            value = opened.get("timestamp") or opened.get("serverTime") or opened.get("time") or opened.get("now")
        server = float_int(value)
        if server <= 0:
            return
        if server < 10**12:
            server *= 1000
        self._offset = server - int(time.time() * 1000)

    def _open(self, data: Dict[str, Any]) -> Any:
        inner = data.get("data")
        if not isinstance(inner, str) or not inner:
            return inner
        plain = aes_box(inner, True)
        if not plain:
            return None
        try:
            return json.loads(plain)
        except ValueError:
            return plain


def main() -> None:
    def start(cookie: str) -> None:
        guard = FluGuard(cookie)
        try:
            guard.run()
        finally:
            guard.close()

    run_main(
        start,
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="不抽奖,需要换东西还是抽奖自己决定,入口https://u.jd.com/o6kSzl6",
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
