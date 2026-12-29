# -*- coding: utf-8 -*-
'''
new Env('京东特价');
42 6 * * * jd_jdtj.py
版本：20261203
'''
"""
京东特价脚本。

数据来自 Fiddler 抓包 京东特价.har（2026-10-30）。
页面 https://pro.m.jd.com/mall/active/4WMAPf9VCBdEE8Rva1AVEPH7CBbj/index.html
业务接口都是 appid=newtry，h5st appId=35fa0：

1. 任务列表  common_task_list
2. 做任务    common_do_task

按页面逻辑自动做这几类：

- 签到（assignmentType=5）：actionType=0，itemId 取签到项，奖励随完成返回
- 首页访问（extMap.guideVisitTaskIdS）：itemId=1，先完成，canReceiveTimes>0 再领奖
- 小组件（extMap.desktopTaskIdS）：同上。抓包里是从小组件进页面后提交
- 浏览（assignmentType=1 且 outerTaskType=9）：actionType=1 领取，等待后 actionType=0 完成，再领奖

关注、下载特价版没有可直接完成的请求，跳过。
单个任务失败继续下一个。

特价领豆来自抓包/国家补贴.har 里的特价页。
先打开 activeVisit=0 看今天领过没有。没领就打开特价频道，再打开 activeVisit=1。
页面里 todayTaskStatus 从 0 变成 1 时，按 simpleBeanInfo.beanNum 计入京豆。这次是 7 个。

环境变量：JD_COOKIE、JD_UA。设备令牌跟这次打开的浏览器走，不再使用抓包里的 x-api-eid-token。
Node 里换的 tk03 会被网关打成 code=405「活动火爆」，所以签名和请求都从本机浏览器发出。
青龙需要 node、chromium、xvfb，和东东农场相同。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, compact, money_text, red_amount
from task_interact import InteractClient, venue_item, venue_wait

API_HOST = "https://api.m.jd.com/"
PAGE = "https://pro.m.jd.com/mall/active/4WMAPf9VCBdEE8Rva1AVEPH7CBbj/index.html"
BEAN_PAGE = "https://pro.m.jd.com/mall/active/42N9GjKSzz9JqZTcCzPmiX1cZaYN/index.html"
VISIT_PAGE = (
    "https://pro.m.jd.com/mall/active/2LcucMHYX7aXz92Qh7JBHBo6DACH/index.html"
    "?mTabId=2LcucMHYX7aXz92Qh7JBHBo6DACH&has_native=1&babelChannel=ttt203&visitScene=feizhuanzhu"
)
BEAN_READ = r'''(() => {
  const html = document.documentElement ? document.documentElement.innerHTML : "";
  const plain = html.replace(/\\"/g, '"');
  const matched = plain.match(/"visitRightInfo":\{"status":(\d+)[\s\S]{0,300}?"beanNum":(\d+)[\s\S]{0,240}?"todayTaskStatus":(\d+)/);
  if (!matched) return "";
  return matched[1] + "," + matched[2] + "," + matched[3];
})()'''

CHANNEL_ID = "16"
DESKTOP_APP_ID = "1759058595200001"
FORM_APPID = "newtry"
H5ST_APPID = "35fa0"

# 浏览倒计时。页面里 outerTaskType=9 是会场倒计时，这次抓包的浏览任务都是这个值。
BROWSE_OUTER_TYPE = 9
SIGN_TYPE = 5

MAX_BROWSE_ROUNDS = 8
BROWSE_WAIT_SECONDS = 10
AREA = "12_978_4459_36521"

class SpecialPriceClient(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, eid_token: str = "", user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        if eid_token:
            self.eid_token = eid_token.strip()
        self.bridge()
        self.channel_id = CHANNEL_ID
        self.tasks: List[Dict[str, Any]] = []
        self.ext_map: Dict[str, Any] = {}

    def _query(self, function_id: str, t: str) -> Dict[str, str]:
        return {
            "area": AREA,
            "clientVersion": self.profile.client_version,
            "client": "apple",
            "loginType": "2",
            "t": t,
            "appid": FORM_APPID,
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
            t = str(int(time.time() * 1000))
            body_text = compact(body)
            h5st = bridge.sign(function_id, body_text, H5ST_APPID, FORM_APPID, "apple", self.profile.client_version, t)
            form = {
                "body": body_text,
                "h5st": h5st,
                "x-api-eid-token": self.eid_token,
            }
            url = API_HOST + "?" + urlencode(self._query(function_id, t))
            # 只在浏览器里签名、再用 Python 提交，网关会判成 405「活动火爆」。
            return page_send(bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries, zero_retry=False)

    def refresh(self) -> None:
        body = {
            "ext": {"queryReceiveTimes": 1},
            "extMap": {"sceneType": 2, "desktopTaskAppId": DESKTOP_APP_ID},
            "channelId": self.channel_id,
        }
        data = self.call("common_task_list", body)
        self._raise_if_failed(data, "获取任务列表")
        result = ((data.get("data") or {}).get("result") or {})
        info = result.get("taskInfo") or {}
        tasks = info.get("taskList") or []
        if not isinstance(tasks, list):
            raise ApiError("任务列表格式异常", payload=data)
        ext_map = result.get("extMap") or {}
        if not isinstance(ext_map, dict):
            ext_map = {}
        channel = str(ext_map.get("channelId") or "").strip()
        if channel:
            self.channel_id = channel
        self.tasks = [row for row in tasks if isinstance(row, dict)]
        self.ext_map = ext_map

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if task.get("encryptAssignmentId") == assignment_id:
                return task
        return None

    def do_task(self, body: Dict[str, Any], action: str) -> Dict[str, Any]:
        data = self.call("common_do_task", body)
        self._raise_if_failed(data, action)
        return data

    def note(self, label: str, name: str, data: Dict[str, Any]) -> None:
        beans, cash = reward_gain(data)
        self.gain(f"{label} {name}", beans, cash)

    def run(self) -> None:
        try:
            self.refresh()
            self.do_signs()
            self.do_plain_group("首页访问", self.ext_map.get("guideVisitTaskIdS"))
            self.do_plain_group("小组件", self.ext_map.get("desktopTaskIdS"))
            self.do_browses()
        finally:
            self.claim_visit_beans()
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：红包🧧 x{money_text(self.red_packets)}")
            save_script_earnings(self.cookie, self.beans, self.red_packets)
            self.close()

    def do_signs(self) -> None:
        ids = [
            str(task.get("encryptAssignmentId") or "")
            for task in self.tasks
            if task.get("assignmentType") == SIGN_TYPE
        ]
        for assignment_id in ids:
            task = self.find(assignment_id)
            if not task:
                continue
            name = task.get("assignmentName") or assignment_id
            try:
                if can_receive(task):
                    self._claim_plain(assignment_id, "签到", name)
                    continue
                if task.get("completionFlag"):
                    continue
                item_id = str(((task.get("ext") or {}).get("sign") or {}).get("itemId") or "1")
                data = self.do_task(
                    {
                        "channelId": self.channel_id,
                        "itemId": item_id,
                        "assignmentId": assignment_id,
                        "actionType": 0,
                    },
                    "签到",
                )
                self.refresh()
                fresh = self.find(assignment_id)
                if fresh and can_receive(fresh):
                    self._claim_plain(assignment_id, "签到", name)
                else:
                    self.note("签到", name, data)
            except ApiError as exc:
                print(f"签到 {name} 失败：{exc}")

    def do_plain_group(self, label: str, raw_ids: Any) -> None:
        if not isinstance(raw_ids, list):
            return
        for raw_id in raw_ids:
            assignment_id = str(raw_id or "")
            task = self.find(assignment_id)
            if not task:
                continue
            name = task.get("assignmentName") or assignment_id
            try:
                if can_receive(task):
                    self._claim_plain(assignment_id, label, name)
                    continue
                if task.get("completionFlag"):
                    continue
                data = self.do_task(plain_body(self.channel_id, assignment_id, None), label)
                self.refresh()
                fresh = self.find(assignment_id)
                if fresh and can_receive(fresh):
                    self._claim_plain(assignment_id, label, name)
                else:
                    self.note(label, name, data)
            except ApiError as exc:
                print(f"{label} {name} 失败：{exc}")

    def _claim_plain(self, assignment_id: str, label: str, name: str) -> None:
        data = self.do_task(plain_body(self.channel_id, assignment_id, 1), f"{label}领奖")
        self.refresh()
        self.note(label, name, data)

    def do_browses(self) -> None:
        ids = []
        for task in self.tasks:
            ext = task.get("ext") or {}
            if task.get("assignmentType") != 1:
                continue
            if as_int(ext.get("outerTaskType"), -1) != BROWSE_OUTER_TYPE:
                continue
            if ext.get("extraType") != "shoppingActivity":
                continue
            assignment_id = str(task.get("encryptAssignmentId") or "")
            if assignment_id:
                ids.append(assignment_id)
        for assignment_id in ids:
            self.do_one_browse(assignment_id)

    def do_one_browse(self, assignment_id: str) -> None:
        for _ in range(MAX_BROWSE_ROUNDS):
            task = self.find(assignment_id)
            if not task:
                return
            name = task.get("assignmentName") or assignment_id
            try:
                if can_receive(task):
                    self._claim_browse(task, name)
                    continue
                if task.get("completionFlag") or remain_times(task) <= 0:
                    return
                item = browse_item(task)
                if not item:
                    print(f"浏览 {browse_title(name, task, step=1)}：没有可浏览的入口")
                    return
                self.do_task(browse_start_body(self.channel_id, assignment_id, item), "领取浏览")
                pause(venue_wait(task, BROWSE_WAIT_SECONDS))
                data = self.do_task(
                    browse_finish_body(self.channel_id, assignment_id, str(item.get("itemId") or "")),
                    "完成浏览",
                )
                self.refresh()
                fresh = self.find(assignment_id)
                if fresh and can_receive(fresh):
                    self._claim_browse(fresh, name)
                else:
                    self.note("浏览", browse_title(name, fresh or task, data), data)
            except ApiError as exc:
                print(f"浏览 {browse_title(name, task, step=1)} 失败：{exc}")
                return

    def _claim_browse(self, task: Dict[str, Any], name: str) -> None:
        item = browse_item(task)
        item_id = str((item or {}).get("itemId") or "1")
        assignment_id = str(task.get("encryptAssignmentId") or "")
        data = self.do_task(
            {
                "channelId": self.channel_id,
                "itemId": item_id,
                "assignmentId": assignment_id,
                "actionType": 0,
                "ext": {"doReceiveRewards": 1},
            },
            "浏览领奖",
        )
        self.refresh()
        fresh = self.find(assignment_id)
        self.note("浏览", browse_title(name, fresh or task, data), data)

    def claim_visit_beans(self) -> None:
        """特价频道每天进一次领豆。今天已经领过就不再计。"""
        try:
            bridge = self.bridge()
            bridge.goto(BEAN_PAGE + "?activeVisit=0&has_native=0", "42N9GjKSzz9JqZTcCzPmiX1cZaYN")
            pause(2)
            before = self.read_visit_beans()
            if before and before[0] == 1:
                print("浏览 特价领豆：已完成")
                return
            bridge.goto(VISIT_PAGE, "2LcucMHYX7aXz92Qh7JBHBo6DACH")
            pause(3)
            bridge.goto(
                BEAN_PAGE + "?activeVisit=1&has_native=0&visitType=bubble",
                "42N9GjKSzz9JqZTcCzPmiX1cZaYN",
            )
            pause(2)
            after = self.read_visit_beans()
        except (ApiError, H5stError) as exc:
            print(f"浏览 特价领豆 失败：{exc}")
            return
        if before and before[0] == 0 and after and after[0] == 1 and after[1] > 0:
            self.gain("浏览 特价领豆", after[1])
            return
        if after and after[0] == 1:
            print("浏览 特价领豆：已完成")
            return
        print("浏览 特价领豆：未领到")

    def read_visit_beans(self) -> Optional[Tuple[int, int]]:
        for _ in range(3):
            raw = str(self.bridge().eval_js(BEAN_READ) or "")
            parts = raw.split(",")
            if len(parts) == 3:
                return as_int(parts[2]), as_int(parts[1])
            pause(1)
        return None

    @staticmethod
    def _raise_if_failed(data: Dict[str, Any], action: str) -> None:
        code = data.get("code")
        if str(code) not in ("0", "200"):
            msg = data.get("msg") or data.get("message") or "未知错误"
            raise ApiError(f"{action}失败: code={code} msg={msg}", code, data)
        inner = data.get("data")
        if not isinstance(inner, dict):
            return
        biz = inner.get("bizCode")
        if biz not in (0, "0", None):
            msg = inner.get("bizMsg") or inner.get("message") or "未知错误"
            raise ApiError(f"{action}失败: bizCode={biz} msg={msg}", biz, data)
        result = inner.get("result")
        if not isinstance(result, dict):
            return
        assignment = result.get("assignmentResult")
        if not isinstance(assignment, dict):
            return
        sub = assignment.get("subCode")
        if str(sub) not in ("0", "1"):
            msg = assignment.get("msg") or "未知错误"
            raise ApiError(f"{action}失败: subCode={sub} msg={msg}", sub, data)

def plain_body(channel_id: str, assignment_id: str, receive: Optional[int]) -> Dict[str, Any]:
    """首页访问和小组件。receive 为空表示只完成，1 表示领奖。"""
    return {
        "channelId": channel_id,
        "itemId": "1",
        "assignmentId": assignment_id,
        "actionType": 0,
        "ext": {"doReceiveRewards": receive},
    }

def browse_start_body(channel_id: str, assignment_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "channelId": channel_id,
        "itemId": str(item.get("itemId") or ""),
        "assignmentId": assignment_id,
        "ext": {"jumpUrl": item.get("url") or ""},
        "actionType": 1,
    }

def browse_finish_body(channel_id: str, assignment_id: str, item_id: str) -> Dict[str, Any]:
    return {
        "channelId": channel_id,
        "itemId": item_id,
        "assignmentId": assignment_id,
        "actionType": 0,
        "ext": {"doReceiveRewards": None},
    }

def browse_title(
    name: str,
    task: Optional[Dict[str, Any]],
    data: Optional[Dict[str, Any]] = None,
    step: int = 0,
) -> str:
    """多次任务显示成 浏览页面领1京豆(3/4)。只做一次的不带进度。"""
    limit = as_int((task or {}).get("assignmentTimesLimit"), 1)
    info: Dict[str, Any] = {}
    if isinstance(data, dict):
        result = ((data.get("data") or {}).get("result") or {})
        raw = ((result.get("assignmentResult") or {}).get("assignmentInfo") or {})
        if isinstance(raw, dict):
            info = raw
    if as_int(info.get("maxTimes"), 0) > 1:
        limit = as_int(info.get("maxTimes"), limit)
    if limit <= 1:
        return name
    if info.get("completionCnt") is not None:
        current = as_int(info.get("completionCnt"))
    else:
        current = as_int((task or {}).get("completionCnt")) + step
    if current <= 0:
        current = 1
    if current > limit:
        current = limit
    return f"{name}({current}/{limit})"

def can_receive(task: Dict[str, Any]) -> bool:
    return as_int(task.get("canReceiveTimes")) > 0

def remain_times(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("assignmentTimesLimit"), 1) - as_int(task.get("completionCnt")), 0)

def browse_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return venue_item(task, lambda row: row.get("status") in (1, "1", None))

def reward_rows(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    result = ((data.get("data") or {}).get("result") or {})
    assignment = result.get("assignmentResult") or {}
    rewards = (assignment.get("rewardsInfo") or {}).get("successRewards") or {}
    rows: List[Dict[str, Any]] = []
    if not isinstance(rewards, dict):
        return rows
    for value in rewards.values():
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            continue
        for row in value:
            if isinstance(row, dict):
                rows.append(row)
    return rows


def reward_gain(data: Dict[str, Any]) -> Tuple[int, float]:
    """名称里带京豆就按后面的数量计。名称里带红包就计红包金额。"""
    beans = 0
    cash = 0.0
    for row in reward_rows(data):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if "京豆" in name:
            beans += as_int(row.get("quantity"))
        elif "红包" in name:
            cash += red_amount(name, row.get("quantity"))
    return beans, cash


def main() -> None:
    run_main(
        lambda cookie: SpecialPriceClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
