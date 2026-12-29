# -*- coding: utf-8 -*-
'''
new Env('天天挂京豆');
42 5 * * * jd_ttgjd.py
版本：20261202
'''
"""
天天挂京豆（京豆频道 H5）脚本。

数据来自 Fiddler 抓包 天天刮京豆2.har（2026-10-30）、刮京豆任务补全.har（2026-11-10）
和 天天刮京东累计签到.har（2026-11-12）。
只覆盖这次日志里实际出现的业务接口：

1. 获取任务列表  bff_rightsCenter_jdInteractTask   scene=jdInteractTask
2. 做任务        bff_rightsCenter_interaction      actionType=1  领取浏览任务
3. 完成任务      bff_rightsCenter_interaction      actionType=0  上报浏览完成
4. 刮豆/抽奖     bff_rightsCenter_interaction      actionType=100 消耗刮卡次数换京豆
5. 连签奖励      bff_rightsCenter_interaction      activityCode=beanRewardNode 领取累计签到

刮京豆任务补全.har 里，等待 0 秒的逛好物用 actionType=1 就直接完成。
添加桌面小组件是 assignmentType=10338，只交 actionType=0。
从我的-京豆访问是 assignmentType=10234，先领再交。
访问互动游戏先领任务，再打开互动游戏页，回来后任务列表会变成已完成。
玩一玩小程序这次抓包没有完成请求。任务上的 canReceiveTimes 是还没刮的次数。

任务列表和做任务的表单一样：scval=test01、d_brand=iPhone，不带 t，h5st appId=b63ff。
查余额才带 t，scval 是字符串 undefined，h5st appId=35fa0。
签名字段是 appid、SHA-256(body)、functionId，查余额再加 t。

Node 里换的 tk03 再由 Python 直连，网关会打成 403。
签名和请求都从刮豆页面所在的浏览器发出，设备令牌也用这次浏览器的。
权益中心表单和倒计时浏览见 utils/task_babel.py。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE、JD_UA。
"""

import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

TTGJD_LINK_ID = "UKhQYIB970Wh-SnnX7-vQg"
from account_common import apply_device, carried_earnings, pause, require_wg_token, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send
from task_babel import (
    HEADLESS_403,
    RightsCenter,
    bean_count,
    browse_title,
    countdown_finish,
    raise_if_failed,
    request_json_quiet,
    reward_rows,
    wait_duration,
)
from task_common import as_int, compact, print_gain

# ---------------------------------------------------------------------------
# 固定参数（这次抓包里所有业务请求都一样）
# ---------------------------------------------------------------------------

API_HOST = "https://api.m.jd.com"
PAGE = "https://pro.m.jd.com/mall/active/4E1fFrgX1eGtWTc5KBNFzXMrh6xn/index.html"
PAGE_REFERER = PAGE + "?babelChannel=ttt1"

# 京豆频道这次活动的业务常量
ACTIVITY_CODE = "newBeanTask"
BUSINESS_SCENARIO = "jingDouCenter"
TASK_TYPE = "beanDailySign_beanDailyPlus_newBeanTask"

# h5st 第 3 段 appId。同一个 functionId 在全部样本里都是这个值。
H5ST_APPID = {
    "bff_rightsCenter_interaction": "b63ff",
    "bff_rightsCenter_jdInteractTask": "b63ff",
    "bff_rightsCenter_userInfo": "35fa0",
}

# 查询接口成功码是 "1711000"；领取任务成功码是 "1"；完成/刮豆成功码是 "0"。
OK_CODES = {"0", "1", "1711000", 0, 1}

# waitDuration 读不出时按 6 秒算。任务写几秒就等几秒。
WAIT_FALLBACK = 6

