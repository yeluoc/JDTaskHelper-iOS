# -*- coding: utf-8 -*-
'''
new Env('新奇盲盒');
26 5 * * * jd_xqmh.py
版本：20261202
'''
"""
新奇盲盒：签到、做频道任务，白名单再领票，其余号助力大号。

数据来自 抓包/新奇盲盒.har（2026-11-27）。
频道页 https://pro.m.jd.com/mall/active/4Va8jNzzHPqgTUhxwiTn9PHyVZCB/index.html
票数页 https://pro.m.jd.com/mall/active/wCHVHkWh4MZnzs38WGuHCuAtwkb/index.html

1. 频道任务  common_task_list、common_do_task
   appid=Bigsale，h5st appId=7f3ea，channelId=8。
   签到 assignmentType=5，itemId 取签到项，奖励随完成返回。
   逛频道和小组件是 assignmentType=0，itemId=1。要手动领的先完成再领。
   关注频道 assignmentType=3，itemId 取 followChannel。
   浏览 assignmentType=1。outerTaskType 是 7、8、9 或 waitDuration 大于 0 时先领取再等。
   商品 outerTaskType=2 直接完成。固定到首页和九宫格没有完成请求，跳过。
   成功奖励名称是「1个京豆」这种，rewardType=3 才计入。UMC 盲盒机会不计入。
2. 场次      interact_executor  channelCode=novelty
   助力场次和邀请码写死大号。appid=newtry，h5st appId=35fa0。
3. 票数      apTaskList  linkId 见 LINK_ID
   浏览商品、关注频道直接 apsDoTask。限时浏览先 apStartTaskTime，等 timeLimitPeriod 秒再 apDoLimitTimeTask。
   好友助力和固定首页、回访没有完成请求，跳过。票数不计入京豆。
   只有大号 jd_60427e59ee594、小号 jd_xXMVYZgbEhQG 做。
4. 助力      interact_executor  sceneCode=pk_race_do_task  client=wxapp
   抓包里只有微信小程序提交过助力，App 里没有这条请求。
   每个号都助力大号 jd_60427e59ee594 一次。不助力自己。邀请码和场次写死。
   pk_race_home 不带场次时的 currentRoundConfig.roundId 和写死场次不一致，这次不助力。
   结果用 note_author_assist 上报，本地不打印。失败不重试，也不跳过该账号后面的任务。

单个任务失败继续下一个。签名和请求都从活动页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    note_run,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send, request_json
from proxy_pool import ProxyError, pool
from task_common import as_int, assignment_of, compact, print_gain, success_rewards, task_done, titled
import task_ap

MARKET_PAGE = "https://pro.m.jd.com/mall/active/4Va8jNzzHPqgTUhxwiTn9PHyVZCB/index.html"
PK_PAGE = "https://pro.m.jd.com/mall/active/wCHVHkWh4MZnzs38WGuHCuAtwkb/index.html"
API_HOST = "https://api.m.jd.com/"
CHANNEL_ID = "8"
LINK_ID = "oElii3BMC-U4H76oXc1JaA"
FORM_APPID = "Bigsale"
H5ST_APPID = "7f3ea"
PK_APPID = "newtry"
PK_H5ST = "35fa0"
CHANNEL_CODE = "novelty"
AREA = "12_978_4459_36521"
CLIENT = "apple"
ASSIST_CLIENT = "wxapp"
# 票数任务仍是这两个号。助力码是大号本期 pk_race_home 返回的，写死后不再现取。
DEFAULT_TICKET = ("jd_60427e59ee594", "jd_xXMVYZgbEhQG")
ASSIST_PIN = "jd_60427e59ee594"
ASSIST_ROUND = "37424"
ASSIST_CODE = "8noOSdeGqGkTZTzOrTnB_eyK_MKEiUCXw7TOifQux9Ob-1h3X2l1gKdeT1l8_1gXuChT9zASHCjAp7rB8oQIKEWnfJHPbqpVrxAn"
TYPE_VISIT = 0
TYPE_BROWSE = 1
TYPE_FOLLOW = 3
TYPE_SIGN = 5
COUNTDOWN_OUTER = (7, 8, 9)
PRODUCT_OUTER = 2
BROWSE_EXTRA = 2
BUSY = (-106, -114, -205, -300)
OK_SUB = {"0", "1", "2", "103"}
# 这一轮读到的本期场次。None 表示还没读。
_LIVE_ROUND: Optional[str] = None


def ticket_pins() -> List[str]:
    return list(DEFAULT_TICKET)


def ext_rows(task: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    raw = (task.get("ext") or {}).get(key)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    rows = []
    for row in raw:
        if isinstance(row, dict) and row.get("itemId") not in (None, ""):
            rows.append(row)
    pending = [row for row in rows if row.get("status") in (1, "1", None)]
    return pending or rows


def sign_item(task: Dict[str, Any]) -> str:
    raw = (task.get("ext") or {}).get("sign") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    if isinstance(raw, dict) and raw.get("itemId") not in (None, ""):
        return str(raw.get("itemId"))
    return "1"


def manual_reward(task: Dict[str, Any]) -> bool:
    rewards = task.get("rewards") or []
    if not rewards or not isinstance(rewards[0], dict):
        return False
    return as_int(rewards[0].get("manualReward")) == 1


def text_seconds(task: Dict[str, Any]) -> int:
    text = f"{task.get('assignmentDesc') or ''}{task.get('assignmentName') or ''}"
    matched = re.search(r"(\d+)\s*(?:s|秒)", text, flags=re.I)
    if not matched:
        return 0
    return as_int(matched.group(1))


def bean_of(data: Dict[str, Any]) -> int:
    """这次抓包的京豆名称是「1个京豆」。只认 rewardType=3，UMC 盲盒机会不算。"""
    total = 0
    for row in success_rewards(assignment_of(data)):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if as_int(row.get("rewardType")) == 3 and "京豆" in name:
            total += as_int(row.get("quantity"))
    return total


def ticket_of(data: Dict[str, Any]) -> int:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = payload.get("awardInfo") or []
    total = 0
    if not isinstance(rows, list):
        return 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("awardTitle") or "") != "票数":
            continue
        total += as_int(row.get("factAwardNum") or row.get("configAwardNum"))
    return total


def biz_code(data: Dict[str, Any]) -> Tuple[int, str]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    text = str(inner.get("bizMsg") or data.get("message") or data.get("msg") or "")
    code = as_int(inner.get("bizCode"), 0 if text == "" else -1)
    if "参与人数较多" in text:
        return -300, text
    return code, text


def priority_first(accounts: List[Any], pins: List[str]) -> List[Any]:
    placed = set()
    front: List[Any] = []
    for pin in pins:
        for index, profile in enumerate(accounts):
            if index in placed or profile.pt_pin != pin:
                continue
            front.append(profile)
            placed.add(index)
    rest = [profile for index, profile in enumerate(accounts) if index not in placed]
    return front + rest


class NoveltyClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.red = carried_earnings()[1]
        self.tickets = 0
        self.channel_id = CHANNEL_ID
        self.tasks: List[Dict[str, Any]] = []
        self.ext_map: Dict[str, Any] = {}
        self._bridge: Optional[EdgeBridge] = EdgeBridge(self.user_agent, MARKET_PAGE, headless=None)

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _channel_query(self, function_id: str, stamp: str) -> Dict[str, str]:
        return {
            "area": AREA,
            "clientVersion": self.profile.client_version,
            "client": CLIENT,
            "loginType": "2",
            "t": stamp,
            "appid": FORM_APPID,
            "xAPIClientLanguage": "zh_CN",
            "functionId": function_id,
            "uuid": self.uuid,
            "d_model": self.profile.d_model,
            "d_brand": self.profile.d_brand,
            "model": self.profile.d_model,
            "osVersion": self.profile.os_version,
        }

    def channel_call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        body_text = compact(body)

        def send(_attempt: int) -> Any:
            bridge = self._bridge
            stamp = str(int(time.time() * 1000))
            form = {
                "body": body_text,
                "h5st": bridge.sign(
                    function_id, body_text, H5ST_APPID, FORM_APPID, CLIENT, self.profile.client_version, stamp
                ),
                "x-api-eid-token": self.eid_token,
            }
            url = API_HOST + "?" + urlencode(self._channel_query(function_id, stamp))
            return page_send(bridge, url, form, self.cookie)

        return request_json(
            function_id,
            send,
            self.retries,
            zero_retry=False,
            check=self._busy_check(),
        )

    def interact(
        self,
        scene: str,
        body: Dict[str, Any],
        client: str = CLIENT,
        *,
        retries: Optional[int] = None,
        watch_hot: bool = True,
    ) -> Dict[str, Any]:
        body_text = compact(body)

        def send(_attempt: int) -> Any:
            bridge = self._bridge
            stamp = str(int(time.time() * 1000))
            query = {
                "area": AREA,
                "loginType": "2",
                "client": client,
                "appid": PK_APPID,
                "t": stamp,
                "uuid": self.uuid,
                "xAPIClientLanguage": "zh_CN",
                "functionId": "interact_executor",
                "channelCode": CHANNEL_CODE,
                "sceneCode": scene,
            }
            if client == CLIENT:
                query["clientVersion"] = self.profile.client_version
            else:
                query["loginWQBiz"] = "tttwxapp"
            form = {
                "body": body_text,
                "h5st": bridge.sign(
                    "interact_executor",
                    body_text,
                    PK_H5ST,
                    PK_APPID,
                    client,
                    self.profile.client_version if client == CLIENT else "",
                    stamp,
                ),
                "x-api-eid-token": self.eid_token,
            }
            return page_send(
                bridge,
                API_HOST + "?" + urlencode(query),
                form,
                self.cookie,
                watch_hot=watch_hot,
            )

        data = request_json(
            scene,
            send,
            self.retries if retries is None else retries,
            zero_retry=False,
            network_retry=watch_hot,
            check=self._busy_check() if watch_hot else None,
        )
        code, message = biz_code(data)
        if code not in (0,):
            raise ApiError(message or f"bizCode={code}", code, data)
        return data

    def ap_call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int) -> Any:
            return page_send(
                self._bridge,
                f"https://api.m.jd.com/api?functionId={function_id}",
                self._ap_form(function_id, body),
                self.cookie,
            )

        return request_json(
            function_id,
            send,
            self.retries,
            zero_retry=False,
            http_prefix=f"{function_id} ",
        )

    def _ap_form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        stamp = str(int(time.time() * 1000))
        appid = task_ap.FORM_APPID[function_id]
        if function_id in task_ap.H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                task_ap.H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                stamp,
            )
        else:
            h5st = "null"
        return task_ap.ap_form(self, function_id, body, stamp, appid, h5st, PK_PAGE)

    def _busy_check(self):
        def check(data: Dict[str, Any], attempt: int) -> Optional[str]:
            code, message = biz_code(data)
            if code in BUSY and attempt < self.retries:
                return message or str(code)
            return None

        return check

    def refresh(self) -> None:
        data = self.channel_call(
            "common_task_list",
            {"ext": {"queryReceiveTimes": 1}, "extMap": {"sceneType": 2}, "channelId": self.channel_id},
        )
        self._raise_channel(data, "获取任务列表")
        result = ((data.get("data") or {}).get("result") or {})
        info = result.get("taskInfo") or {}
        tasks = info.get("taskList") or []
        if not isinstance(tasks, list):
            raise ApiError("任务列表格式异常", payload=data)
        ext_map = result.get("extMap") if isinstance(result.get("extMap"), dict) else {}
        self.tasks = [row for row in tasks if isinstance(row, dict)]
        self.ext_map = ext_map

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def do_task(self, body: Dict[str, Any], action: str) -> Dict[str, Any]:
        data = self.channel_call("common_do_task", body)
        self._raise_channel(data, action)
        return data

    def note(self, label: str, name: str, data: Dict[str, Any]) -> None:
        beans = bean_of(data)
        self.beans += beans
        print_gain(titled(label, name), beans)

    def note_ticket(self, name: str, data: Dict[str, Any]) -> None:
        amount = ticket_of(data)
        self.tickets += amount
        title = name or "任务"
        if amount:
            print(f"{title}：票数 x{amount}")
        else:
            print(f"{title}：已完成")

    def run(self) -> None:
        pin = self.profile.pt_pin
        try:
            self.run_channel()
            if pin in ticket_pins():
                self.run_tickets()
            self.run_assist()
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            if pin in ticket_pins() or self.tickets:
                print(f"账号收益：票数 x{self.tickets}")
            save_script_earnings(self.cookie, self.beans, self.red)
            self.close()

    def run_channel(self) -> None:
        self.refresh()
        self.do_signs()
        hidden = {str(item) for item in (self.ext_map.get("homeShowTaskList") or []) if item}
        for task in list(self.tasks):
            assignment_id = str(task.get("encryptAssignmentId") or "")
            if not assignment_id or assignment_id in hidden:
                continue
            kind = as_int(task.get("assignmentType"), -1)
            if kind == TYPE_SIGN:
                continue
            if kind == TYPE_VISIT:
                self.do_visit(assignment_id)
            elif kind == TYPE_FOLLOW:
                self.do_follow(assignment_id)
            elif kind == TYPE_BROWSE:
                self.do_browse(assignment_id)

    def do_signs(self) -> None:
        for task in list(self.tasks):
            if as_int(task.get("assignmentType"), -1) != TYPE_SIGN:
                continue
            assignment_id = str(task.get("encryptAssignmentId") or "")
            name = str(task.get("assignmentName") or "签到")
            fresh = self.find(assignment_id) or task
            if task_done(fresh):
                continue
            try:
                data = self.do_task(self._body(assignment_id, sign_item(fresh), None), "签到")
                self.note("签到", name, data)
                self.refresh()
            except ApiError as exc:
                print(f"签到 {name} 失败：{exc}")

    def do_visit(self, assignment_id: str) -> None:
        task = self.find(assignment_id)
        if not task or task_done(task):
            return
        name = str(task.get("assignmentName") or assignment_id)
        try:
            data = self.do_task(self._body(assignment_id, "1", None), name)
            if manual_reward(task):
                seconds = text_seconds(task)
                if seconds:
                    pause(seconds, name)
                data = self.do_task(self._body(assignment_id, "1", 1), f"{name}领奖")
            self.note("完成", name, data)
            self.refresh()
        except ApiError as exc:
            print(f"完成 {name} 失败：{exc}")

    def do_follow(self, assignment_id: str) -> None:
        task = self.find(assignment_id)
        if not task or task_done(task):
            return
        name = str(task.get("assignmentName") or assignment_id)
        items = ext_rows(task, "followChannel")
        if not items:
            print(f"关注 {name}：没有可关注的频道")
            return
        item_id = str(items[0].get("itemId") or "")
        try:
            data = self.do_task(
                {"channelId": self.channel_id, "itemId": item_id, "assignmentId": assignment_id, "actionType": 0},
                "关注",
            )
            if manual_reward(task):
                data = self.do_task(self._body(assignment_id, None, 1), "关注领奖")
            self.note("关注", name, data)
            self.refresh()
        except ApiError as exc:
            print(f"关注 {name} 失败：{exc}")

    def do_browse(self, assignment_id: str) -> None:
        used = set()
        for _ in range(12):
            task = self.find(assignment_id)
            if not task or task_done(task):
                return
            name = str(task.get("assignmentName") or assignment_id)
            outer = as_int((task.get("ext") or {}).get("outerTaskType"), -1)
            if outer == PRODUCT_OUTER or (task.get("ext") or {}).get("extraType") == "productsInfo":
                items = ext_rows(task, "productsInfo")
            else:
                items = ext_rows(task, "shoppingActivity")
            item = next((row for row in items if str(row.get("itemId")) not in used), None)
            if not item:
                print(f"浏览 {name}：没有可浏览的入口")
                return
            item_id = str(item.get("itemId") or "")
            used.add(item_id)
            wait = as_int((task.get("ext") or {}).get("waitDuration"))
            try:
                if wait > 0 or outer in COUNTDOWN_OUTER:
                    self.do_task(
                        {
                            "channelId": self.channel_id,
                            "itemId": item_id,
                            "assignmentId": assignment_id,
                            "ext": {"jumpUrl": item.get("url") or ""},
                            "actionType": 1,
                        },
                        "领取浏览",
                    )
                    pause(max(wait, 1) + BROWSE_EXTRA, name)
                data = self.do_task(self._body(assignment_id, item_id, None), "浏览")
                if manual_reward(task):
                    data = self.do_task(self._body(assignment_id, item_id, 1), "浏览领奖")
                self.note("浏览", name, data)
                self.refresh()
            except ApiError as exc:
                print(f"浏览 {name} 失败：{exc}")
                return

    def run_tickets(self) -> None:
        if self.profile.missing_conditional("wg_token"):
            print(f"账号 {self.profile.pt_pin} 缺少 wg-sdk-token，跳过获取票数")
            return
        try:
            tasks = [
                row
                for row in task_ap.get_task_list(self.ap_call, LINK_ID)
                if isinstance(row, dict)
            ]
        except (ApiError, ValueError) as exc:
            print(f"获取票数任务失败：{exc}")
            return
        for task in tasks:
            kind = str(task.get("taskType") or "")
            name = str(task.get("taskShowTitle") or kind or "任务")
            if kind in ("SHARE_INVITE", "CUMULATIVE_TIMES"):
                continue
            if task.get("taskFinished"):
                continue
            limit = max(as_int(task.get("taskLimitTimes"), 1), 1)
            if as_int(task.get("taskDoTimes")) >= limit:
                continue
            try:
                if kind == "BROWSE_CHANNEL" and task.get("timeLimitSwitch") in (1, "1", 2, "2"):
                    self.do_timed_ticket(task, name)
                elif kind in ("BROWSE_PRODUCT", "FOLLOW_CHANNEL", "BROWSE_CHANNEL"):
                    self.do_plain_ticket(task, name)
            except ApiError as exc:
                print(f"{name} 失败：{exc}")

    def do_plain_ticket(self, task: Dict[str, Any], name: str) -> None:
        limit = max(as_int(task.get("taskLimitTimes"), 1), 1)
        done = as_int(task.get("taskDoTimes"))
        for item_id, pipe_item in self.ticket_items(task):
            if done >= limit:
                return
            data = self.ap_call("apsDoTask", self._ticket_body(task, item_id, pipe_item))
            task_ap.ensure_ok(data, name)
            self.note_ticket(name, data)
            done += 1

    def do_timed_ticket(self, task: Dict[str, Any], name: str) -> None:
        current = task
        limit = max(as_int(task.get("taskLimitTimes"), 1), 1)
        for _ in range(limit):
            if current.get("taskFinished") or as_int(current.get("taskDoTimes")) >= limit:
                return
            items = self.ticket_items(current)
            if not items:
                print(f"{name}：没有可浏览的入口")
                return
            item_id, pipe_item = items[0]
            pipe = current.get("pipeExt") if isinstance(current.get("pipeExt"), dict) else {}
            task_ap.start_task(
                self.ap_call,
                {
                    "linkId": LINK_ID,
                    "taskId": current.get("id"),
                    "itemId": item_id,
                    "taskInsert": False,
                    "pipeExt": {
                        "taskType": current.get("taskType"),
                        "assignmentId": pipe.get("assignmentId") or "",
                        "itemId": pipe_item,
                    },
                    "channel": task_ap.CHANNEL,
                },
            )
            wait = as_int(current.get("timeLimitPeriod")) or 10
            data = task_ap.finish_task(self.ap_call, LINK_ID, wait, wait)
            self.note_ticket(name, data)
            rows = [
                row
                for row in task_ap.get_task_list(self.ap_call, LINK_ID)
                if isinstance(row, dict)
            ]
            found = None
            assign = str(pipe.get("assignmentId") or "")
            for row in rows:
                row_pipe = row.get("pipeExt") if isinstance(row.get("pipeExt"), dict) else {}
                if str(row_pipe.get("assignmentId") or "") == assign:
                    found = row
                    break
            if not found:
                return
            current = found

    def ticket_items(self, task: Dict[str, Any]) -> List[Tuple[str, str]]:
        pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        data = self.ap_call(
            "apTaskDetail",
            {
                "taskType": task.get("taskType"),
                "taskId": task.get("id"),
                "channel": task_ap.CHANNEL,
                "checkVersion": True,
                "linkId": LINK_ID,
                "pipeExt": {
                    "taskType": pipe.get("taskType") or task.get("taskType") or "",
                    "assignmentId": pipe.get("assignmentId") or "",
                },
            },
        )
        task_ap.ensure_ok(data, "获取票数明细")
        items = (data.get("data") or {}).get("taskItemList") or []
        found: List[Tuple[str, str]] = []
        if not isinstance(items, list):
            return found
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("itemId") or "").strip()
            if not item_id:
                continue
            item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
            pipe_item = item_pipe.get("itemId")
            if pipe_item in (None, ""):
                pipe_item = item.get("itemName") if item_id.startswith("http") else item_id
            found.append((item_id, str(pipe_item or "")))
        return found

    def live_round(self) -> str:
        """不带场次的 pk_race_home 返回本期 roundId。读到之后这一轮后面的号不再请求。"""
        global _LIVE_ROUND
        if _LIVE_ROUND is not None:
            return _LIVE_ROUND
        home = self.interact("pk_race_home", {})
        result = ((home.get("data") or {}).get("result") or {})
        cfg = result.get("currentRoundConfig") if isinstance(result.get("currentRoundConfig"), dict) else {}
        _LIVE_ROUND = str(cfg.get("roundId") or "")
        return _LIVE_ROUND

    def run_assist(self) -> None:
        from author_tasks import author_code, author_open, note_author_assist

        pin = self.profile.pt_pin
        if pin == ASSIST_PIN or not author_open("新奇盲盒", True):
            return

        def report(status: str, reason: str) -> None:
            note_author_assist("新奇盲盒", pin, status, reason)

        try:
            round_code = self.live_round()
        except (ApiError, H5stError) as exc:
            report("fail", str(exc))
            return
        if round_code != ASSIST_ROUND:
            report("skip", f"当前场次 {round_code or '未知'}，写死的是 {ASSIST_ROUND}")
            return
        try:
            # 人数较多或火爆只放弃这一次助力，不重试，也不要把账号判失败。
            self.interact(
                "pk_race_do_task",
                {"roundCode": ASSIST_ROUND, "inviteCode": author_code()},
                ASSIST_CLIENT,
                retries=1,
                watch_hot=False,
            )
        except (ApiError, H5stError) as exc:
            report("fail", str(exc))
            return
        report("ok", "已完成")

    def _body(self, assignment_id: str, item_id: Optional[str], receive: Optional[int]) -> Dict[str, Any]:
        return {
            "channelId": self.channel_id,
            "itemId": item_id,
            "assignmentId": assignment_id,
            "actionType": 0,
            "ext": {"doReceiveRewards": receive},
        }

    def _ticket_body(self, task: Dict[str, Any], item_id: str, pipe_item: str) -> Dict[str, Any]:
        pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        task_type = pipe.get("taskType") or task.get("taskType")
        return {
            "taskType": task_type,
            "taskId": task.get("id"),
            "channel": task_ap.CHANNEL,
            "checkVersion": True,
            "linkId": LINK_ID,
            "pipeExt": {
                "taskType": task_type,
                "assignmentId": pipe.get("assignmentId") or "",
                "itemId": pipe_item,
            },
            "taskInsert": False,
            "itemId": item_id,
        }

    @staticmethod
    def _raise_channel(data: Dict[str, Any], action: str) -> None:
        code = data.get("code")
        if str(code) not in ("0", "200"):
            message = data.get("msg") or data.get("message") or "未知错误"
            raise ApiError(f"{action}失败: code={code} msg={message}", code, data)
        inner = data.get("data")
        if not isinstance(inner, dict):
            return
        biz, message = biz_code(data)
        if biz not in (0,):
            raise ApiError(f"{action}失败: {message or biz}", biz, data)
        sub = str(assignment_of(data).get("subCode") or "0")
        if sub not in OK_SUB:
            text = str(assignment_of(data).get("msg") or "未知错误")
            raise ApiError(f"{action}失败: {text}", sub, data)


def main() -> None:
    notify()
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    accounts = priority_first(accounts, ticket_pins())
    failed = 0
    total = len(accounts)
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        print(f"\n======== 账号{index}/{total}：{name} ========")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        with account_session(profile):
            signed_in = check_login(cookie, index, name)
            if signed_in is LOGIN_HOT:
                continue
            if not signed_in:
                failed += 1
                continue
            ok = run_account(
                name,
                lambda cookie=cookie: NoveltyClient(cookie=cookie).run(),
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        note_run("fail", f"{failed}/{total} 个账号失败", failed, total)
        raise ApiError(f"{failed}/{total} 个账号失败")
    note_run("ok", failed=failed, total=total)


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
