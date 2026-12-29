# -*- coding: utf-8 -*-
'''
new Env('赚话费');
12 6 * * * jd_zhf.py
版本：20261115
'''
"""
赚话费频道：签到，再做浏览任务领充值金。

数据来自 赚话费.har（2026-11-09）。
页面 https://prodev.m.jd.com/mall/active/eEcYM32eezJB7YX4SBihziJCiGV/index.html
接口发到 api.m.jd.com/api，appid=h5-sep，client=m，clientVersion=6.0.0。
签到和查签到带 h5st，appId=60d0e，签的是 functionId、appid、client、clientVersion、body 的 SHA256。
任务列表、登记和领取不带 h5st。body 里的 encStr 是参与签名的字段值按顺序拼上时间戳和页面密钥的 MD5。

1. 查签到  DATAWALLET_USER_SIGN_INFO
2. 签到    DATAWALLET_USER_SIGN          signStatus=0 才请求
3. 任务    dwapp_task_dwList
4. 登记    dwapp_task_dwRecord           id、taskType 参与 encStr
5. 领取    dwapp_task_dwReceive          登记返回 dwUserTask 后，等浏览秒数再领，等待见 utils/task_browse.py

viewStatus：0 去登记，2 直接领，3 已完成。taskType 1 且 countDownShow 1 的倒计时由落地页上报，这次日志里没有。
登记返回 440，或领取返回 436，都是任务列表变了，跳过该任务。
充值金不是京豆。单次打印充值金数量，没有数量就打印已完成。京豆只在结束时按累计打印。

签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

import hashlib
import time
from decimal import Decimal
from typing import Any, Dict, List, Optional

from proxy_pool import pool
from account_common import apply_device, carried_earnings, carried_extra, keep_extra, run_entry, run_main, save_script_earnings
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, H5stError, request_json
from task_browse import first_text, seconds_in, timed_browse
from task_common import as_int, compact

API = "https://api.m.jd.com/api"
PAGE_ID = "eEcYM32eezJB7YX4SBihziJCiGV"
PAGE = "https://prodev.m.jd.com/mall/active/" + PAGE_ID + "/index.html"

APPID = "h5-sep"
H5ST_APP = "60d0e"
CLIENT = "m"
CLIENT_VERSION = "6.0.0"
# 页面 main.js 里的 NFMD5KEY。只拼进 encStr 的是第一个对象的值，附加字段不参与。
NFMD5KEY = "e9c398ffcb2d4824b4d0a703e38yffdd"

STATUS_GO = 0
STATUS_CLAIM = 2
STATUS_DONE = 3
CODE_OK = 200
CODE_LOGIN = 201
CODE_REALNAME = 410
CODE_REFRESH = 440
CODE_CLAIM_REFRESH = 436
CODE_CLAIM_STOP = 404
CODE_HOT = (451, 601)

BROWSE_EXTRA_SECONDS = 2

def as_score(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")

def show_score(value: Decimal) -> str:
    text = f"{value.quantize(Decimal('0.01')):.2f}".rstrip("0").rstrip(".")
    return text or "0"

def seal(fields: Dict[str, Any], extra: Optional[Dict[str, Any]] = None, now: Optional[int] = None) -> Dict[str, Any]:
    """拼出带 t、encStr 的 body。fields 的值按写入顺序参加 MD5，extra 只放进正文。"""
    stamp = int(time.time() * 1000) if now is None else int(now)
    text = "".join(str(fields[key]) for key in fields)
    digest = hashlib.md5((text + str(stamp) + NFMD5KEY).encode()).hexdigest()
    body = dict(fields)
    if extra:
        body.update(extra)
    body["t"] = stamp
    body["encStr"] = digest
    return body

def browse_seconds(task: Dict[str, Any]) -> int:
    return seconds_in(first_text(task, "taskDesc"), 5)

def task_name(task: Dict[str, Any]) -> str:
    return first_text(task, "name", default="任务").strip() or "任务"

class PhoneBillClient:
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self.score = Decimal(str(carried_extra("score", "0") or "0"))
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _bridge_or_open(self) -> EdgeBridge:
        if self._bridge is None:
            self._bridge = EdgeBridge(self.user_agent, PAGE, headless="接口会被判定为 403")
        return self._bridge

    def call(
        self,
        function_id: str,
        fields: Optional[Dict[str, Any]] = None,
        extra: Optional[Dict[str, Any]] = None,
        h5st: bool = False,
    ) -> Dict[str, Any]:
        url = f"{API}?functionId={function_id}"
        bridge = self._bridge_or_open()

        def send(_attempt: int):
            # 换代理重发时连签名一起重做，encStr 的时间戳也跟着换。
            def once() -> Dict[str, Any]:
                body = compact(seal(fields or {}, extra))
                form = {
                    "appid": APPID,
                    "body": body,
                    "client": CLIENT,
                    "clientVersion": CLIENT_VERSION,
                }
                if h5st:
                    form["h5st"] = bridge.sign(function_id, body, H5ST_APP, APPID, CLIENT, CLIENT_VERSION)
                form["loginType"] = "2"
                return bridge.browser_post(url, form, self.cookie)

            posted = pool.attempt(once)
            return posted.get("status"), posted.get("text")

        return request_json(function_id, send, self.retries, gap=REQUEST_GAP_SECONDS)

    def payload(self, data: Dict[str, Any], label: str) -> Any:
        code = as_int(data.get("code"), -1)
        message = str(data.get("msg") or data.get("message") or "")
        if code == CODE_LOGIN or "未登录" in message:
            raise ApiError(f"未登录: {message or code}", code, data)
        if code == CODE_REALNAME:
            raise ApiError("需要京东实名认证后才能领", code, data)
        if code in CODE_HOT or "火爆" in message:
            raise ApiError(message or "活动火爆", code, data)
        if code == CODE_OK:
            return data.get("data")
        if code in {407, CODE_REFRESH}:
            return data.get("data") if isinstance(data.get("data"), dict) else data
        raise ApiError(f"{label}失败: {message or code}", code, data)

    def sign(self) -> None:
        data = self.payload(self.call("DATAWALLET_USER_SIGN_INFO", h5st=True), "查询签到")
        info = data.get("signInfo") if isinstance(data, dict) else None
        if not isinstance(info, dict):
            raise ApiError("查询签到失败: 没有签到信息", payload=data)
        if as_int(info.get("signStatus")) == 1:
            print("签到：已完成")
            return
        signed = self.call("DATAWALLET_USER_SIGN", h5st=True)
        code = as_int(signed.get("code"), -1)
        message = str(signed.get("msg") or "")
        if code == CODE_REALNAME:
            print("签到：需要京东实名认证")
            return
        if code != CODE_OK:
            if "已签" in message or "已完成" in message:
                print("签到：已完成")
                return
            raise ApiError(f"签到失败: {message or code}", code, signed)
        sign_info = (signed.get("data") or {}).get("signInfo") if isinstance(signed.get("data"), dict) else {}
        gained = as_score((sign_info or {}).get("signNum"))
        self.score += gained
        if gained:
            print(f"签到：充值金 x{show_score(gained)}")
        else:
            print("签到：已完成")

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.payload(self.call("dwapp_task_dwList"), "查询任务")
        if not isinstance(data, list):
            return []
        return [row for row in data if isinstance(row, dict)]

    def record(self, task: Dict[str, Any]) -> Dict[str, Any]:
        task_type = as_int(task.get("taskType"))
        extra: Dict[str, Any] = {
            "agentNum": "m",
            "followChannelStatus": str(task.get("followChannelStatus") or ""),
        }
        if task_type == 2 and task.get("taskFlowShopId"):
            extra["taskFlowShopId"] = task.get("taskFlowShopId")
        if task_type == 3 and task.get("taskFlowChannelId"):
            extra["taskFlowChannelId"] = task.get("taskFlowChannelId")
        data = self.call(
            "dwapp_task_dwRecord",
            {"id": as_int(task.get("id")), "taskType": task_type},
            extra,
        )
        found = self.payload(data, "登记任务")
        return found if isinstance(found, dict) else {}

    def receive(self, task: Dict[str, Any]) -> Dict[str, Any]:
        data = self.call("dwapp_task_dwReceive", {"id": as_int(task.get("id"))})
        found = self.payload(data, "领取任务")
        return found if isinstance(found, dict) else {}

    def start(self, task: Dict[str, Any]) -> bool:
        """登记任务。返回 dwUserTask 才要等浏览秒数再领。"""
        name = task_name(task)
        limit = as_int(task.get("taskTypeLimit"))
        recorded = self.record(task)
        if as_int(recorded.get("code")) == CODE_REFRESH:
            print(f"浏览 {name}：{recorded.get('msg') or recorded.get('errorMsg') or '任务已更新'}")
            return False
        if not recorded.get("dwUserTask"):
            if limit == 1:
                print(f"浏览 {name}：已完成")
            else:
                message = str(recorded.get("msg") or recorded.get("errorMsg") or "")
                print(f"浏览 {name}：{message or '已完成'}")
            return False
        return True

    def claim(self, task: Dict[str, Any]) -> None:
        name = task_name(task)
        result = self.receive(task)
        code = as_int(result.get("errorCode"), -1)
        message = str(result.get("errorMsg") or "")
        if code == CODE_CLAIM_REFRESH:
            print(f"浏览 {name}：{message or '任务已更新'}")
            return
        if code == CODE_CLAIM_STOP:
            print(f"浏览 {name}：{message or '不能领取'}")
            return
        if code != CODE_OK or result.get("success") is False:
            print(f"浏览 {name}：{message or code}")
            return
        gained = as_score(result.get("giveScoreNum"))
        self.score += gained
        if gained:
            print(f"浏览 {name}：充值金 x{show_score(gained)}")
        else:
            print(f"浏览 {name}：已完成")

    def do_task(self, task: Dict[str, Any]) -> None:
        name = task_name(task)
        status = as_int(task.get("viewStatus"))
        if status == STATUS_DONE:
            print(f"浏览 {name}：已完成")
            return
        if as_int(task.get("taskType")) == 1 and as_int(task.get("countDownShow")) == 1:
            print(f"浏览 {name}：页面倒计时，跳过")
            return
        if status == STATUS_CLAIM:
            self.claim(task)
            return
        timed_browse(
            lambda: self.start(task),
            browse_seconds(task) + BROWSE_EXTRA_SECONDS,
            lambda: self.claim(task),
            name,
            REQUEST_GAP_SECONDS,
        )

    def run(self) -> None:
        try:
            self.sign()
            tasks = self.task_list()
            if not tasks:
                print("赚话费：任务列表是空的")
            for task in sorted(tasks, key=lambda row: as_int(row.get("order"), 999)):
                self.do_task(task)
            print(f"账号收益：充值金 x{show_score(self.score)}")
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            keep_extra("score", str(self.score))
            save_script_earnings(self.cookie, self.beans)
            self.close()

def main() -> None:
    run_main(
        lambda cookie: PhoneBillClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
