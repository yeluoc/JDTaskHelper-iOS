# -*- coding: utf-8 -*-
"""京东金融 ms.jr.jd.com 网关一类活动的请求基础。导入名是 task_finance。

金融页面（u.jr.jd.com、member.jr.jd.com）的接口都走 ms.jr.jd.com，表单只有 reqData，里面是 JSON 业务参数。
要签名的接口先让页面里的 AAR2 签一段参数，再把 nonce、signature、signData 放进 reqData。
签名和请求都从金融页里的浏览器发出。外层 resultCode 是 0/0000，业务数据在 resultData。

阅读任务走 /gw/generic/mission/h5/m/，GET 带 reqData：
1. 查阅读    queryMissionReceiveAfterStatus
2. 接阅读    receiveMission
3. 交阅读    finishReadMission          AAR2 签 missionId、readTime、PIN

赚京豆的浏览任务走 /gw2/generic/Mission/h5/m/，POST 原文 JSON。
自动连做的用新接口，签的内容和阅读一样，正文不带 signData：
1. 查浏览    queryReadMissionExtV3       AAR2 签 missionId、PIN，正文带 signData
2. 开始浏览  startReadMissionV3
3. 交浏览    finishReadAndAwardV3
4. 下一个    queryNextBrowseMissionAndReceiveV3   用交浏览的同一份签名

在用的脚本：jd_jrby.py（京融捕鱼）、jd_jrdl.py（金融集电量）、jd_jrld.py（金融领豆）、jd_jrzd.py（金融赚京豆）。
"""

import hashlib
import re
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

from account_common import account_name, apply_device, carried_earnings, require_wg_token
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, page_send, request_json
from task_common import as_int, compact, float_int

GW = "https://ms.jr.jd.com"
MISSION = GW + "/gw/generic/mission/h5/m/"
FINANCE_VERSION = "8.2.90"
READ_VERSION = "1.1.0"
BROWSE_VERSION = "2.2.4"
BROWSE_APP = "jrmission"
BROWSE_API = "/gw2/generic/Mission/h5/m/"
BROWSE_QUERY = "qHGBfJAypy"
BROWSE_START = "jBJHOIrRhm"
BROWSE_FINISH = "EaGIdTGDdn"
BROWSE_NEXT = "iYhVPTDdcH"
HEADLESS = "接口会被判定为 403"


def short_eid(token: str) -> str:
    """金融接口的 eid：去掉 jdd03 前缀，截到 AAAA 之前。"""
    eid = token[5:] if token.startswith("jdd03") else token
    return eid.split("AAAA", 1)[0]


def token_fp(token: str) -> str:
    return hashlib.md5(token.encode("utf-8")).hexdigest()


def bean_count(text: str) -> int:
    matched = re.search(r"(\d+)\s*京豆", text or "")
    return float_int(matched.group(1)) if matched else 0


def read_target(link: str) -> Tuple[str, int, str]:
    """浏览任务链接里的 missionId、readTime、channelCode。"""
    query = parse_qs(urlsplit(link).query)
    mission_id = (query.get("missionId") or [""])[0]
    seconds = max(as_int((query.get("readTime") or ["8"])[0], 8), 1)
    channel = (query.get("channelCode") or [""])[0]
    return mission_id, seconds, channel


def _fail(label: str, message: str, code: Any, data: Dict[str, Any]) -> None:
    if "未登录" in message:
        raise ApiError(f"未登录: {message}", code, data)
    raise ApiError(f"{label}失败: {message}", code, data)


def result_data(data: Dict[str, Any], label: str, loose: bool = True) -> Dict[str, Any]:
    """外层成功才返回 resultData。loose 为假时只认 resultCode、resultMsg，不看 code、msg。"""
    if loose:
        code = data.get("resultCode", data.get("code"))
        message = str(data.get("resultMsg") or data.get("msg") or code)
    else:
        code = str(data.get("resultCode"))
        message = str(data.get("resultMsg") or code)
    if str(code) not in {"0", "0000"}:
        if str(code) == "3":
            raise ApiError(f"未登录: {message}", code, data)
        _fail(label, message, code, data)
    inner = data.get("resultData")
    if not isinstance(inner, dict):
        raise ApiError(f"{label}失败: 响应没有结果", code, data)
    return inner


def unwrap(data: Dict[str, Any], label: str) -> Dict[str, Any]:
    """内层 code 为空也算成功。"""
    inner = result_data(data, label)
    inner_code = str(inner.get("code") or "0000")
    if inner_code not in {"0000", "0"}:
        _fail(label, str(inner.get("message") or inner.get("msg") or inner_code), inner_code, data)
    return inner


def unwrap_busi(data: Dict[str, Any], label: str) -> Dict[str, Any]:
    """还要看 resBusiCode。内层 code 只有给了才检查，YES 也算成功。"""
    inner = result_data(data, label)
    busi = inner.get("resBusiCode")
    if busi is not None and str(busi) not in {"0", "0000"}:
        _fail(label, str(inner.get("resBusiMsg") or busi), busi, data)
    nested = inner.get("code")
    if nested is not None and str(nested) not in {"0", "0000", "YES"}:
        _fail(label, str(inner.get("message") or inner.get("msg") or nested), nested, data)
    return inner