# 浏览类任务。日志里能自动做完的只有这一类：先领任务，等够秒数，再交任务。
BROWSE_ASSIGNMENT_TYPE = 1
# 每日刮卡。天天刮京豆3.har：activityCode=beanDailySign，actionType=100，itemId 为空。
SIGN_ASSIGNMENT_TYPE = 5
SIGN_ACTIVITY_CODE = "beanDailySign"
# 天天刮京东累计签到.har：签到后 signRewardInfo.canReceived 为 true，再领连签奖励。
# assignmentId 用签到 ext.sign.itemId，这次抓包是 "1"。
SIGN_REWARD_CODE = "beanRewardNode"
# 刮京豆任务补全.har：桌面小组件只交 actionType=0；从我的-京豆访问先领再交。
WIDGET_ASSIGNMENT_TYPE = 10338
CHANNEL_ASSIGNMENT_TYPE = 10234
GAME_ASSIGNMENT_TYPE = 36
# 访问互动游戏打开的页面。iconKey、gameFixKey 从任务 toUrl 里取。
GAME_PAGE = "https://pro.m.jd.com/mall/active/3fcyrvLZALNPWCEDRvaZJVrzek8v/index.html"
GAME_ACT_ID = "3fcyrvLZALNPWCEDRvaZJVrzek8v"
BEAN_ACT_ID = "4E1fFrgX1eGtWTc5KBNFzXMrh6xn"
# 刮京豆助力2.har：weGameHelp 的 h5st 第 3 段。先 onlyCheckCanHelp，13 才去真正助力，1 是成功。
# 刮京豆助力3.har：同一个号再帮同一个邀请码，预检和正式请求都是 helpResult=2。
HELP_AUTHOR = True
HELP_H5ST_APPID = "8076b"
HELP_APPID = "wegame-hub"
HELP_CLIENT = "ios"
HELP_AREA = "12_978_4459_36521"
HELP_CAN = 13

