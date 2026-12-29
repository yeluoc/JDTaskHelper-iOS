# -*- coding: utf-8 -*-
"""PLUS 会员频道的 bff 接口：天天盲盒、京豆商城每日刮卡。导入名是 task_plus。

两种都是 api?functionId=...&scene=...，表单 appid=plus_business，签名和请求从对应活动页面里的浏览器发出。

- 天天盲盒  bff_marketing_interaction_blindBox  scene=commonReceiveBlindBox  h5st appId=35fa0
  表单 scval=undefined，带 t 和 xAPIRegion 一组。body 的 eid 是设备令牌去掉 jdd03 前缀和 AAAA 之后。
  只计领取返回 compInfoList 里的 beanNum，不计奖池展示。
- 京豆商城刮卡  bff_rightsCenter_jdInteractTask 查任务，taskType=beanDailySign 那一项
               bff_rightsCenter_interaction actionType=100 刮卡  h5st appId=b63ff
  表单 scval=test01，带 d_brand，不带 t。奖励只计 rewardName 正好是京豆的数量。

在用的脚本：jd_lsxd.py（零散小豆）。
签名请求 signed_json 和返回文字 message_of 楼层点商品、weGame 也在用。
"""

import time
from typing import Any, Callable, Dict, Optional

from edge_bridge import EdgeBridge, page_send, request_json
from task_common import ACTION_SCRATCH, BEAN, as_int, compact

API = "https://api.m.jd.com"
APPID = "plus_business"
H5ST_BLIND = "35fa0"
H5ST_RIGHTS = "b63ff"
# 领盲盒返回 0 或 1711000 时才看京豆。
BLIND_OK = {"0", "1711000"}

Build = Callable[[str, str, str], Dict[str, str]]


def message_of(data: Dict[str, Any]) -> str:
    return str(
        data.get("displayMsg")
        or data.get("msg")
        or data.get("message")
        or data.get("errMsg")
        or data.get("errorCode")
        or ""
    )


def device_eid(token: str) -> str:
    """盲盒 body 里的 eid 是设备令牌去掉 jdd03 前缀和后面的 AAAA。"""
    eid = token[5:] if token.startswith("jdd03") else token
    if "AAAA" in eid:
        eid = eid.split("AAAA", 1)[0]
    return eid


def signed_json(
    bridge: EdgeBridge,
    cookie: str,
    retries: int,
    url: str,
    function_id: str,
    body: Dict[str, Any],
    app_id: str,
    appid: str,
    build: Build,
    with_t: bool = False,
    client: str = "",
    client_version: str = "",
) -> Dict[str, Any]:
    """签 h5st 后从页面发出。build(body_text, t, h5st) 返回表单，with_t 为真时 t 取当前毫秒。"""

    def send(_attempt: int):
        body_text = compact(body)
        t = str(int(time.time() * 1000)) if with_t else ""
        h5st = bridge.sign(function_id, body_text, app_id, appid, client, client_version, t)
        return page_send(bridge, url, build(body_text, t, h5st), cookie)

    return request_json(function_id, send, retries)


def plus_call(
    bridge: EdgeBridge,
    account: Any,
    retries: int,
    function_id: str,
    body: Dict[str, Any],
    scene: str,
    app_id: str,
    scval: str,
    region: bool = False,
    brand: bool = False,
) -> Dict[str, Any]:
    def build(body_text: str, t: str, h5st: str) -> Dict[str, str]:
        form = {
            "appid": APPID,
            "functionId": function_id,
            "body": body_text,
            "loginType": "2",
            "loginWQBiz": "",
            "xAPIClientLanguage": "zh_CN",
        }
        if region:
            form["xAPITz"] = ""
            form["xAPIRegion"] = "CN"
            form["xAPICurrency"] = "CNY"
        form["scval"] = scval
        if t:
            form["t"] = t
        if brand:
            form["d_brand"] = account.profile.d_brand
        form["h5st"] = h5st
        form["x-api-eid-token"] = account.eid_token
        return form

    url = f"{API}/api?functionId={function_id}&scene={scene}"
    return signed_json(bridge, account.cookie, retries, url, function_id, body, app_id, APPID, build, with_t=region)


