# -*- coding: utf-8 -*-
"""通天塔（babel）活动页上的互动任务和圈子签到。导入名是 task_babel。

活动页是 pro.m.jd.com/mall/active/<id>/index.html，任务按 encryptAssignmentId + itemId 做。
天天挂京豆、手机圈、晒家大赛、圈子签到在用。

权益中心 bff_rightsCenter_*（天天挂京豆、手机圈）
  表单 appid=plus_business，h5st 和请求都从活动页所在的浏览器发出。
  任务列表 bff_rightsCenter_jdInteractTask，做任务 bff_rightsCenter_interaction：
  actionType=1 领取，等够秒数后 0 完成，100 刮豆或开盒。
  领取成功码是 1，完成是 0，查询是 1711000。完成返回 110 是浏览时长不足。

战队 hc_starTeam_*（晒家大赛）
  浏览 assignmentType=1 先领再完成，加购 4 一条请求就完成，品牌会员 7 只交 actionType=1。
  子项按 ext.extraType 取：shoppingActivity、productsInfo、addCart、brandMemberList。

倒计时浏览：等 waitDuration 后交完成。天天挂京豆按任务秒数等；晒家大赛、手机圈至少 15 秒。
返回 110 再等 15 秒，只重发一次完成。
waitDuration 读不出时各活动兜底不同：天天挂京豆 6，晒家大赛 10，手机圈 0。

圈子 subject_app_bff_*（圈子签到、手机圈）
  appid=circle-topic-m，从圈子页面签名。先查圈子首页 queryCircleMainInfo，
  appJobs 里 taskType=5 才是签到，签到是 getTaskRewardPanel，body 为 bizId、taskId、ticket=-99。
"""

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from account_common import pause
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, Sent, page_send, request_json
from task_common import TYPE_ADD_CART, TYPE_BROWSE, TYPE_MEMBER, as_int, compact

# 签名浏览器在无头模式时的提示。这几个活动的网关返回 403。
HEADLESS_403 = "接口会被判定为 403"

CODE_SHORT = "110"
# 接口写的秒数常常不够，至少等这么久再交完成。时长不足时也再等这么久。
BROWSE_WAIT_SECONDS = 15

RIGHTS_API = "https://api.m.jd.com/api"
RIGHTS_APPID = "plus_business"

CIRCLE_API = "https://api.m.jd.com"
CIRCLE_APPID = "circle-topic-m"
CIRCLE_CLIENT = "apple"
CIRCLE_TAG = "jdapp"
CIRCLE_H5ST_HOME = "ad41d"
CIRCLE_H5ST_SIGN = "bb1d9"
CIRCLE_SIGN_TYPE = 5


# ---------------------------------------------------------------- 请求


def request_json_quiet(label: str, send: Callable[[int], Sent], retries: int, gap: float = REQUEST_GAP_SECONDS) -> Dict[str, Any]:
    """和 request_json 一样重试，但重试时不打印。403 和其他非 200 直接抛错。"""
    last_error: Optional[BaseException] = None
    for attempt in range(1, retries + 1):
        try:
            sent = send(attempt)
        except requests.RequestException as exc:
            last_error = exc
            time.sleep(min(2 * attempt, 6))
            continue
        status, text = int(sent[0] or 0), str(sent[1] or "")
        if status >= 500 or status == 0:
            last_error = ApiError(f"HTTP {status}", status, text[:300])
            time.sleep(min(2 * attempt, 6))
            continue
        if status != 200:
            raise ApiError(f"HTTP {status}: {text[:300]}", status)
        try:
            data = json.loads(text)
        except ValueError as exc:
            last_error = exc
            time.sleep(1)
            continue
        if not isinstance(data, dict):
            raise ApiError(f"响应格式异常: {data!r}")
        pause(gap)
        return data
    raise ApiError(f"{label} 重试 {retries} 次后仍失败: {last_error}")


