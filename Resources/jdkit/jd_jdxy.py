# -*- coding: utf-8 -*-
'''
new Env('京东校园');
25 7 * * * jd_jdxy.py
版本：20261117
'''
"""
京东校园签到和浏览领豆。

数据来自 Fiddler 抓包 京东校园.har（2026-11-15）。
页面 https://pro.m.jd.com/mall/active/3B6CgwugAyBR67P3MSNhykj5Eqyr/index.html
babelChannel=ttt11。接口 appid=schoolChannelHome，发到 api.m.jd.com/client.action，不签 h5st。

1. 签到和任务列表  campusTask_interact_load    requestType 0 是签到，1 是任务
2. 做任务          campusTask_interact_invoke

这次抓包今天已经签过，没有签到提交。签到模块 taskType=5，未签时按浏览完成的 optType=0 交一次。
浏览 taskType=1：状态 0 先 optType=1 领取，等倒计时，再 optType=0 完成。
返回「快去领奖」再 optType=2 领取。状态 1 是已经领过、可以直接完成。状态 2 是待领取，3 是已完成。
倒计时从任务名和副标题里的秒数取，没有就按 5 秒，再多等 2 秒。
完成请求返回成功不等于次数加上。再查一次列表，times 没增加、状态也没变成待领奖或已完成，就停下这一条。
从首页点击京东校园是 taskType=10234。抓包里这条已经做完，没有提交。
未完成时用 visitTaskInfo.showChannelIds 里的首页渠道提交，表示从首页点进来。
奖励名称不是京豆的任务不做。
21016 是单条任务的业务码，正文里会带「火爆」。这不是网关火爆，跳过这一条，继续后面的任务。

请求从校园页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

import re
from typing import Any, Dict, List, Optional

from account_common import apply_device, carried_earnings, pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send, request_json
from proxy_pool import pool
from task_common import BEAN, as_int, compact, open_venue, print_gain

API = "https://api.m.jd.com/client.action"
PAGE_ID = "3B6CgwugAyBR67P3MSNhykj5Eqyr"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId="
    + PAGE_ID
    + "&babelChannel=ttt11&embedMTab=1"
)
APPID = "schoolChannelHome"
ACT_ID = "93"
BABEL_CHANNEL = "ttt11"

LOAD = "campusTask_interact_load"
INVOKE = "campusTask_interact_invoke"
# 0 签到模块，1 任务列表。
REQUEST_SIGN = 0
REQUEST_TASK = 1
# 0 完成浏览，1 领取任务，2 领奖。
OPT_DONE = 0
OPT_TAKE = 1
OPT_REWARD = 2

TYPE_BROWSE = 1
TYPE_SIGN = 5
TYPE_HOME = 10234
# 0 未领取，1 已领取可完成，2 待领奖，3 已完成。
STATUS_TAKE = 0
STATUS_DOING = 1
STATUS_CLAIM = 2
STATUS_DONE = 3
# 今天已签。
SIGN_DONE = 2
BROWSE_EXTRA = 2
DEFAULT_WAIT = 5


def browse_wait(task: Dict[str, Any]) -> int:
    text = f"{task.get('taskName') or ''}{task.get('subTitleName') or ''}"
    found = [int(item) for item in re.findall(r"(\d+)\s*[sS秒]", text)]
    return (max(found) if found else DEFAULT_WAIT) + BROWSE_EXTRA


def bean_reward(task: Dict[str, Any]) -> bool:
    reward = task.get("reward") or {}
    if not isinstance(reward, dict):
        return False
    return str(reward.get("rewardName") or "") == BEAN


def reward_beans(data: Dict[str, Any]) -> int:
    reward = ((data.get("data") or {}).get("rewardInfo") or {})
    if not isinstance(reward, dict) or str(reward.get("rewardName") or "") != BEAN:
        return 0
    return as_int(reward.get("rewardNum"))


def result_text(data: Dict[str, Any]) -> str:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    return str(inner.get("businessContext") or data.get("message") or data.get("code") or "")


class CampusActivity:
    def __init__(self, cookie: str, user_agent: str = "", timeout: float = 15, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._claimed = set()
        self._bridge = EdgeBridge(self.user_agent, PAGE)

    def close(self) -> None:
        self._bridge.close()

    def call(self, function_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            form = {
                "appid": APPID,
                "functionId": function_id,
                "loginType": "2",
                "loginWQBiz": function_id,
                "body": compact(fields),
            }
            # 校园业务码 21016 的文案里有「火爆」。交给代理池会把这一条领取连试 3 次，然后跳过整个账号。
            return page_send(
                self._bridge, f"{API}?functionId={function_id}", form, self.cookie, watch_hot=False
            )

        def check(data: Dict[str, Any], _attempt: int) -> Optional[str]:
            text = result_text(data)
            if str(data.get("code")) == "13" or "未登录" in text:
                raise ApiError("未登录", 13, data)
            code = str(data.get("code") or "")
            raw = compact(data)
            if "火爆" in raw and not code.startswith(("11", "21")):
                if pool.watch(raw):
                    return text or "活动火爆"
            return None

        return request_json(function_id, send, self.retries, network_retry=False, check=check)

    def run(self) -> None:
        try:
            self.do_sign()
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def load(self, request_type: int) -> Dict[str, Any]:
        data = self.call(
            LOAD,
            {
                "interactActId": ACT_ID,
                "clientChannel": 0,
                "requestType": request_type,
                "babelChannel": BABEL_CHANNEL,
            },
        )
        if data.get("success") is not True:
            print(f"{'签到查询' if request_type == REQUEST_SIGN else '任务列表'}：{result_text(data)}")
            return {}
        inner = data.get("data") or {}
        return inner if isinstance(inner, dict) else {}

    def invoke(
        self,
        task_id: str,
        item_id: str,
        opt_type: int,
        task_type: int,
        request_type: int,
        babel: str = "",
    ) -> Dict[str, Any]:
        return self.call(
            INVOKE,
            {
                "interactActId": ACT_ID,
                "taskId": task_id,
                "itemId": item_id,
                "optType": opt_type,
                "taskType": task_type,
                "clientChannel": 0,
                "requestType": request_type,
                "babelChannel": babel or BABEL_CHANNEL,
            },
        )

    def do_sign(self) -> None:
        info = (self.load(REQUEST_SIGN).get("signBeanModule") or {})
        if not isinstance(info, dict) or not info:
            return
        days = as_int(info.get("continuousDays"))
        if as_int(info.get("todaySignStatus")) == SIGN_DONE:
            print(f"签到：今天已签到，连续 {days} 天")
            return
        task_id = str(info.get("taskId") or "")
        item_id = str(info.get("itemId") or "1")
        if not task_id:
            print("签到：缺少任务参数")
            return
        signed = self.invoke(task_id, item_id, OPT_DONE, TYPE_SIGN, REQUEST_SIGN)
        if signed.get("success") is not True:
            print(f"签到：{result_text(signed)}")
            return
        beans = reward_beans(signed)
        self.beans += beans
        print_gain("签到", beans)

    def do_tasks(self) -> None:
        announced = set()
        failed = set()
        for _round in range(80):
            rows = self.load(REQUEST_TASK).get("interactTasks") or []
            if not isinstance(rows, list):
                print("任务列表：格式异常")
                return
            chosen = self._next_browse(rows, announced, failed)
            if chosen is None:
                return
            done = self.do_one(chosen)
            if not done or as_int(chosen.get("taskType")) == TYPE_HOME:
                failed.add(str(chosen.get("taskId") or ""))

    def _next_browse(self, rows: List[Any], announced: set, failed: set) -> Optional[Dict[str, Any]]:
        for task in rows:
            if not isinstance(task, dict):
                continue
            name = str(task.get("taskName") or "任务")
            task_id = str(task.get("taskId") or name)
            if task_id in failed:
                continue
            task_type = as_int(task.get("taskType"))
            status = as_int(task.get("status"))
            item_id = str(task.get("itemId") or "")
            if status == STATUS_CLAIM and f"{task_id}:{item_id}" in self._claimed:
                self._once(announced, task_id, f"浏览 {name}：已完成")
                continue
            if not bean_reward(task):
                self._once(announced, task_id, f"{name}：奖励不是京豆，跳过")
                continue
            if task_type == TYPE_HOME:
                if status == STATUS_DONE:
                    self._once(announced, task_id, f"{name}：已完成")
                    continue
                return task
            if task_type != TYPE_BROWSE:
                self._once(announced, task_id, f"{name}：类型 {task_type} 没有完成请求，跳过")
                continue
            times = as_int(task.get("times"))
            limit = max(1, as_int(task.get("maxTimes"), 1))
            if status == STATUS_DONE or (times >= limit and status != STATUS_CLAIM):
                self._once(announced, task_id, f"浏览 {name}：已完成")
                continue
            return task
        return None

    def do_one(self, task: Dict[str, Any]) -> bool:
        if as_int(task.get("taskType")) == TYPE_HOME:
            return self.do_home(task)
        name = str(task.get("taskName") or "任务")
        task_id = str(task.get("taskId") or "")
        item_id = str(task.get("itemId") or "")
        status = as_int(task.get("status"))
        times = as_int(task.get("times"))
        limit = max(1, as_int(task.get("maxTimes"), 1))
        if not task_id or not item_id:
            print(f"浏览 {name}：缺少任务参数")
            return False
        if status == STATUS_CLAIM:
            return self._claim(task_id, item_id, name, max(times, 1), limit)
        if status == STATUS_TAKE:
            taken = self.invoke(task_id, item_id, OPT_TAKE, TYPE_BROWSE, REQUEST_TASK)
            if taken.get("success") is not True:
                print(f"浏览 {name}：{result_text(taken)}")
                return False
        sub = task.get("subTaskInfo") if isinstance(task.get("subTaskInfo"), dict) else {}
        url = str((sub or {}).get("url") or "")
        wait = browse_wait(task)
        if url:
            open_venue(url, self.user_agent, self.cookie, PAGE, self.timeout)
        print(f"浏览 {name}：等待 {wait} 秒")
        pause(wait)
        finished = self.invoke(task_id, item_id, OPT_DONE, TYPE_BROWSE, REQUEST_TASK)
        if finished.get("success") is not True:
            print(f"浏览 {name}：{result_text(finished)}")
            return False
        message = result_text(finished)
        if "领奖" in message and "继续" not in message:
            return self._claim(task_id, item_id, name, min(limit, times + 1), limit)
        fresh = self._task_by_id(task_id)
        if fresh is None:
            print(f"浏览 {name}：完成后列表里没有这条任务")
            return False
        fresh_times = as_int(fresh.get("times"))
        fresh_status = as_int(fresh.get("status"), -1)
        if fresh_times > times or fresh_status in (STATUS_CLAIM, STATUS_DONE):
            current = min(limit, max(fresh_times, times + 1))
            beans = reward_beans(finished)
            self.beans += beans
            print_gain(f"浏览 {name}({current}/{limit})", beans)
            return True
        print(f"浏览 {name}({times}/{limit})：{message or '进度没有增加'}")
        return False

    def _task_by_id(self, task_id: str) -> Optional[Dict[str, Any]]:
        rows = self.load(REQUEST_TASK).get("interactTasks") or []
        if not isinstance(rows, list):
            return None
        for task in rows:
            if isinstance(task, dict) and str(task.get("taskId") or "") == task_id:
                return task
        return None

    def do_home(self, task: Dict[str, Any]) -> bool:
        """用首页渠道提交。抓包里这条已完成，渠道在 visitTaskInfo.showChannelIds。"""
        name = str(task.get("taskName") or "从首页点击京东校园")
        task_id = str(task.get("taskId") or "")
        item_id = str(task.get("itemId") or "")
        status = as_int(task.get("status"))
        visit = task.get("visitTaskInfo") if isinstance(task.get("visitTaskInfo"), dict) else {}
        channel = ""
        for part in str((visit or {}).get("showChannelIds") or "").split(","):
            if part.strip():
                channel = part.strip()
                break
        if not task_id or not item_id or not channel:
            print(f"{name}：缺少首页渠道")
            return False
        if status == STATUS_CLAIM:
            return self._claim_home(task_id, item_id, name, channel)
        if status == STATUS_TAKE:
            taken = self.invoke(task_id, item_id, OPT_TAKE, TYPE_HOME, REQUEST_TASK, channel)
            if taken.get("success") is not True:
                print(f"{name}：{result_text(taken)}")
                return False
        finished = self.invoke(task_id, item_id, OPT_DONE, TYPE_HOME, REQUEST_TASK, channel)
        if finished.get("success") is not True:
            print(f"{name}：{result_text(finished)}")
            return False
        beans = reward_beans(finished)
        message = result_text(finished)
        if "领奖" in message and "继续" not in message and not beans:
            return self._claim_home(task_id, item_id, name, channel)
        self.beans += beans
        print_gain(name, beans)
        return True

    def _claim_home(self, task_id: str, item_id: str, name: str, channel: str) -> bool:
        claimed = self.invoke(task_id, item_id, OPT_REWARD, TYPE_HOME, REQUEST_TASK, channel)
        if claimed.get("success") is not True:
            print(f"{name}：{result_text(claimed)}")
            return False
        beans = reward_beans(claimed)
        self.beans += beans
        print_gain(name, beans)
        return True

    def _claim(self, task_id: str, item_id: str, name: str, current: int, limit: int) -> bool:
        claimed = self.invoke(task_id, item_id, OPT_REWARD, TYPE_BROWSE, REQUEST_TASK)
        title = f"浏览 {name}({current}/{limit})"
        if claimed.get("success") is not True:
            print(f"{title}：{result_text(claimed)}")
            return False
        self._claimed.add(f"{task_id}:{item_id}")
        beans = reward_beans(claimed)
        self.beans += beans
        print_gain(title, beans)
        return True

    @staticmethod
    def _once(announced: set, key: str, text: str) -> None:
        if key in announced:
            return
        announced.add(key)
        print(text)


def main() -> None:
    run_main(
        lambda cookie: CampusActivity(cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