def unwrap_login(data: Dict[str, Any], label: str) -> Dict[str, Any]:
    """内层只拦未登录，业务码由调用方自己看。"""
    inner = result_data(data, label, loose=False)
    message = str(inner.get("message") or inner.get("msg") or "")
    if "未登录" in message:
        raise ApiError(f"未登录: {message}", inner.get("code"), data)
    return inner


class FinanceClient:
    """一个账号一个金融页浏览器，第一次请求时才打开。

    page 是浏览器打开的页面。page_cookie 为真时启动就把 Cookie 写进页面。gap 是每个请求成功后的停顿。
    """

    def __init__(
        self,
        cookie: str,
        page: str,
        user_agent: str = "",
        retries: int = 3,
        gap: float = REQUEST_GAP_SECONDS,
        page_cookie: bool = False,
        extra_env: Optional[Dict[str, str]] = None,
    ):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        require_wg_token(self.profile)
        self.pin = unquote(account_name(cookie))
        self.page = page
        self.retries = max(1, retries)
        self.gap = gap
        self.os_name = "android" if "android" in self.user_agent.lower() else "ios"
        self.beans, _, _, _ = carried_earnings()
        self._page_cookie = page_cookie
        self._extra_env = extra_env
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def browser_ua(self) -> str:
        return self.user_agent

    def bridge(self) -> EdgeBridge:
        if self._bridge is None:
            self._bridge = EdgeBridge(
                self.browser_ua(),
                self.page,
                self.cookie if self._page_cookie else None,
                self._extra_env,
                HEADLESS,
            )
        return self._bridge

    def aar(self, payload: Dict[str, Any]) -> Dict[str, str]:
        return self.bridge().aar(payload)

    def device(self) -> Dict[str, str]:
        token = self.eid_token
        return {"jsToken": token, "fp": token_fp(token), "sdkToken": self.wg_token}

    def sign_device(self) -> Dict[str, str]:
        """带 eid 和 token 的设备参数，签到、大厅、查电量用。"""
        info = self.device()
        info["eid"] = short_eid(self.eid_token)
        info["token"] = self.wg_token
        return info

    def send(
        self,
        url: str,
        form: Dict[str, str],
        label: str,
        method: str = "POST",
        gap: Optional[float] = None,
        raw: str = "",
    ) -> Dict[str, Any]:
        return request_json(
            label,
            lambda _attempt: page_send(self.bridge(), url, form, self.cookie, method, raw),
            self.retries,
            gap=self.gap if gap is None else gap,
        )

    def post(
        self,
        path: str,
        body: Dict[str, Any],
        label: str,
        gap: Optional[float] = None,
        stamp: bool = False,
    ) -> Dict[str, Any]:
        """stamp 为真时地址后面带 ?_t=毫秒。"""
        url = GW + path
        if stamp:
            url += "?_t=" + str(int(time.time() * 1000))
        return self.send(url, {"reqData": compact(body)}, label, gap=gap)

    def signed_post(
        self,
        path: str,
        payload: Dict[str, Any],
        label: str,
        gap: Optional[float] = None,
        stamp: bool = False,
        sign: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """签 sign（默认整段 payload），签名结果放在 payload 最后。"""
        signed = self.aar(payload if sign is None else sign)
        body = dict(payload)
        body["nonce"] = signed["nonce"]
        body["signature"] = signed["signature"]
        body["signData"] = signed["signData"]
        return self.post(path, body, label, gap, stamp)

    def note(self, title: str, amount: int) -> None:
        if amount > 0:
            self.beans += amount
            print(f"{title}：京豆🥔 x{amount}")
        else:
            print(f"{title}：已完成")

    def mission(self, name: str, body: Dict[str, Any], label: str) -> Dict[str, Any]:
        """阅读任务接口。返回 code 0005 也算成功。"""
        url = MISSION + name + "?reqData=" + quote(compact(body), safe="")
        data = self.send(url, {}, label, "GET", REQUEST_GAP_SECONDS)
        code = str(data.get("code") or "")
        if code and code not in {"0000", "0", "0005"}:
            message = str(data.get("msg") or data.get("message") or code)
            if "未登录" in message:
                raise ApiError(f"未登录: {message}", code, data)
            raise ApiError(f"{label}失败: {message}", code, data)
        return data

    def mission_status(self, mission_id: str, channel: str) -> int:
        """2 是这轮已交，-9999 是还没接。"""
        result = self.mission(
            "queryMissionReceiveAfterStatus",
            {"missionId": mission_id, "channelCode": channel},
            "查询阅读",
        )
        data = result.get("data")
        if isinstance(data, dict):
            return as_int(data.get("status"), -1)
        return as_int(data, -1)

    def receive_mission(self, mission_id: str, channel: str) -> None:
        self.mission(
            "receiveMission",
            {"missionId": mission_id, "channelCode": channel},
            "接取阅读",
        )

    def finish_read(self, mission_id: str, seconds: int, channel: str, label: str) -> bool:
        """等够阅读秒数再交。没交上打印原因，返回假。"""
        print(f"{label}：等待 {seconds} 秒")
        time.sleep(seconds)
        signed = self.aar({"missionId": mission_id, "readTime": str(seconds), "PIN": self.pin})
        result = self.mission(
            "finishReadMission",
            {
                "missionId": mission_id,
                "readTime": seconds,
                "nonce": signed["nonce"],
                "signature": signed["signature"],
                "version": READ_VERSION,
                "channelCode": channel,
            },
            "提交阅读",
        )
        code = str(result.get("code") or "")
        if code not in {"", "0000", "0"}:
            print(f"{label}：{result.get('msg') or result.get('message') or code}")
            return False
        return True

    def _browse(self, name: str, body: Dict[str, Any], label: str) -> Dict[str, Any]:
        """浏览插件的接口。外层成功后看内层 code，返回 resultData。"""
        data = self.send(GW + BROWSE_API + name, {}, label, raw=compact(body))
        inner = result_data(data, label)
        code = str(inner.get("code") or "")
        if code and code not in {"0000", "0"}:
            message = str(inner.get("msg") or inner.get("message") or code)
            if "未登录" in message:
                raise ApiError(f"未登录: {message}", code, data)
            raise ApiError(f"{label}失败: {message}", code, data)
        return inner

    def _browse_query(self, mission_id: str, channel: str) -> Any:
        signed = self.aar({"missionId": mission_id, "PIN": self.pin})
        inner = self._browse(
            "queryReadMissionExtV3",
            {
                "missionId": mission_id,
                "channelCode": channel,
                "nonce": signed["nonce"],
                "signData": signed["signData"],
                "signature": signed["signature"],
                "version": BROWSE_VERSION,
                "token": BROWSE_QUERY,
                "appId": BROWSE_APP,
            },
            "查询浏览",
        )
        return inner.get("data")

    def _browse_body(self, mission_id: str, seconds: int, channel: str, token: str) -> Dict[str, Any]:
        """readTime 签名里是字符串，正文里是数字。"""
        signed = self.aar({"missionId": mission_id, "readTime": str(seconds), "PIN": self.pin})
        return {
            "missionId": mission_id,
            "readTime": seconds,
            "nonce": signed["nonce"],
            "signature": signed["signature"],
            "version": BROWSE_VERSION,
            "token": token,
            "appId": BROWSE_APP,
            "channelCode": channel,
        }

    def finish_browse(self, mission_id: str, seconds: int, channel: str, label: str) -> bool:
        """赚京豆浏览。会自动连做的走新接口，其余仍走阅读提交。没交上返回假。"""
        mission_id = str(mission_id)
        data = self._browse_query(mission_id, channel)
        if _browse_missing(data):
            self.receive_mission(mission_id, channel)
            data = self._browse_query(mission_id, channel)
        if _browse_missing(data) or not isinstance(data, dict):
            print(f"{label}：还没接取")
            return False
        extend = data.get("extendMap") if isinstance(data.get("extendMap"), dict) else {}
        seconds = max(as_int(extend.get("readTime"), seconds), 1)
        if str(extend.get("finishedIsAutoNextMission") or "") != "1":
            return self.finish_read(mission_id, seconds, channel, label)
        if str(extend.get("finishType") or "1") != "1":
            print(f"{label}：要滑到页面底部才算完成，不做")
            return False
        started = self._browse("startReadMissionV3", self._browse_body(mission_id, seconds, channel, BROWSE_START), "开始浏览")
        status = _browse_status(started)
        if status == 2:
            return True
        if status == -9999:
            print(f"{label}：还没接取")
            return False
        if status != 0:
            print(f"{label}：{started.get('msg') or '现在不能做'}")
            return False
        print(f"{label}：等待 {seconds} 秒")
        time.sleep(seconds)
        body = self._browse_body(mission_id, seconds, channel, BROWSE_FINISH)
        self._browse("finishReadAndAwardV3", body, "提交浏览")
        body["token"] = BROWSE_NEXT
        try:
            self._browse("queryNextBrowseMissionAndReceiveV3", body, "下一个浏览")
        except ApiError as exc:
            if "未登录" in str(exc):
                raise
        return True


def _browse_missing(data: Any) -> bool:
    """查询结果直接是 -9999，表示还没接取。"""
    if isinstance(data, dict):
        return as_int(data.get("status"), 0) == -9999
    return as_int(data, 0) == -9999


def _browse_status(inner: Dict[str, Any]) -> int:
    data = inner.get("data")
    if isinstance(data, dict):
        return as_int(data.get("status"), -1)
    return as_int(data, -1)
