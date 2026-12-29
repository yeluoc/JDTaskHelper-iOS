# -*- coding: utf-8 -*-
"""activities_platform 的 ap 任务：限时浏览领奖。导入名是 task_ap。

东东农场和东东农场转盘的任务列表都是这一套，只是 linkId 和页面不同。

1. 任务列表   apTaskList         appid=activities_platform  抓包里 h5st 固定为 null
2. 任务明细   apTaskDetail       appid=activities_platform  不签 h5st
3. 领取浏览   apStartTaskTime    appid=activity_platform_se h5st appId=acb1e
4. 完成浏览   apDoLimitTimeTask  appid=activities_platform  h5st appId=ebecc
5. 不计时完成 apsDoTask          appid=activities_platform  h5st appId=54ed7
6. 领取奖励   apTaskDrawAward    appid=activities_platform  h5st appId=f0f3f

限时浏览先 apStartTaskTime，等 timeLimitPeriod 秒后 apDoLimitTimeTask。完成返回 2024（还在计时）时再等一轮重试一次。
请求从活动页面里的浏览器发出，表单 client 是 ios。
用到的脚本：jd_mobileFarm.py、jd_nczp.py、jd_hdyx.py、jd_jdg.py、jd_cjyhl.py、jd_aizb.py、jd_joyyj.py、jd_hlxyj.py、jd_cply.py、jd_xqmh.py、jd_qqg.py，种豆得豆和守护豆田经 utils/task_plant.py 使用。
"""

from typing import Any, Callable, Dict, List, Optional

from account_common import pause, require_wg_token
from edge_bridge import ApiError, EdgeBridge, page_send, request_json
from task_common import compact

Call = Callable[[str, Dict[str, Any]], Dict[str, Any]]

FORM_APPID = {
    "apTaskList": "activities_platform",
    "apTaskDetail": "activities_platform",
    "apStartTaskTime": "activity_platform_se",
    "apDoLimitTimeTask": "activities_platform",
    "apsDoTask": "activities_platform",
    "apTaskDrawAward": "activities_platform",
}
H5ST_APPID = {
    "apStartTaskTime": "acb1e",
    "apDoLimitTimeTask": "ebecc",
    "apsDoTask": "54ed7",
    "apTaskDrawAward": "f0f3f",
}

OK_CODES = {"0", 0}
CODE_STILL_TIMING = "2024"
CODE_NO_TIMING = "2031"
AREA = "12_978_4459_36521"
CHANNEL = 4


def is_ok(data: Dict[str, Any]) -> bool:
    return data.get("code") in OK_CODES and data.get("success") is not False


def ensure_ok(data: Dict[str, Any], action: str) -> None:
    if is_ok(data):
        return
    code = data.get("code")
    msg = data.get("errMsg") or data.get("msg") or data.get("message") or "未知错误"
    raise ApiError(f"{action}失败: code={code} msg={msg}", code, data)


def wl_note(wl: str) -> str:
    return f" wl={wl}" if wl else ""


def page_call(
    bridge: EdgeBridge,
    cookie: str,
    function_id: str,
    url: str,
    build_form: Callable[[], Dict[str, str]],
    retries: int,
    http_prefix: str = "",
    *,
    watch_hot: bool = True,
) -> Dict[str, Any]:
    """每次重试重新组表单、重新签名。状态码 0 不重试，非 200 带上 wl。"""

    def send(_attempt: int):
        return page_send(bridge, url, build_form(), cookie, watch_hot=watch_hot)

    return request_json(
        function_id,
        send,
        retries,
        zero_retry=False,
        http_prefix=http_prefix,
        http_note=wl_note,
    )


def ap_form(
    client: Any,
    function_id: str,
    body: Dict[str, Any],
    t: str,
    appid: str,
    h5st: str,
    page: str,
    login: bool = True,
    ext_extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """client 是 apply_device 过的客户端。login 为假时不带 loginType、loginWQBiz。ext_extra 接在 ext 的 pageUrl 后面。"""
    require_wg_token(client.profile)
    ext = {
        "appType": "jdapp",
        "systemType": "ios",
        "bigScreen": False,
        "x-api-eid-token": client.eid_token,
        "wg-sdk-token": client.wg_token,
        "pageUrl": page,
    }
    ext.update(ext_extra or {})
    form = {
        "functionId": function_id,
        "body": compact(body),
        "t": t,
        "appid": appid,
        "client": "ios",
        "clientVersion": client.profile.client_version,
        "platform": "3",
    }
    if login:
        form["loginType"] = "2"
        form["loginWQBiz"] = "wegame"
    form.update(
        {
            "h5st": h5st,
            "x-api-eid-token": client.eid_token,
            "uuid": client.uuid,
            "build": client.profile.build,
            "screen": client.profile.screen or "440*956",
            "networkType": "wifi",
            "d_brand": client.profile.d_brand,
            "d_model": client.profile.d_model,
            "lang": "zh_CN",
            "osVersion": client.profile.os_version,
            "partner": "-1",
            "wg-sdk-token": client.wg_token,
            "ext": compact(ext),
            "cthr": "1",
        }
    )
    return form


def get_task_list(call: Call, link_id: str) -> List[Dict[str, Any]]:
    """apTaskList 不签 h5st，call 里按 sign=False 发。"""
    body = {"linkId": link_id, "area": AREA, "queryType": 0, "channel": CHANNEL}
    data = call("apTaskList", body)
    ensure_ok(data, "获取任务列表")
    tasks = data.get("data") or []
    if not isinstance(tasks, list):
        raise ApiError(f"任务列表格式异常: {tasks!r}")
    return tasks


def start_task(call: Call, body: Dict[str, Any]) -> Dict[str, Any]:
    data = call("apStartTaskTime", body)
    ensure_ok(data, "领取任务")
    return data


def finish_task(
    call: Call,
    link_id: str,
    wait: int,
    retry_wait: int,
    flow_code: bool = False,
    no_timing: bool = False,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """等 wait 秒后完成。flow_code 带 actFlowCode；no_timing 时 2031 单独报「没有需要查询的计时任务」。extra 原样补进完成请求。"""
    body: Dict[str, Any] = {"linkId": link_id}
    if flow_code:
        body["actFlowCode"] = "apDoLimitTimeTask"
    if extra:
        body.update(extra)
    pause(wait)
    data = call("apDoLimitTimeTask", body)
    code = str(data.get("code"))
    if code == CODE_STILL_TIMING:
        pause(retry_wait)
        data = call("apDoLimitTimeTask", body)
        code = str(data.get("code"))
    if no_timing and code == CODE_NO_TIMING:
        raise ApiError("完成任务失败: 没有需要查询的计时任务", code, data)
    ensure_ok(data, "完成任务")
    return data


def draw_award(call: Call, link_id: str, task: Dict[str, Any]) -> Any:
    """领任务奖励，返回 data 原样（正常是奖励列表）。"""
    pipe = task.get("pipeExt") or {}
    task_type = pipe.get("taskType") or task.get("taskType")
    body = {
        "taskType": task_type,
        "taskId": task.get("id"),
        "channel": CHANNEL,
        "checkVersion": True,
        "linkId": link_id,
        "pipeExt": {
            "taskType": task_type,
            "assignmentId": pipe.get("assignmentId") or "",
            **({"itemId": pipe.get("itemId")} if pipe.get("itemId") not in (None, "") else {}),
        },
        "actFlowCode": "apTaskDrawAward",
    }
    data = call("apTaskDrawAward", body)
    ensure_ok(data, "领取奖励")
    return data.get("data") or []