def raise_if_failed(
    data: Dict[str, Any],
    action: str,
    ok_codes: set,
    *,
    text_ok: bool = False,
    need_success: bool = False,
    msg_keys: Tuple[str, ...] = ("msg", "displayMsg", "message"),
) -> None:
    """code 不在 ok_codes 里就抛错。text_ok 时字符串形式的码也认，need_success 时 success=false 也算失败。"""
    code = data.get("code")
    if code in ok_codes and (not need_success or data.get("success") is not False):
        return
    if text_ok and str(code) in ok_codes:
        return
    msg = next((data.get(key) for key in msg_keys if data.get(key)), None) or "未知错误"
    raise ApiError(f"{action}失败: code={code} msg={msg}", code, data)


class RightsCenter:
    """权益中心 bff_rightsCenter_* 请求。用的类要有 _bridge、cookie、eid_token、retries。"""

    _bridge: EdgeBridge
    cookie: str
    eid_token: str
    retries: int

    def rights_call(
        self,
        function_id: str,
        body: Dict[str, Any],
        scene: str,
        app_id: str,
        tail: Dict[str, str],
        *,
        with_t: bool = False,
        network_retry: bool = True,
    ) -> Dict[str, Any]:
        """
        POST /api?functionId=&scene=，从活动页里发出。tail 是各活动不同的表单字段，按顺序接在 loginWQBiz 后面。
        with_t 时表单带 t，同一个 t 签进 h5st。业务错误码（例如 110）不在这里重试。
        """
        url = f"{RIGHTS_API}?functionId={function_id}&scene={scene}"

        def send(_attempt: int) -> Sent:
            body_text = compact(body)
            t = str(int(time.time() * 1000)) if with_t else ""
            form = {
                "appid": RIGHTS_APPID,
                "functionId": function_id,
                "body": body_text,
                "loginType": "2",
                "loginWQBiz": "",
            }
            form.update(tail)
            if with_t:
                form["t"] = t
            form["h5st"] = self._bridge.sign(function_id, body_text, app_id, RIGHTS_APPID, t=t)
            form["x-api-eid-token"] = self.eid_token
            return page_send(self._bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries, network_retry=network_retry)


# ---------------------------------------------------------------- 倒计时浏览


def wait_duration(task: Dict[str, Any], fallback: int) -> int:
    """任务要求的浏览秒数。读不出时用 fallback。"""
    raw = (task.get("ext") or {}).get("waitDuration") or 0
    try:
        return max(int(raw), 0)
    except (TypeError, ValueError):
        return fallback


