# -*- coding: utf-8 -*-
'''
new Env('看病买药');
39 11 * * * jd_kbmy.py
版本：20261115
'''
"""
看病买药频道：签到、首页来访，再做奖励是京豆的浏览任务。

数据来自 看病买药2.har（2026-11-10），页面脚本取自 看病买药.har。
页面 https://pro.m.jd.com/mall/active/3RLqT5qKR4uVAXKxezQTYL9ArSR2/index.html
sourceType=JDAPP_Kingkong_KBGY。接口发到 api.m.jd.com/api，appid=jdh-middle，h5st appId=4b818，
签名字段只有 functionId、appid、body。成功是 code=0000。

1. 任务首页  market_daily_pageIndex       body 带设备字段、taskVersion=1、channel=daily
2. 做任务    market_daily_doCompleteTask  body 带 assignmentType、encryptAssignmentId、actionType、itemId、设备字段、channel

- 浏览 assignmentType=1：actionType=1 领取，等够 assignmentDesc 里的秒数，再查任务首页。
  首页返回 activityToast，encryptAssignmentId 是这个任务、toastStatus=1 就是完成，没有单独的完成请求。
  抓包里做的是「去逛逛白条频道页」，奖励行 reachUpperLimit=1、库存只剩 1，完成后京豆余额没有变。
  所以奖励行 reachUpperLimit=1 的京豆当作已发完，这种任务不做，也不计入收益。
- 签到 assignmentType=5：actionType=0，京豆在返回的 successRewards 里。
- 首页来访 groupKey=baibaoxiang1：先 actionType=1 再 actionType=0。groupKey=baibaoxiang 只发 actionType=0。

签到和首页来访在抓包时已经做完，没有抓到请求，写法照页面脚本 main.3c9abb43.js，没有实际跑过。
下面这些不做：
- 下载京东健康 App（groupKey=downloadJDHApp）、固定到首页（groupKey=baibaoxianggukeng），要 App 本身配合。
- 加购 assignmentType=4，会往购物车里加商品，抓包里也没有。
- 奖励是健康能量的任务。
- 领奖 market_daily_doReceiveRewards 没有抓到请求。任务做完还有奖励待领时只打印提示。

京豆只累计 rewardName 正好是京豆的数量。
签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import BEAN, TYPE_BROWSE, TYPE_SIGN, as_int, compact, float_int, plain_eid, task_done, titled
from task_interact import ACTION_DO, ACTION_RECEIVE, BROWSE_EXTRA_SECONDS, InteractClient, find_task

API = "https://api.m.jd.com/api"
PAGE_ID = "3RLqT5qKR4uVAXKxezQTYL9ArSR2"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html?sourceType=JDAPP_Kingkong_KBGY"

APPID = "jdh-middle"
H5ST_APP = "4b818"
CHANNEL = "daily"
TASK_VERSION = 1
OK_CODE = "0000"
# 页面在京东 App 里时 platform 是 1。
PLATFORM_APP = 1

# 首页来访。baibaoxiang1 要先领取再完成。
VISIT_RECEIVE_FIRST = "baibaoxiang1"
VISIT_GROUPS = (VISIT_RECEIVE_FIRST, "baibaoxiang")

BROWSE_SECONDS = 5
BROWSE_RETRY_SECONDS = 5
MAX_BROWSE = 20
TOAST_DONE = 1
POOL_EMPTY = 1


def short_eid(token: str) -> str:
    """body 里的 eid 是设备令牌去掉 jdd03 前缀，截到 AAAA 之前。"""
    return plain_eid(token).split("AAAA", 1)[0]


def is_ok(data: Dict[str, Any]) -> bool:
    return str(data.get("code")) == OK_CODE


def message_of(data: Dict[str, Any]) -> str:
    return str(data.get("msg") or data.get("message") or data.get("code") or "")


def reward_rows(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def bean_count(rows: List[Dict[str, Any]], open_only: bool = False) -> int:
    """rewardName 正好是京豆的数量。open_only 时去掉已发完的奖励行。"""
    total = 0
    for row in rows:
        if str(row.get("rewardName") or "") != BEAN:
            continue
        if open_only and as_int(row.get("reachUpperLimit")) == POOL_EMPTY:
            continue
        value = row.get("rewardValue")
        total += float_int(row.get("quantity") if value is None else value)
    return total


def task_id(task: Dict[str, Any]) -> str:
    return str(task.get("encryptAssignmentId") or "")


def is_browse(task: Dict[str, Any]) -> bool:
    return as_int(task.get("assignmentType"), -1) == TYPE_BROWSE and bool(task.get("itemId"))


def skip_reason(task: Dict[str, Any]) -> str:
    """浏览任务不做的原因，能做返回空。"""
    rows = [row for row in reward_rows(task.get("rewardsList")) if str(row.get("rewardName") or "") == BEAN]
    if not rows:
        return "奖励不是京豆，不做"
    if all(as_int(row.get("reachUpperLimit")) == POOL_EMPTY for row in rows):
        return "京豆已发完，不做"
    return ""


def browse_seconds(task: Dict[str, Any]) -> int:
    matched = re.search(r"(\d+)\s*(?:s|秒)", str(task.get("assignmentDesc") or ""), flags=re.I)
    seconds = as_int(matched.group(1)) if matched else 0
    return seconds if seconds > 0 else BROWSE_SECONDS


def unclaimed(task: Dict[str, Any]) -> bool:
    """做完了，奖励要手动领，还有次数没领。"""
    rows = reward_rows(task.get("rewardsList"))
    manual = bool(rows) and as_int(rows[0].get("manualReward")) == 1
    return bool(task.get("completionFlag")) and manual and as_int(task.get("canReceiveTimes")) > 0


class MedicineClient(InteractClient):
    page = PAGE

    def device(self) -> Dict[str, Any]:
        profile = self.profile
        return {
            "platform": PLATFORM_APP,
            "osVersion": profile.os_version,
            "screen": profile.screen or "440*956",
            "eid": short_eid(self.eid_token),
            "client": "iOS" if self.client == "apple" else "android",
            "clientVersion": profile.client_version,
            "model": profile.d_model,
            "brand": profile.d_brand,
            "uuid": self.uuid,
            "networkType": "wifi",
        }

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        body_text = compact(body)

        def send(_attempt: int):
            bridge = self.bridge()
            form = {
                "appid": APPID,
                "functionId": function_id,
                "body": body_text,
                # client、clientVersion、t 传空，不签进去。
                "h5st": bridge.sign(function_id, body_text, H5ST_APP, APPID, "", "", ""),
                "x-api-eid-token": self.eid_token,
            }
            return page_send(bridge, f"{API}?functionId={function_id}", form, self.cookie)

        return request_json(function_id, send, self.retries)

    def page_index(self) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """任务列表和 activityToast。没有 toast 时是空字典。"""
        body = self.device()
        body["taskVersion"] = TASK_VERSION
        body["channel"] = CHANNEL
        data = self.call("market_daily_pageIndex", body)
        if not is_ok(data):
            raise ApiError(f"查询任务失败: {message_of(data)}", data.get("code"), data)
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        rows = inner.get("assignmentList")
        tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        toast = inner.get("activityToast") if isinstance(inner.get("activityToast"), dict) else {}
        return tasks, toast

    def do_task(self, task: Dict[str, Any], action: int) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "assignmentType": task.get("assignmentType"),
            "encryptAssignmentId": task_id(task),
            "actionType": action,
        }
        if task.get("itemId"):
            body["itemId"] = task.get("itemId")
        body.update(self.device())
        body["channel"] = CHANNEL
        return self.call("market_daily_doCompleteTask", body)

    def finish(self, title: str, data: Dict[str, Any]) -> None:
        if not is_ok(data):
            print(f"{title}：{message_of(data)}")
            return
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        self.gain(title, bean_count(reward_rows(inner.get("successRewards"))))

    def sign(self, task: Dict[str, Any]) -> None:
        title = titled("签到", str(task.get("assignmentName") or ""))
        if task_done(task):
            print(f"{title}：已完成")
            return
        self.finish(title, self.do_task(task, ACTION_DO))

    def visit(self, task: Dict[str, Any]) -> None:
        title = titled("访问", str(task.get("assignmentName") or ""))
        if task_done(task):
            print(f"{title}：已完成")
            return
        if str(task.get("groupKey") or "") == VISIT_RECEIVE_FIRST:
            started = self.do_task(task, ACTION_RECEIVE)
            if not is_ok(started):
                print(f"{title}：{message_of(started)}")
                return
        self.finish(title, self.do_task(task, ACTION_DO))

    def browse(self, task: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """做一个浏览任务。返回完成后重新拉到的任务列表，没拉到返回 None。"""
        title = titled("浏览", str(task.get("assignmentName") or ""))
        assignment_id = task_id(task)
        started = self.do_task(task, ACTION_RECEIVE)
        if not is_ok(started):
            print(f"{title}：{message_of(started)}")
            return None
        seconds = browse_seconds(task) + BROWSE_EXTRA_SECONDS
        print(f"{title}：等待 {seconds} 秒")
        pause(seconds)
        tasks: List[Dict[str, Any]] = []
        for attempt in range(2):
            tasks, toast = self.page_index()
            if str(toast.get("encryptAssignmentId") or "") == assignment_id:
                if as_int(toast.get("toastStatus")) == TOAST_DONE:
                    self.gain(title, bean_count(reward_rows(toast.get("rewardsList")), open_only=True))
                else:
                    print(f"{title}：{toast.get('toastMsg') or '没有完成'}")
                return tasks
            current = find_task(tasks, assignment_id)
            if current is not None and task_done(current):
                self.gain(title, 0)
                return tasks
            if attempt == 0:
                print(f"{title}：还没完成，再等 {BROWSE_RETRY_SECONDS} 秒")
                pause(BROWSE_RETRY_SECONDS)
        print(f"{title}：没有完成")
        return tasks

    def browse_all(self, tasks: List[Dict[str, Any]]) -> None:
        """首页每次只给几个浏览任务，做完一个重新拉列表再挑下一个。"""
        tried: set = set()
        for _ in range(MAX_BROWSE):
            task = next(
                (
                    row
                    for row in tasks
                    if is_browse(row) and not task_done(row) and task_id(row) not in tried and not skip_reason(row)
                ),
                None,
            )
            if task is None:
                break
            tried.add(task_id(task))
            refreshed = self.browse(task)
            if refreshed is not None:
                tasks = refreshed
        for row in tasks:
            if not is_browse(row):
                continue
            title = titled("浏览", str(row.get("assignmentName") or ""))
            if unclaimed(row):
                print(f"{title}：有奖励待领取，请在 App 里手动领")
            elif not task_done(row) and task_id(row) not in tried and skip_reason(row):
                print(f"{title}：{skip_reason(row)}")

    def run(self) -> None:
        try:
            tasks, _toast = self.page_index()
            if not tasks:
                print("看病买药：任务列表是空的")
            else:
                for task in tasks:
                    if as_int(task.get("assignmentType"), -1) == TYPE_SIGN:
                        self.sign(task)
                    elif str(task.get("groupKey") or "") in VISIT_GROUPS:
                        self.visit(task)
                self.browse_all(tasks)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: MedicineClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="只做签到、首页来访和奖励是京豆的浏览任务。下载京东健康 App、固定到首页、加购不做。",
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
