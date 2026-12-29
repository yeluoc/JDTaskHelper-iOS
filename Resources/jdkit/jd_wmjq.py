# -*- coding: utf-8 -*-
'''
new Env('外卖抢金券');
25 19 * * * jd_wmjq.py
版本：20261115
'''
"""
外卖抢金券只做京豆任务：签到，以及图标是京豆的浏览。

数据来自 外卖抢金券.har（2026-11-09）。
页面 https://pro.m.jd.com/mall/active/2BGmkjr2mbi81R4ozsAR1ragZcyh/index.html
babelChannel=ttt130。任务 scene=jinquan3，appid=hourly-m。
任务接口 h5st appId=35fa0。
签名不带 t，字段是 functionId、appid、client、clientVersion、body。

1. 任务列表 sh_c_query_task_list
2. 做任务  sh_c_do_task

- 签到 assignmentType=5：只带 encryptAssignmentId。
- 浏览 assignmentType=1：先 actionType=1 领取，等 waitDuration 加 2 秒（至少 3 秒），再 actionType=0。
  交早了是 subCode=110，重新领取再等一轮。流程见 utils/task_interact.py。
- 京豆任务的图标文件名带 0153200200。砸金蛋机会是另一张图标，不做。
- 金券、砸金蛋、下单、消息订阅、桌面组件不做。

京豆只累计 rewardName 正好是京豆的数量。金券和其他奖品不计入。
位置用这次抓包的区划 12_978_4459_36521。
签名和请求都从活动页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import (
    BEAN,
    TYPE_BROWSE,
    TYPE_SIGN,
    as_int,
    bean_total,
    compact,
    plain_eid,
    success_rewards,
    task_done,
    titled,
)
from task_interact import BIZ_SHORT, InteractClient, ShoppingBrowse, View, busy_check, find_task, flat_view

API = "https://api.m.jd.com/client.action"
PAGE_ID = "2BGmkjr2mbi81R4ozsAR1ragZcyh"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=ttt130"
)

APPID = "hourly-m"
H5ST_TASK = "35fa0"
APP_KEY = "vygmwcxg14ui3jxw"
BEAN_ICON = "0153200200"
SCENE = "jinquan3"
AREA = "12_978_4459_36521"
LAT = "31.731216"
LNG = "119.937362"

BIZ_BUSY = (-106, -205, -300)


def bean_task(task: Dict[str, Any]) -> bool:
    """京豆任务和砸金蛋机会用的不是同一张图标。"""
    mapping = str((task.get("taskMaterialExt") or {}).get("taskMapping") or "")
    if BEAN_ICON in mapping:
        return True
    if mapping:
        return False
    text = f"{task.get('assignmentName') or ''}{task.get('assignmentDesc') or ''}"
    return BEAN in text

def busy_of(data: Dict[str, Any]) -> Tuple[int, str]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    return as_int(inner.get("bizCode"), 0), str(inner.get("bizMsg") or "")

class GoldCouponClient(InteractClient, ShoppingBrowse):
    page = PAGE
    min_wait = 1

    def call(self, function_id: str, body: Dict[str, Any], app_id: str) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version
        busy = busy_check(BIZ_BUSY, self.retries, busy_of)

        def send(_attempt: int):
            bridge = self.bridge()
            form = {
                "method": "POST",
                "functionId": function_id,
                "body": body_text,
                "appid": APPID,
                "clientVersion": client_version,
                "uuid": self.uuid,
                "openudid": self.openudid,
                "client": self.client,
                "loginType": "2",
                "pin": "undefined",
                "lat": LAT,
                "lng": LNG,
                "x_app_key": APP_KEY,
                "eid": plain_eid(self.eid_token),
                "x-api-eid-token": self.eid_token,
            }
            url = API + "?" + urlencode({"functionId": function_id})
            form["h5st"] = bridge.sign(function_id, body_text, app_id, APPID, self.client, client_version)
            return page_send(bridge, url, form, self.cookie)

        def check(data: Dict[str, Any], attempt: int) -> Optional[str]:
            message = str(data.get("message") or data.get("msg") or "")
            if "未登录" in message or str(data.get("code")) in {"3", "13"}:
                raise ApiError(f"未登录: {message or data.get('code')}", data.get("code"), data)
            return busy(data, attempt)

        return request_json(function_id, send, self.retries, check=check)

    def task_body(self, extra: Dict[str, Any]) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "scene": SCENE,
            "lat": LAT,
            "lng": LNG,
            "area": AREA,
            "gcLat": LAT,
            "gcLng": LNG,
            "lbsParamMap": {
                "svcType": "lbs",
                "lbsLng": LNG,
                "lbsLat": LAT,
                "provinceId": 12,
                "cityId": 978,
                "countyId": 4459,
                "townId": 36521,
            },
        }
        body.update(extra)
        return body

    def task_list(self) -> Tuple[List[Dict[str, Any]], int]:
        data = self.call(
            "sh_c_query_task_list",
            self.task_body({"viewStage": "taskList"}),
            H5ST_TASK,
        )
        if str(data.get("code")) != "0":
            raise ApiError(f"查询任务失败: {data.get('msg') or data.get('code')}", data.get("code"), data)
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        if str(info.get("subCode") or "0") not in {"0", ""}:
            raise ApiError(f"查询任务失败: {info.get('msg') or info.get('subCode')}", info.get("subCode"), data)
        rows = info.get("taskList") or []
        tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        return tasks, as_int(info.get("smashRemainCnt"))

    def do_task(self, extra: Dict[str, Any]) -> Dict[str, Any]:
        """返回 data 本身，就是这次的 assignmentResult。"""
        data = self.call("sh_c_do_task", self.task_body(extra), H5ST_TASK)
        if str(data.get("code")) != "0":
            raise ApiError(f"做任务失败: {data.get('msg') or data.get('code')}", data.get("code"), data)
        return data.get("data") if isinstance(data.get("data"), dict) else {}

    def report(self, title: str, result: Dict[str, Any]) -> None:
        # 这里的 successRewards 直接挂在结果上，没有 rewardsInfo 这一层。
        self.gain(title, bean_total(success_rewards({"rewardsInfo": result})))

    def browse_view(self, data: Dict[str, Any]) -> View:
        return flat_view(data)

    def browse_blocked(self, task: Dict[str, Any]) -> str:
        return ""

    def browse_short(self, code: int, result: Dict[str, Any]) -> bool:
        return as_int(result.get("subCode"), -1) == BIZ_SHORT or "浏览时间不足" in str(result.get("msg") or "")

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        extra = {
            "encryptAssignmentId": assignment_id,
            "itemId": str(item.get("itemId") or ""),
        }
        jump_url = str(item.get("url") or "")
        if jump_url:
            extra["jumpUrl"] = jump_url
        return self.do_task({**extra, "actionType": action})

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        tasks, _remain = self.task_list()
        return find_task(tasks, assignment_id)

    def sign(self, task: Dict[str, Any]) -> None:
        title = titled("签到", str(task.get("assignmentName") or ""))
        if task_done(task):
            print(f"{title}：已完成")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        self.finish(title, self.do_task({"encryptAssignmentId": assignment_id}))

    def run(self) -> None:
        try:
            tasks, _remain = self.task_list()
            chosen = [task for task in tasks if bean_task(task)]
            if not tasks:
                print("外卖抢金券：任务列表是空的")
            elif not chosen:
                print("外卖抢金券：没有京豆任务")
            else:
                for task in chosen:
                    if as_int(task.get("assignmentType")) == TYPE_SIGN:
                        self.sign(task)
                for task in chosen:
                    if as_int(task.get("assignmentType")) == TYPE_BROWSE:
                        self.browse(task)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

def main() -> None:
    run_main(
        lambda cookie: GoldCouponClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="只做京豆任务。金券、砸金蛋和其他奖品不做。",
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