def blind_beans(data: Dict[str, Any]) -> int:
    """只加这次开盒返回的京豆，不加奖池展示。"""
    total = 0
    groups = (data.get("rs") or {}).get("compInfoList") or []
    if not isinstance(groups, list):
        return 0
    for group in groups:
        if not isinstance(group, dict):
            continue
        details = (group.get("data") or {}).get("rightResourceDetails") or []
        if not isinstance(details, list):
            continue
        for row in details:
            if not isinstance(row, dict):
                continue
            info = row.get("beanInfo") or {}
            if isinstance(info, dict):
                total += as_int(info.get("beanNum"))
    return total


def open_blind_box(bridge: EdgeBridge, account: Any, retries: int, page: str, marker: str) -> int:
    """PLUS 天天盲盒，返回领到的京豆。"""
    bridge.goto(page, marker)
    body = {
        "scene": "commonReceiveBlindBox",
        "touchPoint": "purePlusIndex",
        "eid": device_eid(account.eid_token),
        "ext[sortCoupon]": "",
        "ext[notFilterInvalidRights]": "",
    }
    data = plus_call(
        bridge,
        account,
        retries,
        "bff_marketing_interaction_blindBox",
        body,
        "commonReceiveBlindBox",
        H5ST_BLIND,
        "undefined",
        region=True,
    )
    beans = blind_beans(data) if str(data.get("code") or "") in BLIND_OK else 0
    if beans:
        print(f"领取 盲盒：京豆🥔 x{beans}")
        return beans
    text = message_of(data)
    if "已" in text or "领取" in text:
        print("领取 盲盒：已完成")
        return 0
    print(f"领取 盲盒：{text or '没有京豆'}")
    return 0


def named_beans(data: Dict[str, Any]) -> int:
    """奖励名称正好是京豆才计入。"""
    total = 0
    rewards = ((data.get("rs") or {}).get("rewardsInfo") or {}).get("successRewards") or {}
    if not isinstance(rewards, dict):
        return 0
    for rows in rewards.values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and str(row.get("rewardName") or row.get("prizeName") or "") == BEAN:
                total += as_int(row.get("quantity"))
    return total


def mall_sign_task(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tasks = (((data.get("rs") or {}).get("beanTask") or {}).get("taskList") or [])
    if not isinstance(tasks, list):
        return None
    for task in tasks:
        if not isinstance(task, dict):
            continue
        ext = task.get("ext") or {}
        if str(ext.get("taskType") or "") == "beanDailySign":
            return task
    return None


def scratch_bean_card(bridge: EdgeBridge, account: Any, retries: int, page: str, marker: str) -> int:
    """京豆商城每日刮卡，返回领到的京豆。"""
    bridge.goto(page, marker)
    listed = plus_call(
        bridge,
        account,
        retries,
        "bff_rightsCenter_jdInteractTask",
        {
            "taskType": "beanDailySign_newBeanTask",
            "popFlag": "0",
            "scene": "jdInteractTask",
            "commonScene": "beanMallScene",
            "needBeanSignStatus": "1",
            "otherApis": [
                {
                    "api": "bff_exec_func",
                    "businessParam": {
                        "firstDomain": "rightsCenter",
                        "secondDomain": "userInfo",
                        "contentType": "27",
                        "scene": "userInfo",
                    },
                }
            ],
        },
        "jdInteractTask",
        H5ST_RIGHTS,
        "test01",
        brand=True,
    )
    task = mall_sign_task(listed)
    if task is None:
        print("签到 京豆商城：没有签到卡")
        return 0
    name = str(task.get("assignmentName") or "京豆商城")
    if task.get("completionFlag"):
        print(f"签到 {name}：已完成")
        return 0
    assignment_id = str(task.get("encryptAssignmentId") or "")
    if not assignment_id:
        print(f"签到 {name}：没有任务编号")
        return 0
    data = plus_call(
        bridge,
        account,
        retries,
        "bff_rightsCenter_interaction",
        {
            "scene": "commonDoInteractiveAssignment",
            "commonScene": "beanMallScene",
            "activityCode": "beanDailySign",
            "businessScenario": "jingDouCenter",
            "assignmentId": assignment_id,
            "actionType": str(ACTION_SCRATCH),
            "itemId": "",
        },
        "commonDoInteractiveAssignment",
        H5ST_RIGHTS,
        "test01",
        brand=True,
    )
    beans = named_beans(data)
    if beans:
        print(f"签到 {name}：京豆🥔 x{beans}")
        return beans
    text = message_of(data)
    if "已完成" in text or "已领取" in text:
        print(f"签到 {name}：已完成")
        return 0
    print(f"签到 {name}：{text or '没有京豆'}")
    return 0
