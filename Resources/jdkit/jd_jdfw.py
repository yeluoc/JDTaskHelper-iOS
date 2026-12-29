# -*- coding: utf-8 -*-
'''
new Env('京东服务');
11 3 * * * jd_jdfw.py
版本：20261115
'''
"""
京东服务频道：签到、京豆浏览，做完再抽京豆。

数据来自 京东服务.har（2026-11-10）。
页面 https://pro.m.jd.com/mall/active/jpeZLX5Lb3gpwH98tAaB8Y1HY99/index.html
babelChannel=ttt1，source=1。appid=JDHOME_TARO，h5st appId=35fa0，x_app_key=vygmwcxg14ui3jxw。
签名不带 t，字段是 functionId、appid、client、clientVersion、body。

1. 任务列表  checkInTaskList
2. 做任务    checkInTaskDo
3. 抽京豆    checkInTaskLuckyDraw

- 签到 assignmentType=5。这次抓包当天 18:33 已经签过，领了 3 个京豆，包里没有签到那一次请求。
  未签到时按列表里的签到任务提交 checkInTaskDo，带 encryptAssignmentId、itemId、actionType=0。
- 浏览 assignmentType=1，且奖励名是京豆：waitDuration 大于 0 时先 actionType=1 领取，
  等 waitDuration 加 2 秒，再 actionType=0 完成。交早了是「浏览时间不足」，重新领取再等一轮。
  waitDuration 为 0 的（这次是看视频）直接 actionType=0。
  完成后列表 canReceiveTimes 大于 0 才抽京豆，body 带 doReceiveRewards=1。
  次数没满就重新拉列表，用新的会场继续。点商品每次只给一个。
- 安装小组件、邀请好友，以及奖励不是京豆的任务不做。

京豆只累计 rewardName 正好是京豆的数量。频道任务奖励和其他奖品不计入。
位置用这次抓包的区划 12_978_4459_36521。
签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import (
    BEAN,
    TYPE_BROWSE,
    TYPE_SIGN,
    as_int,
    bean_total,
    compact,
    task_done,
    titled,
)
from task_interact import (
    ACTION_DO,
    ACTION_RECEIVE,
    BROWSE_EXTRA_SECONDS,
    SUB_COMPLETED,
    SUB_DONE,
    SUB_RECEIVED,
    InteractClient,
    find_task,
)

API = "https://api.m.jd.com/"
PAGE_ID = "jpeZLX5Lb3gpwH98tAaB8Y1HY99"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?source=1&mTabId="
    + PAGE_ID
    + "&babelChannel=ttt1"
)

APPID = "JDHOME_TARO"
H5ST_APP = "35fa0"
APP_KEY = "vygmwcxg14ui3jxw"
AREA = "12_978_4459_36521"
LAT = "31.731216"
LNG = "119.937362"
SOURCE = "1"


def bean_rows(data: Dict[str, Any]) -> int:
    rows = data.get("doTaskJdList") or []
    if not isinstance(rows, list):
        return 0
    return bean_total(row for row in rows if isinstance(row, dict))


def bean_browse(task: Dict[str, Any]) -> bool:
    if as_int(task.get("assignmentType")) != TYPE_BROWSE:
        return False
    for row in task.get("rewardsList") or []:
        if isinstance(row, dict) and str(row.get("rewardName") or "") == BEAN:
            return True
    return False


def pending_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """status=1 是还没浏览，浏览完变成 2。"""
    for row in task.get("subTaskList") or []:
        if isinstance(row, dict) and row.get("itemId") and as_int(row.get("status"), 1) == 1:
            return row
    return None


def message_of(data: Dict[str, Any]) -> str:
    return str(data.get("msg") or data.get("message") or data.get("subCode") or "")


def already_done(data: Dict[str, Any]) -> bool:
    sub = str(data.get("subCode") or "")
    if sub == SUB_COMPLETED:
        return True
    text = message_of(data)
    return any(mark in text for mark in ("已完成", "已签", "已经签", "已领取"))


def too_short(data: Dict[str, Any]) -> bool:
    return str(data.get("subCode") or "") == "110" or "浏览时间不足" in message_of(data)


class ServiceClient(InteractClient):
    page = PAGE

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version

        def send(_attempt: int):
            bridge = self.bridge()
            form = {
                "functionId": function_id,
                "appid": APPID,
                "client": self.client,
                "clientVersion": client_version,
                "uuid": self.uuid,
                "openudid": self.openudid,
                "x-api-eid-token": self.eid_token,
                "x_app_key": APP_KEY,
                "area": AREA,
                "body": body_text,
            }
            screen = str(self.profile.screen or "").strip()
            if screen:
                form["screen"] = screen
            form["h5st"] = bridge.sign(function_id, body_text, H5ST_APP, APPID, self.client, client_version)
            url = API + "?" + urlencode({"functionId": function_id})
            return page_send(bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries, check=self._check)

    def _check(self, data: Dict[str, Any], _attempt: int) -> None:
        text = message_of(data)
        if "未登录" in text or str(data.get("code")) in {"3", "13"}:
            raise ApiError(f"未登录: {text or data.get('code')}", data.get("code"), data)
        return None

    def task_body(self, param: Dict[str, Any], app: bool = False) -> Dict[str, Any]:
        inner = {"requestScene": 0}
        inner.update(param)
        body: Dict[str, Any] = {
            "gcLat": LAT,
            "gcLng": LNG,
            "lbsParamMap": {
                "svcType": "",
                "lbsLng": LNG,
                "lbsLat": LAT,
                "provinceId": 12,
                "cityId": 978,
                "countyId": 4459,
                "townId": 36521,
            },
            "supportNewChannel": "2",
            "checkInTaskParamMap": inner,
            "source": SOURCE,
        }
        if app:
            body["isJdApp"] = True
        return body

    def task_list(self) -> Dict[str, Any]:
        data = self.call(
            "checkInTaskList",
            self.task_body({"showCustomTaskFlag": False}, app=True),
        )
        if str(data.get("code")) != "0":
            raise ApiError(f"查询任务失败: {message_of(data) or data.get('code')}", data.get("code"), data)
        return data

    def do_task(self, param: Dict[str, Any]) -> Dict[str, Any]:
        data = self.call("checkInTaskDo", self.task_body(param))
        if str(data.get("code")) != "0":
            raise ApiError(f"做任务失败: {message_of(data) or data.get('code')}", data.get("code"), data)
        return data

    def draw(self, assignment_id: str) -> Dict[str, Any]:
        data = self.call(
            "checkInTaskLuckyDraw",
            self.task_body({"encryptAssignmentId": assignment_id, "doReceiveRewards": 1}),
        )
        if str(data.get("code")) != "0":
            raise ApiError(f"抽京豆失败: {message_of(data) or data.get('code')}", data.get("code"), data)
        return data

    def tasks_of(self, data: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
        rows = data.get(key) or []
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def claim(self, title: str, assignment_id: str, times: int) -> None:
        for index in range(max(times, 1)):
            result = self.draw(assignment_id)
            if str(result.get("subCode") or "") == SUB_DONE:
                self.gain(title, bean_rows(result))
                continue
            if already_done(result) and index == 0:
                print(f"{title}：已完成")
            elif not already_done(result):
                print(f"{title}：{message_of(result)}")
            return

    def sign(self, task: Dict[str, Any]) -> None:
        title = titled("签到", str(task.get("assignmentName") or ""))
        if task_done(task) or as_int(task.get("todayCheckInState")) == 1:
            print(f"{title}：已完成")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        result = self.do_task(
            {
                "encryptAssignmentId": assignment_id,
                "itemId": str(task.get("itemId") or "1"),
                "actionType": ACTION_DO,
            }
        )
        if already_done(result):
            print(f"{title}：已完成")
            return
        if str(result.get("subCode") or "") != SUB_DONE:
            print(f"{title}：{message_of(result)}")
            return
        beans = bean_rows(result)
        if beans:
            self.gain(title, beans)
            return
        refreshed = find_task(self.tasks_of(self.task_list(), "checkInTaskList"), assignment_id) or {}
        times = as_int(refreshed.get("canReceiveTimes"))
        if times > 0:
            self.claim(titled("抽奖", str(task.get("assignmentName") or "")), assignment_id, times)
            return
        self.gain(title, 0)

    def browse_once(self, label: str, assignment_id: str, item: Dict[str, Any], wait: int) -> bool:
        param = {
            "encryptAssignmentId": assignment_id,
            "itemId": str(item.get("itemId") or ""),
        }
        jump_url = str(item.get("url") or "")
        if jump_url:
            param["jumpUrl"] = jump_url
        for attempt in range(2):
            if wait > 0:
                started = self.do_task({**param, "actionType": ACTION_RECEIVE})
                sub = str(started.get("subCode") or "")
                if already_done(started):
                    print(f"{label}：已完成")
                    return False
                if sub == SUB_DONE:
                    self.gain(label, bean_rows(started))
                    return True
                if sub not in SUB_RECEIVED:
                    print(f"{label}：{message_of(started)}")
                    return False
                seconds = wait + BROWSE_EXTRA_SECONDS
                print(f"{label}：等待 {seconds} 秒")
                pause(seconds)
            finished = self.do_task({**param, "actionType": ACTION_DO})
            if too_short(finished) and attempt == 0:
                print(f"{label}：浏览时间不足，重新领取")
                continue
            if already_done(finished):
                print(f"{label}：已完成")
                return False
            if str(finished.get("subCode") or "") != SUB_DONE:
                print(f"{label}：{message_of(finished)}")
                return False
            self.gain(label, bean_rows(finished))
            return True
        return False

    def browse(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "")
        title = titled("浏览", name)
        limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
        done = as_int(task.get("completionCnt"))
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if task_done(task) and as_int(task.get("canReceiveTimes")) <= 0:
            print(f"{title}：已完成")
            return
        current = task
        started = done
        for _ in range(limit + 3):
            times = as_int(current.get("canReceiveTimes"))
            if times > 0:
                self.claim(titled("抽奖", name), assignment_id, times)
                refreshed = find_task(self.tasks_of(self.task_list(), "browseTaskList"), assignment_id)
                if refreshed is None or task_done(refreshed):
                    return
                current = refreshed
                done = max(done, as_int(current.get("completionCnt")))
                continue
            if task_done(current):
                if done == started:
                    print(f"{title}：已完成")
                return
            item = pending_item(current)
            if item is None:
                if done == started:
                    print(f"{title}：没有可浏览的会场")
                return
            label = f"{title}({done + 1}/{limit})" if limit > 1 else title
            wait = max(as_int(current.get("waitDuration")), 0)
            if not self.browse_once(label, assignment_id, item, wait):
                return
            done += 1
            refreshed = find_task(self.tasks_of(self.task_list(), "browseTaskList"), assignment_id)
            if refreshed is None:
                return
            current = refreshed
            done = max(done, as_int(current.get("completionCnt")))
            if task_done(current) and as_int(current.get("canReceiveTimes")) <= 0:
                return

    def run(self) -> None:
        try:
            data = self.task_list()
            signs = self.tasks_of(data, "checkInTaskList")
            browses = [task for task in self.tasks_of(data, "browseTaskList") if bean_browse(task)]
            if not signs and not browses:
                print("京东服务：没有签到或京豆浏览")
            for task in signs:
                if as_int(task.get("assignmentType")) == TYPE_SIGN:
                    self.sign(task)
            for task in browses:
                self.browse(task)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: ServiceClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
