# -*- coding: utf-8 -*-
'''
new Env('砸金蛋');
39 13 * * * jd_zjd.py
版本：20261115
'''
"""
9.9包邮频道：只做奖励提示里带「京豆」的签到和浏览。抽奖次数、首页进入和砸蛋不做。

数据来自 砸金蛋.har（2026-11-06）。抓包时没有砸蛋机会，砸蛋请求照页面楼层
ifloors/00040815 里的 doLotteryTask 写。
页面 https://pro.m.jd.com/mall/active/3iXU1kvcZaGz6Xf9L3cJ9aCS6ShN/index.html
babelChannel=ttt204。接口都发到 api.m.jd.com/，appid=SecKill2020，h5st appId=39e8e，
签名字段是 functionId、t、appid、client、clientVersion、body。

1. 任务列表  interact_pre_executor  channelCode=bargain sceneCode=task_list
2. 做任务    interact_executor      channelCode=bargain sceneCode=do_task alias=doInteractTask

- 只做 rewards 的名称或说明里带「京豆」的任务。奖励是抽奖次数的浏览、首页进入和砸蛋不做。
- 签到 assignmentType=5：actionType=0，itemId 取 ext.sign1.itemId。ext.sign1.status=2 是今天已签。
- 浏览 assignmentType=1：流程见 utils/task_interact.py。交早了是 bizCode=110「浏览时间不足」，
  页面会重新领取再等一轮。会场倒计时领取时 ext.jumpUrl 填链接，其余倒计时填 itemId。
  点商品、浏览广告页面（subTaskType=112）每次列表只给一个商品，做完重新拉列表换下一个。
  这两个只调任务接口，不请求商品里的广告曝光和点击上报。

assignmentType=0 的小组件、主访金蛋、非转主由桌面组件或别的入口触发，这里不做。
京豆只累计 rewardName 正好是京豆的数量。同一次返回里的红包另记一行。

签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import (
    BEAN,
    TYPE_BROWSE,
    TYPE_ENTRY,
    TYPE_SIGN,
    as_int,
    assignment_of,
    biz_of,
    compact,
    ensure_ok,
    money_text,
    titled,
)
from task_interact import (
    ACTION_DO,
    ACTION_RECEIVE,
    BIZ_SHORT,
    SUB_DONE,
    SUB_RECEIVED,
    InteractClient,
    ShoppingBrowse,
    find_task,
)

API = "https://api.m.jd.com/"
PAGE_ID = "3iXU1kvcZaGz6Xf9L3cJ9aCS6ShN"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html?babelChannel=ttt204"

APPID = "SecKill2020"
CHANNEL_CODE = "bargain"
H5ST_APP = "39e8e"
PROJECT_ID = "3v5KsTzmzH4KqQCpjR3QQgrviq5k"
AREA = "12_978_4459_36521"
GLOBAL_FORM = {
    "xAPIRegion": "CN",
    "xAPIClientLanguage": "zh_CN",
    "xAPIClientMode": "0",
    "xAPITz": "Asia/Shanghai",
    "xAPICurrency": "CNY",
}

OUTER_CONFERENCE = 9
SIGNED_TODAY = 2
RED_PACKET_KINDS = ("4", "6")


def as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0

def reward_rows(result: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    rewards = (result.get("rewardsInfo") or {}).get("successRewards") or {}
    rows: List[Tuple[str, Dict[str, Any]]] = []
    if not isinstance(rewards, dict):
        return rows
    for kind, value in rewards.items():
        for row in value if isinstance(value, list) else [value]:
            if isinstance(row, dict):
                rows.append((str(kind), row))
    return rows

def red_amount(row: Dict[str, Any]) -> float:
    amount = as_float(row.get("discount"))
    if amount > 0:
        return amount
    text = str(row.get("rewardName") or "") + str(row.get("rewardDesc") or "")
    matched = re.search(r"(\d+(?:\.\d+)?)\s*元", text)
    return float(matched.group(1)) if matched else 0.0

def reward_gain(result: Dict[str, Any]) -> Tuple[int, float]:
    beans = 0
    cash = 0.0
    for kind, row in reward_rows(result):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if name == BEAN:
            beans += as_int(row.get("quantity"))
        elif kind in RED_PACKET_KINDS or "红包" in name:
            cash += red_amount(row)
    return beans, cash

def pays_beans(task: Dict[str, Any]) -> bool:
    """任务卡片上的奖励名称或说明里带京豆。抽奖次数和其他奖品不算。"""
    rewards = task.get("rewards") or []
    if not isinstance(rewards, list):
        return False
    for row in rewards:
        if not isinstance(row, dict):
            continue
        text = "".join(str(row.get(key) or "") for key in ("rewardName", "prizeName", "rewardDesc"))
        if BEAN in text:
            return True
    return False

def reward_exhausted(task: Dict[str, Any]) -> bool:
    rewards = task.get("rewards") or []
    first = rewards[0] if isinstance(rewards, list) and rewards else {}
    return isinstance(first, dict) and as_int(first.get("reachUpperLimit")) == 1

class EggClient(InteractClient, ShoppingBrowse):
    page = PAGE
    headless = "接口会被判定为 403"
    refetch_flag_only = True
    short_needs_countdown = False

    def call(self, function_id: str, body: Dict[str, Any], query: Dict[str, str], client: str) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version

        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            params = {
                "appid": APPID,
                "client": client,
                "clientVersion": client_version,
                "area": AREA,
                "uemps": "0-2-0",
                "t": stamp,
                "ext": compact({"prstate": "0"}),
                "loginType": "2",
                "functionId": function_id,
            }
            params.update(query)
            url = API + "?" + urlencode(params)
            form = {"body": body_text}
            form.update(GLOBAL_FORM)
            form["h5st"] = bridge.sign(function_id, body_text, H5ST_APP, APPID, client, client_version, stamp)
            form["x-api-eid-token"] = self.eid_token
            return page_send(bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries)

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "interact_pre_executor",
            {"encryptProjectId": PROJECT_ID, "ext": {"queryReceiveTimes": 1}},
            {"channelCode": CHANNEL_CODE, "sceneCode": "task_list"},
            self.client,
        )
        ensure_ok(data, "查询任务")
        result = ((data.get("data") or {}).get("result") or {})
        rows = ((result.get("taskInfo") or {}).get("taskList")) or []
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def do_task(
        self,
        assignment_id: str,
        item_id: Optional[str],
        action: int,
        ext: Dict[str, Any],
        jump_url: str = "",
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"encryptAssignmentId": assignment_id}
        if item_id is not None:
            body["itemId"] = item_id
        body["actionType"] = action
        body["ext"] = ext
        if jump_url:
            body["jumpUrl"] = jump_url
        data = self.call(
            "interact_executor",
            body,
            {"alias": "doInteractTask", "channelCode": CHANNEL_CODE, "sceneCode": "do_task"},
            self.client,
        )
        ensure_ok(data, "做任务")
        return data

    def report(self, title: str, result: Dict[str, Any]) -> None:
        beans, cash = reward_gain(result)
        self.gain(title, beans, cash)

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "")
        jump_url = str(item.get("url") or "")
        if action == ACTION_RECEIVE:
            target = jump_url if outer == OUTER_CONFERENCE else item_id
            return self.do_task(assignment_id, item_id, action, {"jumpUrl": target})
        return self.do_task(assignment_id, item_id, action, {"jumpUrl": jump_url}, jump_url)

    def browse_blocked(self, task: Dict[str, Any]) -> str:
        reason = super().browse_blocked(task)
        if not reason and reward_exhausted(task):
            return "奖励已发完"
        return reason

    def browse_short(self, code: int, result: Dict[str, Any]) -> bool:
        return code == BIZ_SHORT

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        return find_task(self.task_list(), assignment_id)

    def enter(self, tasks: List[Dict[str, Any]]) -> None:
        for task in tasks:
            if as_int(task.get("assignmentType")) != TYPE_ENTRY:
                continue
            name = str(task.get("assignmentName") or "首页进入").strip()
            if not pays_beans(task):
                continue
            if task.get("completionFlag"):
                print(f"{name}：已完成")
                continue
            material = str((task.get("ext") or {}).get("materialId") or "")
            if not material:
                print(f"{name}：缺少 materialId，跳过")
                continue
            assignment_id = str(task.get("encryptAssignmentId") or "")
            started = self.do_task(assignment_id, material, ACTION_RECEIVE, {})
            code, message = biz_of(started)
            sub = str(assignment_of(started).get("subCode") or "")
            if code != 0 or sub not in SUB_RECEIVED + (SUB_DONE,):
                print(f"{name}：{assignment_of(started).get('msg') or message or code}")
                continue
            self.finish(name, self.do_task(assignment_id, material, ACTION_DO, {}))

    def sign(self, tasks: List[Dict[str, Any]]) -> None:
        for task in tasks:
            if as_int(task.get("assignmentType")) != TYPE_SIGN:
                continue
            title = titled("签到", str(task.get("assignmentName") or ""))
            if not pays_beans(task):
                continue
            ext = task.get("ext") or {}
            info = ext.get("sign1") or ext.get("sign") or {}
            if task.get("completionFlag") or as_int(info.get("status")) == SIGNED_TODAY:
                print(f"{title}：已完成")
                continue
            item_id = str(info.get("itemId") or "1")
            self.finish(title, self.do_task(str(task.get("encryptAssignmentId") or ""), item_id, ACTION_DO, {}))

    def run(self) -> None:
        try:
            tasks = self.task_list()
            if tasks:
                self.enter(tasks)
                self.sign(tasks)
                for task in tasks:
                    if as_int(task.get("assignmentType")) == TYPE_BROWSE and pays_beans(task):
                        self.browse(task)
            else:
                print("砸金蛋：任务列表是空的")
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red_packets:
                print(f"账号收益：红包🧧 x{money_text(self.red_packets)}")
        finally:
            save_script_earnings(self.cookie, self.beans, self.red_packets)
            self.close()

def main() -> None:
    run_main(
        lambda cookie: EggClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