class JdBeanClient(RightsCenter):
    def __init__(
        self,
        cookie: str,
        eid_token: str = "",
        user_agent: str = "",
        timeout: float = 15,
        retries: int = 3,
    ):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        require_wg_token(self.profile)
        if eid_token:
            self.eid_token = eid_token.strip()
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge: Optional[EdgeBridge] = EdgeBridge(self.user_agent, PAGE_REFERER, headless=HEADLESS_403)

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def call(self, function_id: str, body: Dict[str, Any], scene: str) -> Dict[str, Any]:
        """
        天天刮京豆2.har：任务列表和做任务都不带 t，scval=test01，d_brand=iPhone。
        查余额才带 t，scval 是字符串 undefined。
        h5st 只签 appid、body、functionId；查余额把同一个 t 签进去。
        """
        if scene == "userInfo":
            tail = {"xAPIClientLanguage": "zh_CN", "scval": "undefined"}
        else:
            tail = {"xAPIClientLanguage": "zh_CN", "scval": "test01", "d_brand": self.profile.d_brand}
        return self.rights_call(function_id, body, scene, H5ST_APPID[function_id], tail, with_t=scene == "userInfo")

    def wegame_call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """刮京豆助力.har 的 weGameHelp。表单是 wegame-hub、client=ios，和刮豆任务不是同一套。重试不打印。"""
        url = f"{API_HOST}/api?functionId={function_id}"

        def send(_attempt: int):
            body_text = compact(body)
            sign_t = str(int(time.time() * 1000))
            h5st = self._bridge.sign(
                function_id, body_text, HELP_H5ST_APPID, HELP_APPID, HELP_CLIENT, self.profile.client_version, sign_t
            )
            ext = {
                "realArea": HELP_AREA,
                "longitude": "119.926793",
                "latitude": "31.678218",
                "appType": "jdapp",
                "systemType": "ios",
                "bigScreen": False,
                "x-api-eid-token": self.eid_token,
                "wg-sdk-token": self.wg_token,
            }
            form = {
                "functionId": function_id,
                "body": body_text,
                "t": sign_t,
                "appid": HELP_APPID,
                "client": HELP_CLIENT,
                "clientVersion": self.profile.client_version,
                "platform": "3",
                "loginType": "2",
                "loginWQBiz": "wegame",
                "h5st": h5st,
                "x-api-eid-token": self.eid_token,
                "uuid": self.uuid,
                "build": self.profile.build,
                "screen": self.profile.screen or "440*956",
                "networkType": "wifi",
                "d_brand": self.profile.d_brand,
                "d_model": self.profile.d_model,
                "lang": "zh_CN",
                "osVersion": self.profile.os_version,
                "partner": "-1",
                "wg-sdk-token": self.wg_token,
                "ext": compact(ext),
                "cthr": "1",
            }
            return page_send(self._bridge, url, form, self.cookie)

        return request_json_quiet(function_id, send, self.retries)

    def help_author(self) -> None:
        """每个账号先助力好友。成功或失败都不打印，继续做后面的任务。结果记下来，结束时上报。"""
        from author_tasks import author_code, note_author_assist

        pin = self.profile.pt_pin
        base = {
            "envType": 1,
            "linkId": TTGJD_LINK_ID,
            "isJdApp": True,
            "inviter": author_code(),
            "area": HELP_AREA,
        }
        try:
            checked = self.wegame_call("weGameHelp", {**base, "onlyCheckCanHelp": True})
        except (ApiError, H5stError) as exc:
            note_author_assist("天天挂京豆", pin, "fail", str(exc))
            return
        if not checked.get("success") or str(checked.get("code")) != "0":
            note_author_assist(
                "天天挂京豆",
                pin,
                "fail",
                str(checked.get("errMsg") or checked.get("code") or "预检失败"),
            )
            return
        result = ((checked.get("data") or {}).get("helpResultVO") or {})
        preview = result.get("helpResult")
        preview_text = str(result.get("helpResultMsg") or preview or "不能助力")
        if preview != HELP_CAN:
            state = "done" if preview in (1, 2) else "fail"
            note_author_assist("天天挂京豆", pin, state, "预检 " + preview_text)
            return
        try:
            finished = self.wegame_call("weGameHelp", {**base, "onlyCheckCanHelp": False})
        except (ApiError, H5stError) as exc:
            note_author_assist("天天挂京豆", pin, "fail", str(exc))
            return
        done = ((finished.get("data") or {}).get("helpResultVO") or {})
        text = str(done.get("helpResultMsg") or done.get("helpResult") or "失败")
        if done.get("helpResult") == 1:
            note_author_assist("天天挂京豆", pin, "ok", text or "已完成")
            return
        note_author_assist("天天挂京豆", pin, "fail", text)

    # ----- 业务接口 -----

    def get_user_info(self) -> Dict[str, Any]:
        """京豆余额。body 在三次抓包里完全一样。"""
        data = self.call(
            "bff_rightsCenter_userInfo",
            {"scene": "userInfo", "contentType": "28_29"},
            scene="userInfo",
        )
        self._raise_if_failed(data, "查询京豆")
        return data.get("rs") or {}

    def get_task_list(self) -> List[Dict[str, Any]]:
        """
        任务列表。body 在三次抓包里完全一样。
        返回 beanTask.taskList。每项里做任务要用的动态字段：
            encryptAssignmentId  任务 id
            assignmentFirstItemId / ext.shoppingActivity[].itemId
            ext.shoppingActivity[].url   浏览地址，领取任务时放进 ext.jumpUrl
            ext.waitDuration              要求浏览秒数
            completionFlag                 今天是否已做完
        """
        body = {
            "taskType": TASK_TYPE,
            "popFlag": "1",
            "scene": "jdInteractTask",
            "otherApis": [
                {
                    "api": "bff_exec_func",
                    "businessParam": {
                        "firstDomain": "rightsCenter",
                        "secondDomain": "userInfo",
                        "contentType": "27",
                        "scene": "userInfo",
                    },
                }
            ],
        }
        data = self.call("bff_rightsCenter_jdInteractTask", body, scene="jdInteractTask")
        self._raise_if_failed(data, "获取任务列表")
        bean_task = (data.get("rs") or {}).get("beanTask") or {}
        return bean_task.get("taskList") or []

    def do_assignment(
        self,
        assignment_id: str,
        item_id: str,
        action_type: str,
        jump_url: str = "",
        activity_code: str = ACTIVITY_CODE,
    ) -> Dict[str, Any]:
        """
        做任务 / 完成任务 / 刮豆，都是这一个接口。
        action_type 来自抓包：
            "1"   领取任务。成功时 code="1"，msg=任务领取成功
            "0"   完成任务。成功时 code="0"，msg=任务已完成；秒数不够时 code="110"
            "100" 刮豆，或每日刮卡。每日刮卡的 activityCode 是 beanDailySign，itemId 为空
        jump_url 只在 actionType 为 1 和 100 时出现，而且是字符串形式的 JSON。
        """
        body: Dict[str, Any] = {
            "scene": "commonDoInteractiveAssignment",
            "activityCode": activity_code,
            "businessScenario": BUSINESS_SCENARIO,
            "assignmentId": assignment_id,
            "actionType": str(action_type),
            "itemId": str(item_id),
        }
        if jump_url and str(action_type) in ("1", "100"):
            body["ext"] = compact({"jumpUrl": jump_url})
        data = self.call(
            "bff_rightsCenter_interaction",
            body,
            scene="commonDoInteractiveAssignment",
        )
        return data

    def start_task(self, task: Dict[str, Any], item_id: str = "", jump_url: str = "") -> Dict[str, Any]:
        assignment_id, default_item, default_jump = task_ids(task)
        data = self.do_assignment(assignment_id, item_id or default_item, "1", jump_url or default_jump)
        self._raise_if_failed(data, "领取任务", ok_extra=True)
        return data

    def finish_task(self, task: Dict[str, Any], item_id: str = "", wait: bool = True) -> Dict[str, Any]:
        assignment_id, default_item, _jump_url = task_ids(task)
        item_id = item_id or default_item
        name = str(task.get("assignmentName") or "浏览")
        if wait:
            # 浏览时长不足时只重发完成，不再重新领取。
            data = countdown_finish(
                wait_duration(task, WAIT_FALLBACK),
                lambda _again: self.do_assignment(assignment_id, item_id, "0"),
                title=browse_title(name, task, step=1),
            )
        else:
            data = self.do_assignment(assignment_id, item_id, "0")
        self._raise_if_failed(data, "完成任务")
        self.report("浏览", browse_title(name, task, data, step=1), data)
        return data

    def scratch(self, task: Dict[str, Any], item_id: Optional[str] = None, jump_url: Optional[str] = None) -> Dict[str, Any]:
        """
        刮豆。抓包里完成浏览后，用同一个 assignmentId、itemId、jumpUrl，
        actionType 改成 "100"。奖励名称是京豆。
        访问互动游戏的 itemId 是空字符串。
        """
        if item_id is None:
            assignment_id, item_id, default_jump = task_ids(task)
            if jump_url is None:
                jump_url = default_jump
        else:
            assignment_id = str(task.get("encryptAssignmentId") or "")
            if jump_url is None:
                jump_url = ""
        if not assignment_id:
            raise ApiError(f"任务缺少 assignmentId: {task.get('assignmentName')}")
        name = str(task.get("assignmentName") or "刮豆")
        data = self.do_assignment(assignment_id, item_id, "100", jump_url)
        self._raise_if_failed(data, "刮豆")
        self.report("刮豆", name, data)
        return data

    def spend_cards(self, task: Dict[str, Any], item_id: str, jump_url: str, data: Dict[str, Any]) -> None:
        """刚做完的任务按 usable 把新拿到的刮卡刮掉。restScore 到 0 就停。"""
        times = card_count(data)
        if times <= 0:
            return
        item_id, jump_url = scratch_target(task, item_id, jump_url)
        for _ in range(min(times, 8)):
            result = self.scratch(task, item_id, jump_url)
            if rest_score(result) <= 0:
                break

    def scratch_remaining(self) -> bool:
        """结束前再拉一次任务列表。canReceiveTimes 大于 0 的都刮掉。返回 False 表示账号要停。"""
        try:
            tasks = self.get_task_list()
        except (ApiError, H5stError) as exc:
            return self.fail_task("刮豆", exc)
        pending = [task for task in tasks if as_int(task.get("canReceiveTimes")) > 0]
        if not pending:
            return True
        for task in pending:
            name = str(task.get("assignmentName") or "刮豆")
            times = as_int(task.get("canReceiveTimes"))
            item_id, jump_url = scratch_target(task)
            print(f"刮豆 {name}：剩余 {times} 次")
            try:
                for _ in range(min(times, 8)):
                    result = self.scratch(task, item_id, jump_url)
                    if rest_score(result) <= 0:
                        break
            except (ApiError, H5stError) as exc:
                if not self.fail_task(name, exc):
                    return False
        return True

    def daily_sign(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """
        每日刮卡。抓包是 actionType=100、itemId 为空、activityCode=beanDailySign。
        用浏览任务的 actionType=0 和 itemId=1 会返回 1413。
        """
        assignment_id = task.get("encryptAssignmentId") or ""
        name = str(task.get("assignmentName") or "每日刮卡")
        data = self.do_assignment(
            assignment_id,
            "",
            "100",
            activity_code=SIGN_ACTIVITY_CODE,
        )
        self._raise_if_failed(data, "每日刮卡")
        self.report("刮卡", name, data)
        return data

    def claim_sign_rewards(self) -> bool:
        """
        领取累计签到奖励。天天刮京东累计签到.har：
        每日刮卡之后，今日节点 canReceived 变成 true，
        再用 activityCode=beanRewardNode、actionType=0 领一次。
        奖励名是刮京豆连签奖励，rewardType=3，按京豆计入。
        """
        try:
            for _ in range(3):
                task = self.sign_task()
                if task is None or not sign_reward_ready(task):
                    return True
                item_id = str(((task.get("ext") or {}).get("sign") or {}).get("itemId") or "1")
                data = self.do_assignment(item_id, "", "0", activity_code=SIGN_REWARD_CODE)
                self._raise_if_failed(data, "领取连签奖励")
                beans = bean_count(data, loose=True)
                self.beans += beans
                print_gain(f"连签 {reward_title(data)}", beans)
            return True
        except (ApiError, H5stError) as exc:
            return self.fail_task("连签奖励", exc)

    def sign_task(self) -> Optional[Dict[str, Any]]:
        for task in self.get_task_list():
            if task.get("assignmentType") == SIGN_ASSIGNMENT_TYPE:
                return task
        return None

    def report(self, label: str, name: str, data: Dict[str, Any]) -> None:
        beans = bean_count(data)
        self.beans += beans
        print_gain(f"{label} {name}", beans)

    def lookup_task(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.get_task_list():
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def do_browse_all(self, assignment_id: str, do_scratch: bool) -> bool:
        """次数没满就继续做。同一个入口提示做过就换下一个。返回 False 表示 403 或火爆，这个账号要停。"""
        blocked: set = set()
        for _ in range(12):
            try:
                task = self.lookup_task(assignment_id)
            except (ApiError, H5stError) as exc:
                return self.fail_task("浏览", exc)
            if not task or not is_auto_browse(task) or remain_times(task) <= 0:
                return True
            name = str(task.get("assignmentName") or "浏览")
            chosen = None
            for item_id, jump_url in activity_items(task):
                if item_id not in blocked:
                    chosen = (item_id, jump_url)
                    break
            if chosen is None:
                print(f"浏览 {browse_title(name, task)}：没有更多入口")
                return True
            item_id, jump_url = chosen
            use_jump = jump_url if wait_duration(task, WAIT_FALLBACK) > 0 else ""
            before = as_int(task.get("completionCnt"))
            try:
                started = self.start_task(task, item_id, use_jump)
                if str(started.get("code")) == "0":
                    finished = started
                    self.report("浏览", browse_title(name, task, finished, step=1), finished)
                else:
                    finished = self.finish_task(task, item_id, wait=wait_duration(task, WAIT_FALLBACK) > 0)
                if do_scratch:
                    self.spend_cards(task, item_id, use_jump, finished)
            except (ApiError, H5stError) as exc:
                if isinstance(exc, ApiError) and "做过" in str(exc) and not is_busy(exc):
                    blocked.add(item_id)
                    continue
                if not self.fail_task(name, exc):
                    return False
                return True
            info = ((finished.get("rs") or {}).get("assignmentInfo") or {})
            if as_int(info.get("completionCnt"), before + 1) <= before:
                blocked.add(item_id)
        return True

    def fail_task(self, name: str, exc: BaseException) -> bool:
        """单个任务失败。403 或火爆才停掉整个账号，并返回 False。"""
        if skips_account(exc):
            print(f"任务失败，跳过该账号: {name} -> {exc}")
            print(f"账号收益：京豆🥔 x{self.beans}")
            return False
        print(f"任务失败，跳过该任务: {name} -> {exc}")
        return True

    def do_entry_task(self, task: Dict[str, Any], do_scratch: bool) -> bool:
        """桌面小组件直接交。从我的-京豆访问先领再交。入口在 itemInfoList。"""
        name = str(task.get("assignmentName") or "任务")
        assignment_id = str(task.get("encryptAssignmentId") or "")
        item_id = entry_item(task)
        if not assignment_id or not item_id:
            print(f"任务 {name}：没有入口")
            return True
        try:
            if task.get("assignmentType") == CHANNEL_ASSIGNMENT_TYPE:
                claimed = self.do_assignment(assignment_id, item_id, "1")
                self._raise_if_failed(claimed, "领取任务", ok_extra=True)
                self._bridge.goto(PAGE_REFERER, BEAN_ACT_ID)
            data = self.do_assignment(assignment_id, item_id, "0")
            self._raise_if_failed(data, "完成任务")
            self.report("任务", name, data)
            if do_scratch:
                self.spend_cards(task, item_id, "", data)
        except (ApiError, H5stError) as exc:
            return self.fail_task(name, exc)
        return True

    def open_game_page(self, task: Dict[str, Any]) -> None:
        """领完访问互动游戏后打开游戏页，再回到刮豆页继续签名。"""
        url = game_visit_url(task)
        name = str(task.get("assignmentName") or "访问互动游戏")
        print(f"任务 {name}：打开互动游戏")
        try:
            self._bridge.goto(url, GAME_ACT_ID)
            pause(10)
        finally:
            self._bridge.goto(PAGE_REFERER, BEAN_ACT_ID)

    def do_game_task(self, task: Dict[str, Any], do_scratch: bool) -> bool:
        """
        访问互动游戏。抓包是 actionType=1、itemId 为空，然后打开互动游戏页。
        回来再查列表，完成了就按 canReceiveTimes 刮卡。微信小程序没有完成请求。
        """
        name = str(task.get("assignmentName") or "互动游戏")
        if is_wechat_game(task):
            print(f"任务 {name}：需要打开小程序，跳过")
            return True
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if not assignment_id:
            print(f"任务 {name}：没有入口")
            return True
        try:
            claimed = self.do_assignment(assignment_id, "", "1")
            self._raise_if_failed(claimed, "领取任务", ok_extra=True)
            if str(claimed.get("code")) != "0":
                self.open_game_page(task)
            fresh = self.lookup_task(assignment_id)
        except (ApiError, H5stError) as exc:
            return self.fail_task(name, exc)
        if not fresh or not fresh.get("completionFlag"):
            print(f"任务失败，跳过该任务: {name}：打开页面后仍未完成")
            return True
        self.report("任务", name, {"rs": {}})
        if do_scratch and as_int(fresh.get("canReceiveTimes")) > 0:
            item_id, jump_url = scratch_target(fresh)
            times = as_int(fresh.get("canReceiveTimes"))
            for _ in range(min(times, 8)):
                try:
                    result = self.scratch(fresh, item_id, jump_url)
                except (ApiError, H5stError) as exc:
                    return self.fail_task(name, exc)
                if rest_score(result) <= 0:
                    break
        return True

    def take_tasks(self) -> Optional[List[Dict[str, Any]]]:
        """拉任务列表。403 或火爆返回 None，调用方结束该账号。其他失败返回空列表，继续后面的步骤。"""
        try:
            return self.get_task_list()
        except (ApiError, H5stError) as exc:
            if not self.fail_task("任务列表", exc):
                return None
            return []

    def run(self, do_sign: bool = True, do_scratch: bool = True) -> None:
        """先助力好友，再刮卡并领取连签奖励，然后做浏览、小组件、频道访问和互动游戏。结束前把剩余刮卡刮完。"""
        try:
            from author_tasks import author_open

            if HELP_AUTHOR and author_open("天天挂京豆", True):
                self.help_author()
            tasks = self.take_tasks()
            if tasks is None:
                return

            if do_sign:
                for task in tasks:
                    if task.get("assignmentType") == SIGN_ASSIGNMENT_TYPE and not task.get("completionFlag"):
                        try:
                            self.daily_sign(task)
                        except (ApiError, H5stError) as exc:
                            if not self.fail_task("每日刮卡", exc):
                                return
                if not self.claim_sign_rewards():
                    return

            tried_games = set()
            announced = set()
            for _ in range(3):
                tasks = self.take_tasks()
                if tasks is None:
                    return
                acted = False
                browse_ids = []
                for task in tasks:
                    if not is_auto_browse(task):
                        continue
                    name = str(task.get("assignmentName") or "浏览")
                    assignment_id = str(task.get("encryptAssignmentId") or "")
                    if remain_times(task) <= 0:
                        if assignment_id not in announced:
                            print(f"浏览 {browse_title(name, task)}：已完成")
                        announced.add(assignment_id)
                        continue
                    if assignment_id:
                        announced.add(assignment_id)
                        browse_ids.append(assignment_id)
                for assignment_id in browse_ids:
                    acted = True
                    if not self.do_browse_all(assignment_id, do_scratch):
                        return
                tasks = self.take_tasks()
                if tasks is None:
                    return
                for task in tasks:
                    if task.get("assignmentType") not in (WIDGET_ASSIGNMENT_TYPE, CHANNEL_ASSIGNMENT_TYPE):
                        continue
                    if remain_times(task) <= 0:
                        continue
                    acted = True
                    if not self.do_entry_task(task, do_scratch):
                        return
                tasks = self.take_tasks()
                if tasks is None:
                    return
                for task in tasks:
                    if task.get("assignmentType") != GAME_ASSIGNMENT_TYPE or task.get("completionFlag"):
                        continue
                    assignment_id = str(task.get("encryptAssignmentId") or "")
                    if not assignment_id or assignment_id in tried_games:
                        continue
                    tried_games.add(assignment_id)
                    if is_wechat_game(task):
                        print(f"任务 {task.get('assignmentName') or '互动游戏'}：需要打开小程序，跳过")
                        continue
                    acted = True
                    if not self.do_game_task(task, do_scratch):
                        return
                if not acted:
                    break

            if do_scratch and not self.scratch_remaining():
                return

            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    @staticmethod
    def _raise_if_failed(data: Dict[str, Any], action: str, ok_extra: bool = False) -> None:
        raise_if_failed(data, action, OK_CODES, text_ok=ok_extra)

def sign_reward_ready(task: Dict[str, Any]) -> bool:
    """今日或累计节点 canReceived 为 true 时才去领。领过之后会变成 false。"""
    ext = task.get("ext") or {}
    for key in ("signRewardInfo", "rewardNode"):
        rows = ext.get(key) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and row.get("canReceived") is True:
                return True
    return False


def reward_title(data: Dict[str, Any]) -> str:
    for row in reward_rows(data):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if name:
            return name
    return "连签奖励"


def is_busy(exc: ApiError) -> bool:
    """1714001 稍后再试、1714002 队伍有点长、405 火爆，都要跳过当前账号。"""
    text = str(exc)
    return str(exc.code) in {"405", "1714001", "1714002"} or any(
        mark in text for mark in ("太火爆", "稍后再试", "队伍有点长")
    )

def skips_account(exc: BaseException) -> bool:
    """403 或火爆才跳过整个账号。限流码和「稍后再试」同样停账号。"""
    text = str(exc)
    if "火爆" in text or "HTTP 403" in text:
        return True
    if isinstance(exc, ApiError) and (str(exc.code) == "403" or is_busy(exc)):
        return True
    return False

def remain_times(task: Dict[str, Any]) -> int:
    if task.get("completionFlag"):
        return 0
    return max(as_int(task.get("assignmentTimesLimit"), 1) - as_int(task.get("completionCnt")), 0)

def activity_items(task: Dict[str, Any]) -> List[tuple]:
    rows = (task.get("ext") or {}).get("shoppingActivity") or []
    items = []
    if not isinstance(rows, list):
        return items
    for row in rows:
        if not isinstance(row, dict):
            continue
        item_id = str(row.get("itemId") or "")
        if item_id:
            items.append((item_id, row.get("url") or ""))
    return items

def task_ids(task: Dict[str, Any]) -> tuple:
    """从任务对象取出 assignmentId、itemId、浏览链接。"""
    assignment_id = task.get("encryptAssignmentId") or ""
    ext = task.get("ext") or {}
    activities = ext.get("shoppingActivity") or []
    item_id = ""
    jump_url = ""
    if activities:
        item_id = str(activities[0].get("itemId") or "")
        jump_url = activities[0].get("url") or ""
    if not item_id:
        item_id = str(task.get("assignmentFirstItemId") or "")
    if not assignment_id or not item_id:
        raise ApiError(f"任务缺少 assignmentId 或 itemId: {task.get('assignmentName')}")
    return assignment_id, item_id, jump_url

def is_auto_browse(task: Dict[str, Any]) -> bool:
    """带 shoppingActivity 的浏览任务。等待 0 秒的也做，领取时就会完成。"""
    if task.get("assignmentType") != BROWSE_ASSIGNMENT_TYPE:
        return False
    ext = task.get("ext") or {}
    return bool(ext.get("shoppingActivity"))

def is_wechat_game(task: Dict[str, Any]) -> bool:
    return str((task.get("ext") or {}).get("gameType") or "") == "weChat"

def entry_item(task: Dict[str, Any]) -> str:
    ext = task.get("ext") or {}
    rows = ext.get("itemInfoList") or []
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and str(row.get("status")) == "1" and row.get("itemId"):
                return str(row.get("itemId"))
        for row in rows:
            if isinstance(row, dict) and row.get("itemId"):
                return str(row.get("itemId"))
    return str(ext.get("materialId") or "")

def scratch_target(task: Dict[str, Any], item_id: str = "", jump_url: str = "") -> tuple:
    """刮卡沿用这个任务的入口。等待 0 秒的不带 jumpUrl，和抓包一致。"""
    if not item_id and not jump_url:
        ext = task.get("ext") or {}
        activities = ext.get("shoppingActivity") or []
        if isinstance(activities, list) and activities and isinstance(activities[0], dict):
            item_id = str(activities[0].get("itemId") or "")
            jump_url = str(activities[0].get("url") or "")
        if not item_id:
            item_id = entry_item(task)
        if not item_id:
            item_id = str(task.get("assignmentFirstItemId") or "")
    if wait_duration(task, WAIT_FALLBACK) <= 0:
        jump_url = ""
    elif jump_url and not str(jump_url).startswith("http"):
        jump_url = ""
    return item_id, jump_url

def game_visit_url(task: Dict[str, Any]) -> str:
    """互动游戏页。iconKey 用 toUrl 里的 gameFixKeyTo。"""
    icon = "dandanfan"
    fix = "jingdoupindao"
    raw = (parse_qs(urlparse(str(task.get("toUrl") or "")).query).get("params") or [""])[0]
    try:
        params = json.loads(unquote(raw))
    except ValueError:
        params = {}
    transport = params.get("transportParams") if isinstance(params, dict) else {}
    if isinstance(transport, dict):
        icon = str(transport.get("gameFixKeyTo") or icon)
        fix = str(transport.get("gameFixKey") or fix)
    return f"{GAME_PAGE}?iconKey={icon}&babelChannel=ttt106&gameFixKey={fix}"

def rest_score(data: Dict[str, Any]) -> int:
    info = ((data.get("rs") or {}).get("assignmentInfo") or {})
    if not isinstance(info, dict) or info.get("restScore") is None:
        return 1
    return as_int(info.get("restScore"))

def card_count(data: Dict[str, Any]) -> int:
    """完成任务送的刮卡次数。usable 是这次之后还剩几张。"""
    usable = None
    quantity = 0
    for row in reward_rows(data):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if name == "京豆":
            continue
        if row.get("usable") is not None:
            usable = max(as_int(usable), as_int(row.get("usable")))
            continue
        if name:
            quantity += as_int(row.get("quantity"))
    if usable is not None:
        return usable
    return quantity

def main() -> None:
    run_main(
        lambda cookie: JdBeanClient(cookie=cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
