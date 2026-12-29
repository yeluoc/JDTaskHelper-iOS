# -*- coding: utf-8 -*-
"""京豆频道签到：查签到组件，再签到领京豆。导入名是 task_sign。

京东秒杀（jd_jdms.py）在用。别的频道接这一套时只是页面、查签到的渠道字段、commonScene 和兜底任务号不同。

1. 查签到  findBeanSceneNew             appid=signed_wh5_ihub  h5st appId=ed9a2  client=apple
2. 签到    bff_rightsCenter_interaction appid=signed_wh5       h5st appId=90b26  client=ios

签到任务从 findBeanSceneNew 的 signComponentInfoResult 取 assignmentType=5 或 ext.extraType=sign 的项，
已完成就不再请求。查签到没带回任务时用兜底任务号。京豆只累计奖励名正好是京豆的数量。
签名和请求都从活动页面里的浏览器发出，浏览器第一次请求时才打开。表单里的设备字段用账号自己的抓包。
"""

from typing import Any, Dict, List, Optional

from account_common import apply_device, carried_earnings
from edge_bridge import ApiError, EdgeBridge, page_send, request_json
from task_common import BEAN, TYPE_SIGN, as_int, compact, plain_eid, print_gain

API = "https://api.m.jd.com/client.action"
H5ST_SCENE = "ed9a2"
H5ST_SIGN = "90b26"
APP_SCENE = "signed_wh5_ihub"
APP_SIGN = "signed_wh5"


def bean_count(data: Dict[str, Any]) -> int:
    """签到返回 rs.rewardsInfo.successRewards 里奖励名是京豆的数量。"""
    rewards = ((data.get("rs") or {}).get("rewardsInfo") or {}).get("successRewards") or {}
    if not isinstance(rewards, dict):
        return 0
    total = 0
    for value in rewards.values():
        rows = value if isinstance(value, list) else [value]
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("rewardName") or row.get("prizeName") or "")
            if name != BEAN:
                continue
            total += as_int(row.get("quantity"))
    return total


def is_done_message(text: str) -> bool:
    return any(mark in text for mark in ("已完成", "已签", "已经签", "明天再来"))


class BeanSceneSign:
    """一个账号在一个京豆频道页面里签到。

    scene_body 是查签到 body，common_scene 是签到的 commonScene 和 sceneType，
    fallback_assignment 是查签到没带回任务时用的签到任务号。
    """

    def __init__(
        self,
        cookie: str,
        page: str,
        scene_body: Dict[str, Any],
        common_scene: str,
        fallback_assignment: str,
        area: str,
        user_agent: str = "",
        timeout: float = 15,
        retries: int = 3,
        headless: Optional[str] = "接口会被判定为 403",
    ):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.page = page
        self.scene_body = dict(scene_body)
        self.common_scene = common_scene
        self.fallback_assignment = fallback_assignment
        self.area = area
        self.headless = headless
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _bridge_or_open(self) -> EdgeBridge:
        if self._bridge is None:
            self._bridge = EdgeBridge(self.user_agent, self.page, headless=self.headless)
        return self._bridge

    def call(
        self,
        function_id: str,
        body: Dict[str, Any],
        form: Dict[str, str],
        app_id: str,
        appid: str,
        client: str = "",
    ) -> Dict[str, Any]:
        url = f"{API}?functionId={function_id}"
        body_text = compact(body)
        client_version = self.profile.client_version if client else ""
        self._bridge_or_open()

        def send(_attempt: int):
            bridge = self._bridge_or_open()
            signed = dict(form)
            signed["body"] = body_text
            signed["h5st"] = bridge.sign(function_id, body_text, app_id, appid, client, client_version)
            return page_send(bridge, url, signed, self.cookie)

        return request_json(function_id, send, self.retries)

    def device_form(self, client: str) -> Dict[str, str]:
        profile = self.profile
        return {
            "client": client,
            "screen": profile.screen or "440*956",
            "networkType": "wifi",
            "openudid": self.openudid,
            "uuid": self.uuid,
            "clientVersion": profile.client_version,
            "d_model": profile.d_model,
            "osVersion": profile.os_version,
            "eid": plain_eid(self.eid_token),
            "x-api-eid-token": self.eid_token,
        }

    def query_sign(self) -> List[Dict[str, Any]]:
        device = self.device_form("apple")
        form = {
            "functionId": "findBeanSceneNew",
            "body": "",
            "appid": APP_SCENE,
            "client": device["client"],
            "screen": device["screen"],
            "networkType": device["networkType"],
            "openudid": device["openudid"],
            "build": self.profile.build,
            "area": self.area,
            "uemps": "0-2-999",
            "ext": compact({"prstate": "0"}),
            "uuid": device["uuid"],
            "clientVersion": device["clientVersion"],
            "d_model": device["d_model"],
            "osVersion": device["osVersion"],
            "loginType": "2",
            "eid": device["eid"],
            "x-api-eid-token": device["x-api-eid-token"],
        }
        data = self.call("findBeanSceneNew", self.scene_body, form, H5ST_SCENE, APP_SCENE, "apple")
        if str(data.get("code")) != "0":
            msg = data.get("msg") or data.get("message") or data.get("code")
            raise ApiError(f"查询签到失败: {msg}", data.get("code"), data)
        tasks = (data.get("data") or {}).get("signComponentInfoResult") or []
        if not isinstance(tasks, list):
            return []
        return [task for task in tasks if isinstance(task, dict)]

    def do_sign(self, assignment_id: str) -> Dict[str, Any]:
        body = {
            "scene": "commonDoInteractiveAssignment",
            "activityCode": "beanDailySign",
            "businessScenario": "jingDouCenter",
            "commonScene": self.common_scene,
            "assignmentId": assignment_id,
        }
        device = self.device_form("ios")
        form = {
            "functionId": "bff_rightsCenter_interaction",
            "body": "",
            "sceneType": self.common_scene,
            "appid": APP_SIGN,
            "client": device["client"],
            "screen": device["screen"],
            "networkType": device["networkType"],
            "openudid": device["openudid"],
            "uuid": device["uuid"],
            "clientVersion": device["clientVersion"],
            "d_model": device["d_model"],
            "osVersion": device["osVersion"],
            "loginType": "2",
            "eid": device["eid"],
            "x-api-eid-token": device["x-api-eid-token"],
        }
        return self.call("bff_rightsCenter_interaction", body, form, H5ST_SIGN, APP_SIGN, "ios")

    def sign(self) -> None:
        tasks = self.query_sign()
        pending = []
        for task in tasks:
            ext = task.get("ext") or {}
            if task.get("assignmentType") != TYPE_SIGN and ext.get("extraType") != "sign":
                continue
            name = str(task.get("assignmentName") or "签到")
            if task.get("completionFlag"):
                print(f"签到 {name}：已完成")
                continue
            assignment_id = str(task.get("encryptAssignmentId") or "")
            if assignment_id:
                pending.append((name, assignment_id))
        if not tasks:
            pending.append(("签到", self.fallback_assignment))
        if not pending and tasks:
            return
        for name, assignment_id in pending:
            data = self.do_sign(assignment_id)
            message = str(data.get("msg") or data.get("displayMsg") or data.get("message") or "")
            if str(data.get("code")) != "0":
                if is_done_message(message):
                    print(f"签到 {name}：已完成")
                    continue
                raise ApiError(f"签到失败: {message or data.get('code')}", data.get("code"), data)
            beans = bean_count(data)
            self.beans += beans
            print_gain(f"签到 {name}", beans)
