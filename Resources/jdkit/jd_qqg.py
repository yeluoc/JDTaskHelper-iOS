# -*- coding: utf-8 -*-
'''
new Env('全球购');
33 9 * * * jd_qqg.py
版本：20261202
'''
"""
全球购：进首页、助力、京豆签到、抽已有次数，再做计时浏览，有次数再抽。

数据来自 Fiddler 抓包 全球购.har（2026-11-27）。业务请求都在 api.m.jd.com。
页面 https://pro.m.jd.com/mall/active/3kJySXAsWt6yaACgabnBPAMwde2K/index.html
linkId=DK5AKix94Val24r4_XsEmQ。

1. 首页进入   apReportTaskPreInfo       h5st 固定为 null
2. 进首页     inviteFissionBeforeHome   h5st appId=02f8d
              inviteFissionHome         h5st appId=eb67b
   首页 inviter 是自己的助力码。进首页不带别人的码，避免顺手助力。
3. 助力       inviteFissionhelp         h5st appId=c5389
   助力前先带对方 inviter 调 inviteFissionBeforeHome。场次是返回的 activityLoopNum，助力带这一场。
   helpResult：1 成功，2 活动太火爆，3 今天次数用完，4 助力次数用完，6 已经助力过，8、10 活动结束。
4. 签到       bean_deliverySign_home / bean_deliverySign_sign
   appid=signed_wh5_ihub，activityId=5358。首页 h5st appId=c1e85，签到 h5st appId=987dd。
   signButton.status=1 才签。成功时 result.value 是京豆。
5. 抽奖       inviteFissionPoll         h5st appId=b3f11
              inviteFissionDrawPrize    h5st appId=c02c6
   次数看首页 prizeNum。80202、80205 不换代理。次数少了按已完成继续抽，次数没少才是火爆，等几秒再试。
   奖品 prizeType=3 计入京豆。这次抽中的名称是「1豆」。
6. 任务       apTaskList、apStartTaskTime、apDoLimitTimeTask
   只做 timeLimitSwitch 为 1 或 2 的浏览会场。会场地址在 taskItemList.itemId。
   先领取，等 timeLimitPeriod 秒再完成。这次是 3 秒。
   不计时的浏览商品这次没有完成请求，只打印后跳过。
   单个任务失败继续下一个。

好友的助力码由服务器下发。第一个号助力好友，后面的号助力第一个号，再按 QQG_ASSIST_PRIORITY、QQG_ASSIST_CODE。
QQG_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。QQG_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 10 次。
助力码按 pt_pin 写在 cache/qqg_invite.json，已有的不覆盖。不助力自己。助力没成功也继续签到、抽奖和做任务。
奖励当场发。只累计京豆。抽奖次数另打印，不计入京豆。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_ap import AREA, CHANNEL, ap_form, ensure_ok, finish_task, is_ok, page_call, start_task
from task_common import as_int, compact, money_text, print_gain, red_amount, titled
from task_farm import assist_limit, assist_priority, load_invite_cache, note_invite_code, warn_missing_priority
from task_plus import message_of

PAGE = "https://pro.m.jd.com/mall/active/3kJySXAsWt6yaACgabnBPAMwde2K/index.html"
LINK_ID = "DK5AKix94Val24r4_XsEmQ"
SIGN_ACTIVITY = "5358"
INVITE_CACHE = os.path.join("cache", "qqg_invite.json")
DEFAULT_ASSIST_TIMES = 10
BROWSE_WAIT_SECONDS = 3
MAX_TASK_ROUNDS = 40
PRIZE_BEAN = 3
DRAW_HOT = {80202, 80205}
DRAW_EMPTY = 80204
DRAW_END = 80200
HOT_RETRY = 3
HOT_WAIT_SECONDS = 5
HELP_OK = 1
HELP_HOT = 2
HELP_TODAY = 3
HELP_FULL = 4
HELP_DONE = 6
HELP_END = {8, 10}
HELP_TEXT = {
    HELP_OK: "已完成",
    HELP_HOT: "活动太火爆",
    HELP_TODAY: "今天助力次数已用完",
    HELP_FULL: "助力次数用完啦",
    HELP_DONE: "已帮好友助力过了",
    8: "本轮活动已结束",
    10: "本时段活动已结束",
}
SIGN_READY = 1

FORM_APPID = {
    "apReportTaskPreInfo": "activities_platform",
    "inviteFissionBeforeHome": "activities_platform",
    "inviteFissionHome": "activities_platform",
    "inviteFissionhelp": "activities_platform",
    "inviteFissionPoll": "activities_platform",
    "inviteFissionDrawPrize": "activities_platform",
    "apTaskList": "activities_platform",
    "apStartTaskTime": "activity_platform_se",
    "apDoLimitTimeTask": "activities_platform",
    "bean_deliverySign_home": "signed_wh5_ihub",
    "bean_deliverySign_sign": "signed_wh5_ihub",
}
H5ST_APPID = {
    "inviteFissionBeforeHome": "02f8d",
    "inviteFissionHome": "eb67b",
    "inviteFissionhelp": "c5389",
    "inviteFissionPoll": "b3f11",
    "inviteFissionDrawPrize": "c02c6",
    "apStartTaskTime": "acb1e",
    "apDoLimitTimeTask": "ebecc",
    "bean_deliverySign_home": "c1e85",
    "bean_deliverySign_sign": "987dd",
}
DRAW_EXT = {
    "qdPageId": "MO-J2011-1",
    "mdClickId": "Babel_dev_other_FissionRed_ClickDraw",
}

_assisted: Dict[str, int] = {}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务").strip()


def task_key(task: Dict[str, Any]) -> str:
    return str(task.get("id") or task_name(task))


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("taskLimitTimes"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def timed_browse(task: Dict[str, Any]) -> bool:
    if str(task.get("taskType") or "") != "BROWSE_CHANNEL":
        return False
    return task.get("timeLimitSwitch") in (1, "1", 2, "2")


def finished_times(data: Dict[str, Any], fallback: int) -> int:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    return as_int(payload.get("userFinishedTimes"), fallback)


def award_of(data: Dict[str, Any]) -> Tuple[int, int]:
    """完成结果里的京豆和抽奖次数。两边都有时只算 awardInfo，避免重复。"""
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    beans = 0
    chances = 0
    rows = payload.get("awardInfo")
    if not isinstance(rows, list) or not rows:
        rows = payload.get("taskAwardResultVOS") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if as_int(row.get("prizeType")) == PRIZE_BEAN or str(row.get("prizeConfigName") or "") == "京豆":
                beans += as_int(row.get("amount"))
        return beans, chances
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("awardId") or "")
        if kind == "BEAN":
            beans += as_int(row.get("factAwardNum"))
        elif kind == "CHANCE_NUM":
            chances += as_int(row.get("factAwardNum"))
    return beans, chances


def print_award(title: str, beans: int, chances: int) -> None:
    if beans:
        print_gain(title, beans)
        return
    if chances:
        print(f"{title}：抽奖次数 x{chances}")
        return
    print(f"{title}：已完成")


def times_limit() -> int:
    return assist_limit("QQG_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def direct_codes() -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 inviter。"""
    raw = os.environ.get("QQG_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"(?:inviterId|inviter)=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and not re.search(r"(?:inviterId|inviter)=", text, re.I):
            add(text)
    return codes


def remember_invite(pin: str, code: str) -> None:
    note_invite_code(INVITE_CACHE, pin, code)


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力好友，后面的号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = cache.get(pin, "")

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        if not code or code in seen or (own and code == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("好友", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, cache.get(first_pin, ""))
    for priority in assist_priority("QQG_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


class GlobalClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.red = carried_earnings()[1]
        self.inviter = ""
        self._said_loop = False
        self._used_items: set = set()
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, PAGE, headless="接口会被判定为 403"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        t = str(int(time.time() * 1000))
        appid = FORM_APPID[function_id]
        if function_id in H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                t,
            )
        else:
            h5st = "null"
        extra = DRAW_EXT if function_id == "inviteFissionDrawPrize" else None
        form = ap_form(self, function_id, body, t, appid, h5st, PAGE, ext_extra=extra)
        if function_id != "apTaskList":
            return form
        ordered = dict(form)
        tail = ordered.pop("cthr", None)
        ordered["imei"] = ""
        ordered["aid"] = ""
        ordered["openudid"] = self.openudid or self.uuid
        ordered["adid"] = ""
        if tail is not None:
            ordered["cthr"] = tail
        return ordered

    def call(self, function_id: str, body: Dict[str, Any], *, watch_hot: bool = True) -> Dict[str, Any]:
        return page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"https://api.m.jd.com/api?functionId={function_id}",
            lambda: self._form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
            watch_hot=watch_hot,
        )

    def enter(self) -> None:
        data = self.call("apReportTaskPreInfo", {"linkId": LINK_ID})
        if not is_ok(data):
            print(f"首页进入：{message_of(data) or data.get('code') or '失败'}")

    def home(self) -> Dict[str, Any]:
        """不带分享链接上的 inviter。带上就会顺手助力。前置首页的 activityLoopNum 是自己这场。"""
        opened = self.call(
            "inviteFissionBeforeHome",
            {"linkId": LINK_ID, "isJdApp": True, "inviter": ""},
        )
        if is_ok(opened) and not self._said_loop:
            pre = opened.get("data") if isinstance(opened.get("data"), dict) else {}
            loop = pre.get("activityLoopNum")
            if loop not in (None, ""):
                print(f"场次：{loop}")
                self._said_loop = True
        data = self.call("inviteFissionHome", {"linkId": LINK_ID, "inviter": ""})
        ensure_ok(data, "查询抽奖")
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        self.inviter = str(info.get("inviter") or "")
        remember_invite(self.profile.pt_pin, self.inviter)
        return info

    def task_rows(self, hide_assist: bool) -> List[Dict[str, Any]]:
        body: Dict[str, Any] = {
            "linkId": LINK_ID,
            "queryType": 0,
            "channel": CHANNEL,
            "area": AREA,
        }
        if hide_assist:
            body["assistTaskFilter"] = 1
        data = self.call("apTaskList", body)
        ensure_ok(data, "获取任务列表")
        rows = data.get("data") or []
        if not isinstance(rows, list):
            raise ApiError(f"任务列表格式异常: {rows!r}")
        return [row for row in rows if isinstance(row, dict)]

    def latest_loop(self, code: str) -> Any:
        """对方当前场次。前置首页带上这个 inviter，activityLoopNum 就是最新一轮。"""
        data = self.call(
            "inviteFissionBeforeHome",
            {"linkId": LINK_ID, "isJdApp": True, "inviter": code},
            watch_hot=False,
        )
        if not is_ok(data):
            return None
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        loop = info.get("activityLoopNum")
        if loop in (None, ""):
            return None
        return loop

    def assist_one(self, code: str, loop: Any = None) -> Tuple[str, str]:
        """返回 ok、full、hot、done、stop、fail 和页面文案。助力接口的火爆不换代理。"""
        body: Dict[str, Any] = {
            "linkId": LINK_ID,
            "isJdApp": True,
            "inviter": code,
            "clientFirstLaunchInfo": "",
            "userFirstLaunchInfo": "",
            "area": AREA,
        }
        if loop not in (None, ""):
            body["activityLoopNum"] = loop
        data = self.call("inviteFissionhelp", body, watch_hot=False)
        if not is_ok(data):
            return "fail", str(data.get("errMsg") or message_of(data) or data.get("code") or "失败")
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        result = as_int(info.get("helpResult"), -1)
        text = HELP_TEXT.get(result, str(data.get("errMsg") or "失败"))
        if result == HELP_OK:
            return "ok", text
        if result == HELP_FULL:
            return "full", text
        if result == HELP_DONE:
            return "done", text
        if result == HELP_HOT:
            return "hot", text
        if result == HELP_TODAY or result in HELP_END:
            return "stop", text
        return "fail", text

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "好友":
            return
        from author_tasks import note_author_assist

        note_author_assist("全球购", self.profile.pt_pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if assist_full(code):
                continue
            if self.inviter and code == self.inviter:
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                loop = self.latest_loop(code)
                if loop not in (None, ""):
                    print(f"助力 {label} 场次：{loop}")
                status, message = self.assist_one(code, loop)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                print(f"助力 {label}：已完成")
                self._note_author(label, "ok", "已完成")
                continue
            if status == "full":
                note_assist_full(code)
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)
            if status == "stop":
                return

    def sign(self) -> None:
        data = self.call(
            "bean_deliverySign_home",
            {"iHubType": "simple", "activityId": SIGN_ACTIVITY},
        )
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        if not is_ok(data) or as_int(payload.get("bizCode"), -1) != 0:
            print(f"签到：{payload.get('bizMsg') or message_of(data) or data.get('code') or '失败'}")
            return
        status = as_int((result.get("signButton") or {}).get("status"), -1)
        if status != SIGN_READY:
            print("签到：已完成")
            return
        data = self.call("bean_deliverySign_sign", {"activityId": SIGN_ACTIVITY})
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        if not is_ok(data) or as_int(payload.get("bizCode"), -1) != 0 or not result.get("rewardSuccess"):
            print(f"签到：{payload.get('bizMsg') or message_of(data) or data.get('code') or '失败'}")
            return
        beans = as_int(result.get("value"))
        self.beans += beans
        print_award("签到", beans, 0)

    def chances(self, info: Dict[str, Any]) -> int:
        return max(as_int(info.get("prizeNum")), 0)

    def poll(self) -> None:
        data = self.call("inviteFissionPoll", {"linkId": LINK_ID})
        if not is_ok(data):
            print(f"抽奖次数查询：{data.get('errMsg') or message_of(data) or '失败'}")

    def draw_once(self) -> str:
        """返回 hot、stop、ok。火爆不换代理，次数有没有被扣由调用方看首页。"""
        self.poll()
        data = self.call(
            "inviteFissionDrawPrize",
            {"linkId": LINK_ID, "area": AREA},
            watch_hot=False,
        )
        code = as_int(data.get("code"), -1)
        if code in DRAW_HOT:
            return "hot"
        if code == DRAW_EMPTY:
            print("抽奖：抽奖次数用光啦")
            return "stop"
        if code == DRAW_END:
            print("抽奖：本场活动已经结束")
            return "stop"
        if not is_ok(data):
            print(f"抽奖：{data.get('errMsg') or message_of(data) or '失败'}")
            return "stop"
        prize = data.get("data") if isinstance(data.get("data"), dict) else {}
        amount = as_int(prize.get("amount"))
        name = str(prize.get("prizeConfigName") or "")
        desc = str(prize.get("prizeDesc") or "")
        if as_int(prize.get("prizeType")) == PRIZE_BEAN or "京豆" in name or name.endswith("豆"):
            self.beans += amount
            print_gain("抽奖", amount)
            return "ok"
        text = name or desc
        if "红包" in text:
            self.red += red_amount(text, prize.get("amount"))
        print(f"抽奖：{text}" if text else "抽奖：已完成")
        return "ok"

    def draw_all(self, info: Dict[str, Any]) -> None:
        left = self.chances(info)
        print(f"抽奖次数：{left}")
        hot_left = HOT_RETRY
        while left > 0:
            try:
                status = self.draw_once()
            except (ApiError, H5stError) as exc:
                print(f"抽奖：{exc}")
                return
            if status == "stop":
                return
            pause(2)
            info = self.home()
            now = self.chances(info)
            if status == "hot" and now >= left:
                hot_left -= 1
                if hot_left <= 0:
                    print("抽奖：连续火爆，剩下的次数这次不抽了")
                    return
                print(f"抽奖：次数还在，{HOT_WAIT_SECONDS} 秒后再试")
                pause(HOT_WAIT_SECONDS)
                continue
            if status == "hot":
                print("抽奖：已完成")
            hot_left = HOT_RETRY
            if now <= 0:
                return
            left = now

    def next_item(self, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rows = task.get("taskItemList") or []
        if not isinstance(rows, list):
            return None
        for item in rows:
            if not isinstance(item, dict) or item.get("itemFinished"):
                continue
            item_id = str(item.get("itemId") or "").strip()
            if item_id.startswith("http") and item_id not in self._used_items:
                return item
        return None

    def do_timed(self, task: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "").strip()
        self._used_items.add(item_id)
        pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        extra = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
        switch = pipe.get("timeLimitSwitch")
        if switch is None:
            switch = task.get("timeLimitSwitch")
        merged: Dict[str, Any] = {
            "taskType": pipe.get("taskType") or "BROWSE_CHANNEL",
            "timeLimitSwitch": switch,
            "assignmentId": pipe.get("assignmentId") or "",
        }
        if extra.get("itemId") not in (None, ""):
            merged["itemId"] = extra.get("itemId")
        start_task(
            self.call,
            {
                "linkId": LINK_ID,
                "taskId": task.get("id"),
                "itemId": item_id,
                "taskInsert": bool(item.get("taskInsert")),
                "pipeExt": merged,
                "channel": CHANNEL,
            },
        )
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS)
        return finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS)

    def do_tasks(self) -> None:
        noted = set()
        stalled = set()
        for _ in range(MAX_TASK_ROUNDS):
            chosen: Optional[Dict[str, Any]] = None
            title = ""
            for task in self.task_rows(True):
                key = task_key(task)
                name = task_name(task)
                if not timed_browse(task):
                    if key not in noted and not task_done(task):
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
                title = titled("浏览", name)
                if task_done(task):
                    if key not in noted:
                        print(f"{title}：已完成")
                        noted.add(key)
                    continue
                if key in stalled:
                    continue
                chosen = task
                break
            if chosen is None:
                return
            key = task_key(chosen)
            item = self.next_item(chosen)
            if item is None:
                print(f"跳过 {task_name(chosen)}")
                stalled.add(key)
                continue
            before = as_int(chosen.get("taskDoTimes"))
            try:
                data = self.do_timed(chosen, item)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，继续下一个: {title} -> {exc}")
                stalled.add(key)
                continue
            done = finished_times(data, before + 1)
            if done <= before:
                print(f"跳过 {task_name(chosen)}")
                stalled.add(key)
                continue
            beans, chances = award_of(data)
            self.beans += beans
            shown = title
            limit = task_limit(chosen)
            if limit > 1:
                shown = f"{title}({done}/{limit})"
            print_award(shown, beans, chances)

    def run(self, pairs: Optional[List[Tuple[str, str]]] = None) -> None:
        try:
            self.enter()
            self.home()
            self.assist_many(pairs or [])
            try:
                self.sign()
                self.draw_all(self.home())
                self.do_tasks()
                self.draw_all(self.home())
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，跳过该账号: {exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red:
                print(f"账号收益：红包🧧 x{money_text(self.red)}")
            save_script_earnings(self.cookie, self.beans, self.red)
            self.close()


def main() -> None:
    notify(
        "第一个号助力好友，后面的号助力第一个号",
        "环境变量 QQG_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 10 次。",
        "环境变量 QQG_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在好友或第一个号后面。",
        "环境变量 QQG_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 inviter 的分享链接。排在优先 pin 之后。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    warn_missing_priority(assist_priority("QQG_ASSIST_PRIORITY"), INVITE_CACHE)
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > 1 and not missed_first and not load_invite_cache(INVITE_CACHE).get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        from author_tasks import author_open

        pairs = assist_targets(name, author_open("全球购", index == 1), first_pin)
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if pairs:
            shown = "、".join(label for label, _code in pairs)
            print(f"助力顺序：{shown}（每个助力码最多被助力{times_limit()}次）")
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
                lambda cookie=cookie, pairs=pairs: GlobalClient(cookie).run(pairs),
                retry_reason="准备重试该账号",
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ApiError(f"{failed}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
