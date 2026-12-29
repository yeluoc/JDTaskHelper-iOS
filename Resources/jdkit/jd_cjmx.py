# -*- coding: utf-8 -*-
'''
new Env('超级明星');
22 16 * * * jd_cjmx.py
版本：20261211
'''
"""
超级明星频道：签到、浏览任务，做完再抽奖。

数据来自 抓包/超级明星.har（2026-12-11）。
页面 https://pro.m.jd.com/mall/active/42JPPcGwp3RnsaWBEzDUy5gUDLwL/index.html
babelChannel=ttt5，mTabId=3ejBfFZtaQMQ4RYpBxHekmm9vyrs。
appid=newtry，h5st appId=35fa0，channelId=4019005。

1. 任务列表  common_task_list
2. 做任务    common_do_task
3. 抽奖      common_do_task，ext.doReceiveRewards=1。奖励要手动领的，完成后再抽。

- 签到 assignmentType=5。itemId 取 ext.sign1.itemId。status=2 或已经完成就跳过。
- 从首页访问是 assignmentType=10325，itemId 取 itemInfoList。访问小程序不做。
- 浏览 assignmentType=1。waitDuration 大于 0，或 outerTaskType 是 7、8、9 时先 actionType=1 领取，
  等 waitDuration 加 2 秒，再 actionType=0 完成。交早了是浏览时间不足，再等一轮。
  次数没满就重新拉列表，换下一条会场。
- 桌面小组件、邀请好友不做。

京豆只累计 rewardName 正好是京豆的数量。抽奖没出京豆打印已完成。
单个任务失败继续下一个。签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, assignment_of, bean_total, compact, success_rewards, task_done
from task_interact import COUNTDOWN_OUTER, InteractClient, venue_item

API = "https://api.m.jd.com/"
PAGE_ID = "42JPPcGwp3RnsaWBEzDUy5gUDLwL"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId=3ejBfFZtaQMQ4RYpBxHekmm9vyrs&babelChannel=ttt5"
)
APPID = "newtry"
H5ST_APP = "35fa0"
CHANNEL_ID = "4019005"
AREA = "12_978_4459_36521"
TYPE_SIGN = 5
TYPE_BROWSE = 1
TYPE_VISIT = 10325
BROWSE_EXTRA_SECONDS = 2
MAX_ROUNDS = 8
BUSY = (-100, -106, -114, -205, -300)
OK_SUB = {"0", "1", "2", "103"}
SIGNED_TODAY = 2


class StarClient(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.bridge()
        self.tasks: List[Dict[str, Any]] = []

    def _query(self, function_id: str, stamp: str) -> Dict[str, str]:
        return {
            "area": AREA,
            "clientVersion": self.profile.client_version,
            "client": self.client,
            "loginType": "2",
            "t": stamp,
            "appid": APPID,
            "xAPIClientLanguage": "zh_CN",
            "functionId": function_id,
            "uuid": self.uuid,
            "d_model": self.profile.d_model,
            "d_brand": self.profile.d_brand,
            "model": self.profile.d_model,
            "osVersion": self.profile.os_version,
        }

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            body_text = compact(body)
            form = {
                "body": body_text,
                "h5st": bridge.sign(
                    function_id,
                    body_text,
                    H5ST_APP,
                    APPID,
                    self.client,
                    self.profile.client_version,
                    stamp,
                ),
                "x-api-eid-token": self.eid_token,
            }
            return page_send(bridge, API + "?" + urlencode(self._query(function_id, stamp)), form, self.cookie)

        return request_json(function_id, send, self.retries, zero_retry=False, check=self._busy_check())

    def _busy_check(self):
        def check(data: Dict[str, Any], attempt: int) -> Optional[str]:
            inner = data.get("data") if isinstance(data.get("data"), dict) else {}
            code = as_int(inner.get("bizCode"), 0)
            if code in BUSY and attempt < self.retries:
                return str(inner.get("bizMsg") or code)
            return None

        return check

    def refresh(self) -> None:
        data = self.call(
            "common_task_list",
            {"ext": {"queryReceiveTimes": 1}, "extMap": {"sceneType": 2}, "channelId": CHANNEL_ID},
        )
        self._raise_if_failed(data, "获取任务列表")
        info = (((data.get("data") or {}).get("result") or {}).get("taskInfo") or {})
        tasks = info.get("taskList") or []
        if not isinstance(tasks, list):
            raise ApiError("任务列表格式异常", payload=data)
        self.tasks = [row for row in tasks if isinstance(row, dict)]

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def do_task(self, body: Dict[str, Any], action: str) -> Dict[str, Any]:
        data = self.call("common_do_task", body)
        self._raise_if_failed(data, action)
        return data

    def run(self) -> None:
        try:
            self.refresh()
            if not self.tasks:
                print("超级明星：任务列表是空的")
            ids = [str(task.get("encryptAssignmentId") or "") for task in self.tasks]
            for assignment_id in ids:
                task = self.find(assignment_id)
                if not task or not assignment_id:
                    continue
                if skipped(task):
                    continue
                kind = as_int(task.get("assignmentType"), -1)
                try:
                    if kind == TYPE_SIGN:
                        self.do_sign(assignment_id)
                    elif kind == TYPE_VISIT:
                        self.do_visit(assignment_id)
                    elif kind == TYPE_BROWSE:
                        self.do_browse(assignment_id)
                except (ApiError, H5stError) as exc:
                    print(f"{task_name(task)} 失败：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def do_sign(self, assignment_id: str) -> None:
        task = self.find(assignment_id)
        if not task:
            return
        name = task_name(task)
        info = sign_info(task)
        if can_receive(task):
            self.claim(task, str(info.get("itemId") or "1"))
            return
        if task_done(task) or as_int(info.get("status")) == SIGNED_TODAY:
            return
        item_id = str(info.get("itemId") or "1")
        data = self.do_task(self.action_body(assignment_id, item_id, 0, None), "签到")
        self.refresh()
        fresh = self.find(assignment_id) or task
        if manual_reward(fresh) or can_receive(fresh):
            self.claim(fresh, item_id)
            return
        self.note("签到", name, data)

    def do_visit(self, assignment_id: str) -> None:
        task = self.find(assignment_id)
        if not task:
            return
        if can_receive(task):
            self.claim(task, None)
            return
        if task_done(task):
            return
        item = visit_item(task)
        if not item:
            print(f"完成 {task_name(task)}：没有入口")
            return
        item_id = str(item.get("itemId") or "")
        data = self.do_task(self.action_body(assignment_id, item_id, 0, None), "完成")
        self.refresh()
        fresh = self.find(assignment_id) or task
        if manual_reward(fresh) or can_receive(fresh):
            self.claim(fresh, None)
            return
        self.note("完成", task_name(fresh), data)

    def do_browse(self, assignment_id: str) -> None:
        for _ in range(MAX_ROUNDS):
            task = self.find(assignment_id)
            if not task:
                return
            if can_receive(task):
                item = venue_item(task)
                self.claim(task, str((item or {}).get("itemId") or "") or None)
                continue
            if task_done(task):
                return
            item = venue_item(task)
            if not item:
                print(f"浏览 {progress_title(task_name(task), task)}：没有可浏览的入口")
                return
            before = as_int(task.get("completionCnt"))
            data = self.finish_browse(task, assignment_id, item)
            self.refresh()
            fresh = self.find(assignment_id)
            if fresh and (can_receive(fresh) or manual_reward(fresh)):
                self.claim(fresh, str(item.get("itemId") or ""))
                continue
            shown = fresh or task
            if as_int(shown.get("completionCnt")) <= before:
                return
            self.note("浏览", progress_title(task_name(shown), shown), data)

    def finish_browse(self, task: Dict[str, Any], assignment_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "")
        ext = task.get("ext") or {}
        wait = as_int(ext.get("waitDuration"))
        outer = as_int(ext.get("outerTaskType"), -1)
        if wait > 0 or outer in COUNTDOWN_OUTER:
            self.do_task(
                self.action_body(assignment_id, item_id, 1, None, {"jumpUrl": item.get("url") or ""}),
                "领取浏览",
            )
            pause(max(wait, 1) + BROWSE_EXTRA_SECONDS)
        body = self.action_body(assignment_id, item_id, 0, None)
        try:
            return self.do_task(body, "完成浏览")
        except ApiError as exc:
            if "浏览时间不足" not in str(exc):
                raise
            pause(BROWSE_EXTRA_SECONDS)
            return self.do_task(body, "完成浏览")

    def claim(self, task: Dict[str, Any], item_id: Optional[str]) -> None:
        assignment_id = str(task.get("encryptAssignmentId") or "")
        name = progress_title(task_name(task), task)
        try:
            data = self.do_task(self.action_body(assignment_id, item_id, 0, 1), "抽奖")
        except (ApiError, H5stError) as exc:
            print(f"抽奖 {name} 失败：{exc}")
            return
        self.note("抽奖", name, data)
        self.refresh()

    def action_body(
        self,
        assignment_id: str,
        item_id: Optional[str],
        action: int,
        receive: Optional[int],
        ext: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "channelId": CHANNEL_ID,
            "itemId": item_id,
            "assignmentId": assignment_id,
            "actionType": action,
        }
        if ext is None:
            body["ext"] = {"doReceiveRewards": receive}
        else:
            body["ext"] = ext
        return body

    def note(self, label: str, name: str, data: Dict[str, Any]) -> None:
        beans = bean_total(success_rewards(assignment_of(data)))
        self.gain(f"{label} {name}".strip(), beans)

    @staticmethod
    def _raise_if_failed(data: Dict[str, Any], action: str) -> None:
        code = data.get("code")
        if str(code) not in ("0", "200"):
            message = data.get("msg") or data.get("message") or "未知错误"
            raise ApiError(f"{action}失败: code={code} msg={message}", code, data)
        inner = data.get("data")
        if not isinstance(inner, dict):
            return
        biz = inner.get("bizCode")
        if biz not in (0, "0", None):
            message = inner.get("bizMsg") or inner.get("message") or "未知错误"
            raise ApiError(f"{action}失败: bizCode={biz} msg={message}", biz, data)
        result = assignment_of(data)
        if not result:
            return
        sub = result.get("subCode")
        if sub is None or str(sub) in OK_SUB:
            return
        message = result.get("msg") or "未知错误"
        raise ApiError(f"{action}失败: subCode={sub} msg={message}", sub, data)


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("assignmentName") or "任务").strip() or "任务"


def skipped(task: Dict[str, Any]) -> bool:
    name = task_name(task)
    if "小程序" in name or "小组件" in name:
        return True
    return as_int(task.get("assignmentType"), -1) in (0, 2)


def sign_info(task: Dict[str, Any]) -> Dict[str, Any]:
    raw = (task.get("ext") or {}).get("sign1") or (task.get("ext") or {}).get("sign") or {}
    return raw if isinstance(raw, dict) else {}


def visit_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rows = (task.get("ext") or {}).get("itemInfoList") or []
    if not isinstance(rows, list):
        return None
    fallback = None
    for row in rows:
        if not isinstance(row, dict) or not row.get("itemId"):
            continue
        if as_int(row.get("status"), 1) == 1:
            return row
        fallback = fallback or row
    return fallback


def manual_reward(task: Dict[str, Any]) -> bool:
    rewards = task.get("rewards") or []
    if not isinstance(rewards, list):
        return False
    return any(isinstance(row, dict) and as_int(row.get("manualReward")) == 1 for row in rewards)


def can_receive(task: Dict[str, Any]) -> bool:
    return as_int(task.get("canReceiveTimes")) > 0


def progress_title(name: str, task: Dict[str, Any]) -> str:
    limit = as_int(task.get("assignmentTimesLimit"), 1)
    if limit <= 1:
        return name
    current = as_int(task.get("completionCnt"))
    if current <= 0:
        current = 1
    if current > limit:
        current = limit
    return f"{name}({current}/{limit})"


def main() -> None:
    run_main(
        lambda cookie: StarClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
