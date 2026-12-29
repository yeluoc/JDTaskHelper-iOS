# -*- coding: utf-8 -*-
'''
new Env('领券中心');
21 12 * * * jd_lqzx.py
版本：20261203
'''
"""
领券中心只做京豆任务：小组件访问，以及奖励是京豆的浏览。

数据来自 领券中心.har（2026-11-09）。
页面 https://pro.m.jd.com/mall/active/VAjs3vpayA513UwxL5XC4eGBXqY/index.html
babelChannel=ttt21。接口发到 api.m.jd.com/，appid=coupon-activity，h5st appId=8ba11，
签名字段是 functionId、appid、client、clientVersion、body、t。

1. 任务列表  interact_pre_executor  channelCode=couponcenter sceneCode=merge_task_list
2. 做任务    interact_executor      channelCode=couponcenter sceneCode=merge_do_task

- 小组件任务号在列表 extMap 的 widgetsTaskId。
  请求体 itemId 固定是 1、actionType=0。做完没有奖时再带 doReceiveRewards=1 领一次。
- 浏览 assignmentType=1：每次只做一条，做完换下一个京豆任务，不把同一个任务连续做到上限。
  这次列表没给会场，或返回参与人数较多，先做别的任务，回头再试。
  领到任务后打开会场页面，等够秒数，回到领券中心再交。进度没增加不算完成。
  点商品（subTaskType=112）每次列表只给一个商品。
- 只做奖励类型是京豆的任务。领券频道任务奖励、京豆频道任务奖励、优惠券和其他奖品的任务不做。

京豆累计 rewardName 正好是京豆、或 rewardType=3 的数量。这个频道发的京豆名字是
「领券小组件访问奖励」「任务完成奖励」，不叫京豆。优惠券、领券频道任务奖励和其他奖品不计入。

签名和请求都从频道页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import (
    BEAN,
    TYPE_BROWSE,
    as_int,
    assignment_of,
    biz_of,
    compact,
    ensure_ok,
    success_rewards,
    shopping_items,
    task_done,
    titled,
)
from task_interact import (
    ACTION_DO,
    ACTION_RECEIVE,
    BROWSE_EXTRA_SECONDS,
    COUNTDOWN_OUTER,
    SUB_COMPLETED,
    SUB_DONE,
    SUB_RECEIVED,
    InteractClient,
    ShoppingBrowse,
    find_task,
)

API = "https://api.m.jd.com/"
PAGE_ID = "VAjs3vpayA513UwxL5XC4eGBXqY"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html?babelChannel=ttt21"

APPID = "coupon-activity"
CHANNEL_CODE = "couponcenter"
H5ST_APP = "8ba11"
BABEL_CHANNEL = "ttt21"
AREA = "12_978_4459_36521"

REWARD_BEAN = 3
CHANNEL_BEAN = ("领券频道任务奖励", "京豆频道任务奖励")
BIZ_BUSY = (-106, -205)
VENUE_PAGES = (
    "https://pro.m.jd.com/",
    "https://lps.jd.com/",
    "http://lps.jd.com/",
    "https://item.jd.com/",
    "http://item.jd.com/",
    "https://item.m.jd.com/",
    "http://item.m.jd.com/",
)


def bean_task(task: Dict[str, Any]) -> bool:
    """奖励类型是京豆才做。领券频道附带的那次奖励不算。"""
    rows = task.get("rewards") or []
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("rewardName") or "")
        if name in CHANNEL_BEAN:
            continue
        if name == BEAN or as_int(row.get("rewardType")) == REWARD_BEAN:
            return True
    return False


def bean_gain(rows: List[Dict[str, Any]]) -> int:
    """领券中心发的京豆 rewardName 是「领券小组件访问奖励」「任务完成奖励」，要靠 rewardType=3 认。"""
    total = 0
    for row in rows:
        name = str(row.get("rewardName") or "")
        if name in CHANNEL_BEAN:
            continue
        if name == BEAN or as_int(row.get("rewardType")) == REWARD_BEAN:
            total += as_int(row.get("quantity"))
    return total


def venue_marker(url: str) -> str:
    """会场跳转后地址里还能对上的那段：广告 sku，或商品编号。"""
    if "sku_id=" in url:
        return url.split("sku_id=", 1)[1].split("&", 1)[0]
    tail = url.split("?", 1)[0].rstrip("/").split("/")[-1]
    number = ""
    for ch in tail:
        if ch.isdigit():
            number += ch
        elif number:
            break
    return number


class CouponClient(InteractClient, ShoppingBrowse):
    page = PAGE
    refetch_product_only = True

    def call(self, function_id: str, body: Dict[str, Any], scene: str) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version

        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            params = {
                "area": AREA,
                "clientVersion": client_version,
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
                "channelCode": CHANNEL_CODE,
                "sceneCode": scene,
            }
            url = API + "?" + urlencode(params)
            form = {
                "body": body_text,
                "x-api-eid-token": self.eid_token,
            }
            form["h5st"] = bridge.sign(function_id, body_text, H5ST_APP, APPID, self.client, client_version, stamp)
            return page_send(bridge, url, form, self.cookie)

        def check(data: Dict[str, Any], attempt: int) -> Optional[str]:
            code, message = biz_of(data)
            text = str(assignment_of(data).get("msg") or message or "")
            if "参与人数较多" in text:
                return None
            if code in BIZ_BUSY and attempt < self.retries:
                return str(message or code)
            return None

        return request_json(function_id, send, self.retries, check=check)

    def task_list(self) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        data = self.call(
            "interact_pre_executor",
            {
                "babelChannel": BABEL_CHANNEL,
                "queryReceiveTimes": 1,
                "extMap": {"sceneType": 2},
            },
            "merge_task_list",
        )
        ensure_ok(data, "查询任务")
        code, message = biz_of(data)
        if code != 0:
            raise ApiError(f"查询任务失败: {message or code}", code, data)
        result = ((data.get("data") or {}).get("result") or {})
        if not isinstance(result, dict):
            return [], {}
        rows = ((result.get("taskInfo") or {}).get("taskList")) or []
        tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        ext = result.get("extMap") if isinstance(result.get("extMap"), dict) else {}
        return tasks, ext

    def do_task(
        self,
        assignment_id: str,
        item_id: str,
        action: int,
        jump_url: str = "",
        claim: bool = False,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"itemId": item_id, "assignmentId": assignment_id}
        if jump_url:
            body["jumpUrl"] = jump_url
        body["actionType"] = action
        if claim:
            body["doReceiveRewards"] = 1
        data = self.call("interact_executor", body, "merge_do_task")
        ensure_ok(data, "做任务")
        return data

    def report(self, title: str, result: Dict[str, Any]) -> None:
        self.gain(title, bean_gain(success_rewards(result)))

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "")
        if action == ACTION_RECEIVE:
            return self.do_task(assignment_id, item_id, action, str(item.get("url") or ""))
        return self.do_task(assignment_id, item_id, action)

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        tasks, _ext = self.task_list()
        return find_task(tasks, assignment_id)

    def direct(self, task: Dict[str, Any], action: str, claim: bool) -> None:
        title = titled(action, str(task.get("assignmentName") or ""))
        if task_done(task):
            print(f"{title}：已完成")
            return
        if task.get("canParticipation") is False or as_int(task.get("timeStatus"), 1) != 1:
            print(f"{title}：现在不能做")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        finished = self.do_task(assignment_id, "1", ACTION_DO)
        if claim and biz_of(finished)[0] == 0 and str(assignment_of(finished).get("subCode") or "") == SUB_DONE:
            if not success_rewards(assignment_of(finished)):
                claimed = self.do_task(assignment_id, "1", ACTION_DO, claim=True)
                if biz_of(claimed)[0] == 0:
                    finished = claimed
        self.finish(title, finished)

    def crowd(self, data: Dict[str, Any]) -> str:
        code, message, result = self.browse_view(data)
        text = str(result.get("msg") or message or "")
        if code in BIZ_BUSY or "参与人数较多" in text:
            return text or "当前参与人数较多，请稍后再试"
        return ""

    def open_venue(self, url: str) -> bool:
        """打开这次要浏览的会场。广告页和商品页才打开，打不开就继续靠接口交。"""
        if not url.startswith(VENUE_PAGES):
            return False
        self.bridge().goto(url, venue_marker(url))
        return True

    def back_home(self) -> None:
        self.bridge().goto(PAGE, PAGE_ID)

    def claim(self, task: Dict[str, Any], label: str) -> None:
        """次数做满但这次返回里没有京豆时，再领一次。"""
        if as_int(task.get("canReceiveTimes")) <= 0 and not task.get("completionFlag"):
            return
        rows = (task.get("ext") or {}).get("shoppingActivity") or []
        item_id = "1"
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("itemId"):
                    item_id = str(row.get("itemId"))
                    break
        self.finish(label, self.do_task(str(task.get("encryptAssignmentId") or ""), item_id, ACTION_DO, claim=True))

    def one_browse(self, task: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        """做这个任务的一次浏览。返回 more、done、busy、later、stuck、stop，以及最新的任务。"""
        assignment_id = str(task.get("encryptAssignmentId") or "")
        current = task
        if not shopping_items(current):
            current = self.refetch(assignment_id) or current
        title = titled("浏览", str(current.get("assignmentName") or ""))
        limit = max(as_int(current.get("assignmentTimesLimit"), 1), 1)
        if task_done(current):
            print(f"{title}：已完成")
            return "done", current
        reason = self.browse_blocked(current)
        if reason:
            print(f"{title}：{reason}")
            return "stop", current
        items = shopping_items(current)
        if not items:
            return "later", current
        item = items[0]
        done = as_int(current.get("completionCnt"))
        label = f"{title}({done + 1}/{limit})" if limit > 1 else title
        ext = current.get("ext") or {}
        wait = max(as_int(ext.get("waitDuration")), 0)
        outer = as_int(ext.get("outerTaskType"))
        countdown = wait > 0 or outer in COUNTDOWN_OUTER
        for attempt in range(2):
            if countdown:
                started = self.browse_do(assignment_id, item, ACTION_RECEIVE, outer)
                crowd = self.crowd(started)
                if crowd:
                    print(f"{label}：{crowd}")
                    return "busy", current
                code, text, result = self.browse_view(started)
                sub = str(result.get("subCode") or "")
                if code == 0 and sub == SUB_DONE:
                    self.report(label, result)
                    fresh = self.refetch(assignment_id) or current
                    return ("done" if task_done(fresh) else "more"), fresh
                if code != 0 or sub not in SUB_RECEIVED:
                    print(f"{label}：{result.get('msg') or text}")
                    return "stop", current
                seconds = max(wait, self.min_wait) + BROWSE_EXTRA_SECONDS
                print(f"{label}：等待 {seconds} 秒")
                opened = False
                try:
                    opened = self.open_venue(str(item.get("url") or ""))
                except H5stError as exc:
                    print(f"{label}：会场页面没打开：{exc}")
                pause(seconds)
                if opened:
                    try:
                        self.back_home()
                    except H5stError as exc:
                        print(f"{label}：返回领券中心失败：{exc}")
            finished = self.browse_do(assignment_id, item, ACTION_DO, outer)
            crowd = self.crowd(finished)
            if crowd:
                print(f"{label}：{crowd}")
                return "busy", current
            code, text, result = self.browse_view(finished)
            if self.browse_short(code, result) and (countdown or not self.short_needs_countdown) and attempt == 0:
                print(f"{label}：浏览时间不足，重新领取")
                continue
            sub = str(result.get("subCode") or "")
            paid = False
            if code == 0 and sub == SUB_DONE and bean_gain(success_rewards(result)):
                self.report(label, result)
                paid = True
            elif (code == 0 and sub == SUB_DONE) or sub == SUB_COMPLETED:
                pass
            else:
                print(f"{label}：{result.get('msg') or text}")
                return "stop", current
            fresh = self.refetch(assignment_id) or current
            if task_done(fresh):
                if not paid and as_int(fresh.get("canReceiveTimes")) > 0:
                    self.claim(fresh, label)
                elif not paid:
                    print(f"{label}：已完成")
                return "done", fresh
            if as_int(fresh.get("completionCnt")) > done:
                if not paid:
                    print(f"{label}：已完成")
                return "more", fresh
            print(f"{label}：进度没变")
            return "stuck", fresh
        return "stuck", current

    def specials(self, tasks: List[Dict[str, Any]], ext: Dict[str, Any]) -> None:
        widget = find_task(tasks, str(ext.get("widgetsTaskId") or ""))
        if widget is not None:
            self.direct(widget, "添加", True)

    def run(self) -> None:
        try:
            tasks, ext = self.task_list()
            chosen = [task for task in tasks if bean_task(task)]
            if not tasks:
                print("领券中心：任务列表是空的")
            elif not chosen:
                print("领券中心：没有京豆任务")
            else:
                self.specials(chosen, ext)
                queue = [
                    task
                    for task in chosen
                    if as_int(task.get("assignmentType")) == TYPE_BROWSE and not task_done(task)
                ]
                quiet = 0
                while queue and quiet < 2:
                    pending: List[Dict[str, Any]] = []
                    moved = False
                    for task in queue:
                        state, fresh = self.one_browse(task)
                        if state == "done":
                            moved = True
                            continue
                        if state == "stop":
                            continue
                        if state == "more":
                            moved = True
                        if not task_done(fresh):
                            pending.append(fresh)
                    queue = pending
                    if moved:
                        quiet = 0
                    else:
                        quiet += 1
                        if queue and quiet < 2:
                            pause(8)
                for task in queue:
                    done = as_int(task.get("completionCnt"))
                    limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
                    title = titled("浏览", str(task.get("assignmentName") or ""))
                    print(f"{title}({done}/{limit})：剩下的这次没做成")
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

def main() -> None:
    run_main(
        lambda cookie: CouponClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="只做京豆任务。优惠券、领券频道任务和其他奖品不做。",
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