def countdown_finish(
    wait: int,
    finish: Callable[[bool], Dict[str, Any]],
    *,
    title: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    """
    等 wait 秒后交完成。返回 110 再等 15 秒，只重发一次。finish(again) 的 again 表示是不是重发。
    给 title 时打印「浏览 标题：等待 N 秒」；不给时按 pause 打印「等待 N 秒：reason」。
    """
    if title:
        print(f"浏览 {title}：等待 {wait} 秒")
        pause(wait)
    else:
        pause(wait, reason)
    data = finish(False)
    if str(data.get("code")) == CODE_SHORT:
        if title:
            print(f"浏览 {title}：时长不足，再等 {BROWSE_WAIT_SECONDS} 秒")
            pause(BROWSE_WAIT_SECONDS)
        else:
            pause(BROWSE_WAIT_SECONDS, "浏览时长不足，再次等待")
        data = finish(True)
    return data


def browse_title(name: str, task: Dict[str, Any], data: Optional[Dict[str, Any]] = None, step: int = 0) -> str:
    """多次任务显示成 逛精选活动(1/5)。只做一次的不带进度。没有返回进度时用列表里的次数加 step。"""
    limit = as_int(task.get("assignmentTimesLimit"), 1)
    info = ((data or {}).get("rs") or {}).get("assignmentInfo") or {}
    if isinstance(info, dict) and as_int(info.get("maxTimes"), 0) > 1:
        limit = as_int(info.get("maxTimes"), limit)
    if limit <= 1:
        return name
    if isinstance(info, dict) and info.get("completionCnt") is not None:
        current = as_int(info.get("completionCnt"))
    else:
        current = as_int(task.get("completionCnt")) + step
    if current <= 0:
        current = 1
    if current > limit:
        current = limit
    return f"{name}({current}/{limit})"


def reward_rows(data: Dict[str, Any], details: bool = True) -> List[Dict[str, Any]]:
    """rs.rewardsInfo.successRewards 的每一条。details 时把 quantityDetails 拆开。"""
    rewards = ((data.get("rs") or {}).get("rewardsInfo") or {}).get("successRewards") or {}
    rows: List[Dict[str, Any]] = []
    if not isinstance(rewards, dict):
        return rows
    for value in rewards.values():
        if isinstance(value, list):
            rows.extend(row for row in value if isinstance(row, dict))
            continue
        if not isinstance(value, dict):
            continue
        found = value.get("quantityDetails") if details else None
        if isinstance(found, list) and found:
            rows.extend(row for row in found if isinstance(row, dict))
        else:
            rows.append(value)
    return rows


def bean_count(data: Dict[str, Any], *, details: bool = True, loose: bool = False) -> int:
    """
    名称是京豆的数量，浏览送的刮卡次数不计入。
    loose 是手机圈盲盒的算法：rewardType=3 且名称带京豆也算，quantity 为空时取 rewardValue。
    """
    total = 0
    for row in reward_rows(data, details):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        typed = loose and as_int(row.get("rewardType")) == 3 and "京豆" in name
        if name != "京豆" and not typed:
            continue
        total += as_int(row.get("quantity") or row.get("rewardValue") if loose else row.get("quantity"))
    return total


# ---------------------------------------------------------------- 加购、品牌会员和浏览子项


def task_kind(task: Dict[str, Any]) -> str:
    """
    browse：先领再完成。
    once：一条请求就完成（加购、品牌会员）。
    空字符串表示做不了。
    """
    ext = task.get("ext") or {}
    extra = ext.get("extraType")
    if task.get("assignmentType") == TYPE_BROWSE and extra in ("shoppingActivity", "productsInfo"):
        if ext.get("customTaskType") not in (0, "0", None):
            return ""
        return "browse"
    if task.get("assignmentType") == TYPE_ADD_CART and extra == "addCart":
        return "once"
    if task.get("assignmentType") == TYPE_MEMBER and extra == "brandMemberList":
        return "once"
    return ""


def pending_items(task: Dict[str, Any]) -> List[tuple]:
    """取出还没做的子项，数量不超过剩余次数。返回 (itemId, jumpUrl)。"""
    ext = task.get("ext") or {}
    extra = ext.get("extraType")
    if extra in ("productsInfo", "shoppingActivity", "addCart", "brandMemberList"):
        rows = ext.get(extra) or []
    else:
        rows = []

    limit = task.get("assignmentTimesLimit")
    done = task.get("completionCnt") or 0
    try:
        remain = int(limit) - int(done)
    except (TypeError, ValueError):
        remain = 1
    if remain <= 0:
        return []

    picked: List[tuple] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("status") not in (1, "1", None):
            continue
        item_id = str(row.get("itemId") or "")
        if not item_id:
            continue
        picked.append((item_id, jump_of(extra, row, item_id)))
        if len(picked) >= remain:
            break
    return picked


def jump_of(extra: str, row: Dict[str, Any], item_id: str) -> str:
    """浏览商品的 jumpUrl 是 sku；会场是链接；会员是店铺页。加购请求里没有 jumpUrl。"""
    if extra == "productsInfo":
        return item_id
    if extra == "shoppingActivity":
        return row.get("url") or ""
    if extra == "brandMemberList":
        vender = row.get("vendorIds") or ""
        return f"https://shop.m.jd.com/shop/home?venderId={vender}"
    return ""


# ---------------------------------------------------------------- 圈子签到


def circle_bean_count(info: Dict[str, Any]) -> int:
    """圈子签到的 rewardType=3 是京豆。这个接口没有 rewardName。"""
    rows = info.get("rewardInfos") or []
    if not isinstance(rows, list):
        return 0
    total = 0
    for row in rows:
        if isinstance(row, dict) and str(row.get("rewardType")) == "3":
            total += as_int(row.get("quantity"))
    return total


class CircleSign:
    """圈子首页和签到。用的类要有 cookie、uuid、profile、retries、beans。"""

    cookie: str
    uuid: str
    retries: int
    beans: int

    def circle_call(self, bridge: EdgeBridge, function_id: str, body: Dict[str, Any], app_id: str) -> Dict[str, Any]:
        """POST https://api.m.jd.com/<functionId>，从圈子页面里发出。"""
        url = f"{CIRCLE_API}/{function_id}"
        client_version = self.profile.client_version

        def send(_attempt: int) -> Sent:
            payload = dict(body)
            payload.update(
                {
                    "requestSource": "h5",
                    "clientSource": CIRCLE_CLIENT,
                    "realVersion": client_version,
                    "clientTag": CIRCLE_TAG,
                }
            )
            body_text = compact(payload)
            form = {
                "appid": CIRCLE_APPID,
                "enableCookies": "true",
                "functionId": function_id,
                "loginType": "2",
                "body": body_text,
                "area": "",
                "client": CIRCLE_CLIENT,
                "clientVersion": client_version,
                "osVersion": self.profile.os_version,
                "dModel": self.profile.d_model,
                "uuid": self.uuid,
                "network": "wifi",
                "eu": "",
                "fv": "",
                "lang": "zh_CN",
                "xAPIClientLanguage": "zh_CN",
                "xAPIRegion": "CN",
                "xAPICurrency": "CNY",
            }
            form["h5st"] = bridge.sign(function_id, body_text, app_id, CIRCLE_APPID, CIRCLE_CLIENT, client_version)
            return page_send(bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries, network_retry=False)

    def circle_home(self, bridge: EdgeBridge, circle_id: str, body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """查圈子首页，返回 circleBasicInfo。查不到打印后返回 None。"""
        home = self.circle_call(bridge, "subject_app_bff_queryCircleMainInfo", body, CIRCLE_H5ST_HOME)
        if str(home.get("code")) != "0" or not home.get("success"):
            msg = str(home.get("message") or home.get("msg") or home.get("code"))
            if "未登录" in msg or str(home.get("code")) in {"3", "13"}:
                raise ApiError(f"未登录: {msg}", home.get("code"), home)
            print(f"圈子 {circle_id}：{msg}")
            return None
        return ((home.get("data") or {}).get("circleBasicInfo") or {})

    def sign_circle_jobs(
        self,
        bridge: EdgeBridge,
        circle_id: str,
        title: str,
        info: Dict[str, Any],
        text_ids: bool = True,
    ) -> None:
        """appJobs 里 taskType=5 的逐个签到。text_ids 为假时 taskId 按接口原样放进 body。"""
        jobs = info.get("appJobs") or []
        task_ids: List[Any] = []
        if isinstance(jobs, list):
            for job in jobs:
                if isinstance(job, dict) and as_int(job.get("taskType")) == CIRCLE_SIGN_TYPE and job.get("taskId"):
                    task_ids.append(str(job.get("taskId")) if text_ids else job.get("taskId"))
        if not task_ids:
            print(f"签到 {title}：没有签到")
            return
        for task_id in task_ids:
            signed = self.circle_call(
                bridge,
                "subject_app_bff_getTaskRewardPanel",
                {
                    "bizId": int(circle_id),
                    "taskId": task_id,
                    "ticket": "-99",
                },
                CIRCLE_H5ST_SIGN,
            )
            self.report_circle_sign(title, signed)

    def report_circle_sign(self, title: str, data: Dict[str, Any]) -> None:
        if str(data.get("code")) != "0":
            msg = data.get("message") or data.get("msg") or data.get("code")
            if "未登录" in str(msg):
                raise ApiError(f"未登录: {msg}", data.get("code"), data)
            print(f"签到 {title}：{msg}")
            return
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        beans = circle_bean_count(info)
        if beans and info.get("winAward"):
            self.beans += beans
            print(f"签到 {title}：京豆🥔 x{beans}")
            return
        hint = str(info.get("hintText") or info.get("title") or info.get("businessMessage") or "")
        if hint and hint not in {"成功"}:
            print(f"签到 {title}：{hint}")
            return
        print(f"签到 {title}：已完成")
