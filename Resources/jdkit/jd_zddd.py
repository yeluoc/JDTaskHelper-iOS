# -*- coding: utf-8 -*-
'''
new Env('种豆得豆');
48 6,10 * * * jd_zddd.py
版本：20261202
'''
"""
种豆得豆：首页进入、礼包签到、每日签到、浏览任务，最后把收获值气泡收掉。
6:48 和 10:48 各跑一次。10:48 这轮领上期瓜分京豆。

数据来自 Fiddler 抓包 种豆得豆任务.har、种豆助力.har（2026-11-12）、种豆得豆浏览签到.har（2026-11-15）、
种豆得豆瓜分京豆.har（2026-11-16）。业务请求都在 api.m.jd.com。

1. 首页、气泡、收取、助力、瓜分  plantBeanIndex、plantBeanBubbleInfo、cultureBean、plantHelpShare、receivedBean  见 utils/task_plant.py
   上期 awardState 为 5 才领。6 是已经领过。成功时 data.awardBean 是京豆数量。
2. 首页进入   apReportTaskPreInfo   POST /api?functionId  appid=activities_platform  h5st 固定为 null
3. 礼包签到   weGameHome / weGameLottery                  appid=wegame-hub           见 utils/task_wegame.py
   currentStatus=1 直接领奖。currentStatus=0 且 beforeTaskVo 是 BROWSE_RTB 时，先 apStartTaskTime 浏览，
   等 timeLimitPeriod 秒后 apDoLimitTimeTask，再领奖。
4. 任务       apTaskList、apsDoTask、apStartTaskTime、apDoLimitTimeTask             见 utils/task_ap.py

助力走 plantHelpShare。助力码是首页 jwordIndexShareInfo 分享链接上的 shareUuid，请求字段 invitePin。页面分享链接上的 inviter 和它是同一个码。jwordShareInfo 上的 plantUuid 不是这次助力用的码。
好友的助力码由服务器下发。第一个号助力好友，再按 PLANT_ASSIST_PRIORITY、PLANT_ASSIST_CODE。PLANT_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。
后面的号只按这两个变量。PLANT_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 17 次。
邀请码按 pt_pin 写在 cache/plant_invite.json，已有的不覆盖。不助力自己。

任务奖励是收获值，完成后变成首页上的气泡，要再用 cultureBean 收一次才进成长值。
只有礼包签到直接给京豆。收获值另外累计，只算 cultureBean 收进成长值的气泡数量，显示为 🟢。
任务完成时返回的收获值只打印，不重复累计。
任务只做抓包里出现过完成请求的两类：每日签到、带会场地址的 BROWSE_CHANNEL（计时和不计时）。
下单、邀请、跳外部 App、小游戏、商品推荐只打印后跳过。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from proxy_pool import ProxyError, pool
from account_common import (
    NoAccounts,
    LOGIN_HOT,
    account_session,
    check_login,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, H5stError
from task_common import as_int, titled
from task_farm import assist_limit, assist_priority, load_invite_cache, note_invite_code, warn_missing_priority
from task_plant import PAGE, PlantClient, harvest_line
from task_plus import message_of
from task_wegame import SIGN_PENDING, wegame_call
import task_ap

LINK_ID = "4HcenxuZM4XiHesOb1HG4g"
# 首页进入按这个频道记。
HOME_CHANNEL = "ttt24"

FORM_APPID = {
    "apReportTaskPreInfo": "activities_platform",
    **task_ap.FORM_APPID,
}
TASK_SIGN = "CONSECUTIVE_SIGN_IN"
TASK_BROWSE = "BROWSE_CHANNEL"
# 礼包签到按钮是「浏览页面」时，任务在 weGameHome.signMainVo.beforeTaskVo，不在任务列表里。
TASK_BROWSE_SIGN = "BROWSE_RTB"
TASK_HOME = "FIXED_CHANNEL_DRAINAGE"
# 任务列表分两段：0 是全部，6 是首页露出的几条。
TASK_QUERIES = (0, 6)
BROWSE_WAIT_SECONDS = 5
# 种豆助力.har 分享链接 FEMLIB 里的邀请任务。invitePin 才是每个号自己的助力码。
HELP_ITEM = "S5KkcRh4d91OCJROhwfIDcA"
HELP_ASSIGNMENT = "4aza4ZXp34G4bGwdS89wZKoRg9o"
INVITE_CACHE = os.path.join("cache", "plant_invite.json")
DEFAULT_ASSIST_TIMES = 17
CHINA = timezone(timedelta(hours=8))
# 瓜分京豆周一上午 10 点开领。
SPLIT_AT = (10, 0)

# 这次运行里每个助力码已经被助力成功的次数。
_assisted: Dict[str, int] = {}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "")


def assignment_id(task: Dict[str, Any]) -> str:
    return str((task.get("pipeExt") or {}).get("assignmentId") or "")


def browse_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """会场地址和会场编号都在 taskItemList 里，缺一个就做不了。"""
    for item in task.get("taskItemList") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("itemId") or "")
        if url.startswith("http") and (item.get("pipeExt") or {}).get("itemId"):
            return item
    return None


def times_limit() -> int:
    return assist_limit("PLANT_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def direct_codes() -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 inviter，避免链接里的 & 被拆开。"""
    raw = os.environ.get("PLANT_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"(?:inviter|invitePin)=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and not re.search(r"(?:inviter|invitePin)=", text, re.I):
            add(text)
    return codes


def invite_from_index(data: Dict[str, Any]) -> str:
    """首页 jwordIndexShareInfo 分享链接上的 shareUuid。助力请求里叫 invitePin。
    jwordShareInfo 上的 plantUuid 不是这次助力用的码。"""
    info = data.get("jwordIndexShareInfo")
    if not isinstance(info, dict):
        return ""
    matched = re.search(
        r"(?:shareUuid|inviter|invitePin)=([^&#]+)",
        str(info.get("shareUrl") or ""),
        re.I,
    )
    if not matched:
        return ""
    return unquote(matched.group(1))


def remember_invite(pin: str, code: str) -> str:
    return note_invite_code(INVITE_CACHE, pin, code)


def assist_targets(pin: str, help_owner: bool) -> List[Tuple[str, str]]:
    """好友、优先号、直接指定的码。被助力次数到上限的码不排进去。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        own = cache.get(pin, "")
        if not code or code in seen or (own and code == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("好友", author_code())
    for priority in assist_priority("PLANT_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


def china_now() -> datetime:
    return datetime.now(CHINA)


def split_due(moment: Optional[datetime] = None) -> bool:
    """周一 10:00 及以后，没领到就说明已经领过。"""
    moment = moment or china_now()
    hour, minute = SPLIT_AT
    return moment.weekday() == 0 and (moment.hour, moment.minute) >= (hour, minute)


def harvest_of(data: Dict[str, Any]) -> int:
    """任务完成返回里的收获值。"""
    total = 0
    for row in (data.get("data") or {}).get("awardInfo") or []:
        if isinstance(row, dict) and str(row.get("awardId") or "") == "HARVEST_VALUE":
            total += as_int(row.get("factAwardNum"))
    return total


def is_timed(task: Dict[str, Any]) -> bool:
    return task.get("timeLimitSwitch") in (1, "1", 2, "2")


class PlantBeanClient(PlantClient):
    FORM_APPID = FORM_APPID

    def remember_code(self) -> None:
        code = invite_from_index(self.last_index)
        if not remember_invite(self.profile.pt_pin, code) and not code:
            print("没有获取到助力码")

    def assist_one(self, invite_pin: str) -> Tuple[str, str]:
        """返回 ok、full、self、done、fail 和接口说明。"""
        body = {
            "taskId": "-9999",
            "invitePin": invite_pin,
            "itemId": HELP_ITEM,
            "assignmentId": HELP_ASSIGNMENT,
            "monitor_refer": "uploadInteractiveAssignment",
        }
        data = self.plant("plantHelpShare", body)
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        message = str(inner.get("errMsg") or data.get("errorMessage") or message_of(data) or "")
        if str(data.get("code")) == "0" and inner.get("code") in (0, "0"):
            return "ok", message or "已完成"
        if any(word in message for word in ("已满", "足够", "上限")):
            return "full", message
        if "自己" in message:
            return "self", message
        if any(word in message for word in ("已助力", "已经助力", "助力过")):
            return "done", message
        return "fail", message or str(data.get("code") or "失败")

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if assist_full(code):
                continue
            try:
                status, message = self.assist_one(code)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                if label == "好友":
                    from author_tasks import note_author_assist

                    note_author_assist("种豆得豆", self.profile.pt_pin, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                print(f"助力 {label}：已完成")
                if label == "好友":
                    from author_tasks import note_author_assist

                    note_author_assist("种豆得豆", self.profile.pt_pin, "ok", "已完成")
                continue
            if status == "full":
                note_assist_full(code)
            if status == "self":
                remember_invite(self.profile.pt_pin, code)
            print(f"助力 {label}：{message or '失败'}")
            if label == "好友":
                from author_tasks import note_author_assist

                note_author_assist("种豆得豆", self.profile.pt_pin, status, message or "失败")

    def enter_from_home(self) -> None:
        """抓包里第一次上报返回任务，回到页面后再报一次才记上。"""
        body = {"babelChannel": HOME_CHANNEL, "linkId": LINK_ID}
        for _ in range(2):
            data = self.call("apReportTaskPreInfo", body)
            task_ap.ensure_ok(data, "首页进入")
            if not (data.get("data") or {}).get("taskList"):
                return
            pause(3)

    def gift_home(self, body: Dict[str, Any]) -> Dict[str, Any]:
        home = wegame_call(self._bridge, self, self.retries, PAGE, "weGameHome", body)
        sign = (home.get("data") or {}).get("signMainVo") or {}
        return sign if isinstance(sign, dict) else {}

    def browse_sign_item(self, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for item in task.get("taskItemList") or []:
            if isinstance(item, dict) and item.get("itemId"):
                return item
        return None

    def do_browse_sign(self, task: Dict[str, Any]) -> int:
        """礼包签到前的限时浏览。返回这次浏览给的收获值。"""
        item = self.browse_sign_item(task)
        if not item:
            raise ApiError("签到浏览失败: 没有浏览商品")
        pipe = task.get("pipeExt") or {}
        item_pipe = item.get("pipeExt") or {}
        ext = {"taskType": str(task.get("taskType") or TASK_BROWSE_SIGN)}
        if pipe.get("encryptProjectId"):
            ext["encryptProjectId"] = str(pipe.get("encryptProjectId"))
        ext["assignmentId"] = str(pipe.get("assignmentId") or "")
        ext["itemId"] = str(item_pipe.get("itemId") or "")
        body = {
            "linkId": LINK_ID,
            "taskId": task.get("id"),
            "itemType": str(item.get("itemType") or "1"),
            "itemId": str(item.get("itemId")),
            "channel": task_ap.CHANNEL,
            "pipeExt": ext,
        }
        task_ap.start_task(self.call, body)
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS) + 1
        return harvest_of(task_ap.finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS))

    def draw_gift(self, body: Dict[str, Any]) -> None:
        data = wegame_call(
            self._bridge,
            self,
            self.retries,
            PAGE,
            "weGameLottery",
            {**body, "status": 1, "markStr": ""},
        )
        if not data.get("success"):
            print(f"签到 礼包：{message_of(data) or '失败'}")
            return
        award = (data.get("data") or {}).get("awardVo") or {}
        name = str(award.get("awardName") or "")
        if name == "HARVEST_VALUE":
            print(harvest_line("签到 礼包", as_int(award.get("awardGivenNumber"))))
            return
        if name != "BEAN":
            print(f"签到 礼包：{award.get('awardTitle') or '已完成'}")
            return
        beans = as_int(award.get("awardGivenNumber"))
        self.beans += beans
        print(f"签到 礼包：京豆🥔 x{beans}" if beans else "签到 礼包：已完成")

    def gift_sign(self) -> None:
        body = {"envType": 1, "linkId": LINK_ID, "appType": 1}
        sign = self.gift_home(body)
        status = as_int(sign.get("currentStatus"), -1)
        task = sign.get("beforeTaskVo")
        if (
            status != SIGN_PENDING
            and isinstance(task, dict)
            and str(task.get("taskType") or "") == TASK_BROWSE_SIGN
            and not task.get("taskFinished")
        ):
            amount = self.do_browse_sign(task)
            print(harvest_line(titled("签到", task_name(task)), amount))
            sign = self.gift_home(body)
            status = as_int(sign.get("currentStatus"), -1)
        if status != SIGN_PENDING:
            # 0 且没有浏览任务，是还没从首页进入，页面按钮上写着要做什么。
            text = str(sign.get("buttonText") or "") if status == 0 else ""
            print(f"签到 礼包：{text or '已完成'}")
            return
        self.draw_gift(body)

    def task_list(self) -> List[Dict[str, Any]]:
        tasks: List[Dict[str, Any]] = []
        seen = set()
        for query in TASK_QUERIES:
            body = {"linkId": LINK_ID, "queryType": query, "channel": task_ap.CHANNEL, "area": task_ap.AREA}
            data = self.call("apTaskList", body)
            task_ap.ensure_ok(data, "获取任务列表")
            for task in data.get("data") or []:
                if not isinstance(task, dict):
                    continue
                key = assignment_id(task) or task_name(task)
                if key in seen:
                    continue
                seen.add(key)
                tasks.append(task)
        return tasks

    def do_sign(self, task: Dict[str, Any]) -> int:
        body = {
            "taskType": TASK_SIGN,
            "taskId": task.get("id"),
            "channel": task_ap.CHANNEL,
            "checkVersion": True,
            "linkId": LINK_ID,
            "pipeExt": task.get("pipeExt") or {},
        }
        data = self.call("apsDoTask", body)
        task_ap.ensure_ok(data, "签到")
        return harvest_of(data)

    def do_browse(self, task: Dict[str, Any], item: Dict[str, Any]) -> int:
        """返回这次任务给的收获值。"""
        url = str(item.get("itemId"))
        pipe = {
            "taskType": TASK_BROWSE,
            "assignmentId": assignment_id(task),
            "itemId": str((item.get("pipeExt") or {}).get("itemId")),
        }
        insert = bool(item.get("taskInsert"))
        if not is_timed(task):
            body = {
                "taskType": TASK_BROWSE,
                "taskId": task.get("id"),
                "channel": task_ap.CHANNEL,
                "checkVersion": True,
                "linkId": LINK_ID,
                "pipeExt": pipe,
                "taskInsert": insert,
                "itemId": url,
            }
            data = self.call("apsDoTask", body)
            task_ap.ensure_ok(data, "完成任务")
            return harvest_of(data)
        body = {
            "linkId": LINK_ID,
            "taskId": task.get("id"),
            "itemId": url,
            "taskInsert": insert,
            "pipeExt": pipe,
            "channel": task_ap.CHANNEL,
        }
        task_ap.start_task(self.call, body)
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS) + 1
        return harvest_of(task_ap.finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS))

    def do_tasks(self) -> bool:
        """做一个失败就停。调用方跳过该账号，不再做后面的任务。"""
        for task in self.task_list():
            kind = str(task.get("taskType") or "")
            name = task_name(task)
            if kind == TASK_HOME:
                state = "已完成" if task.get("taskFinished") else "没有记上"
                print(f"进入 {name}：{state}")
                continue
            if kind == TASK_SIGN:
                title = titled("签到", name)
            elif kind == TASK_BROWSE and browse_item(task):
                title = titled("浏览", name)
            else:
                if not task.get("taskFinished"):
                    print(f"跳过 {name}")
                continue
            if task.get("taskFinished"):
                print(f"{title}：已完成")
                continue
            try:
                if kind == TASK_SIGN:
                    amount = self.do_sign(task)
                else:
                    amount = self.do_browse(task, browse_item(task))
            except (ApiError, H5stError) as exc:
                print(f"任务失败，跳过该账号: {title} -> {exc}")
                return False
            print(harvest_line(title, amount))
        return True

    def run(self, pairs: Optional[List[Tuple[str, str]]] = None) -> None:
        try:
            current = self.current_round()
            round_id = str(current.get("roundId") or "")
            print(f"{current.get('dateDesc') or '本期'} 成长值：{current.get('growth') or 0}")
            self.receive_beans(split_due())
            self.remember_code()
            self.assist_many(pairs or [])
            try:
                self.enter_from_home()
                self.gift_sign()
                if not self.do_tasks():
                    return
            except (ApiError, H5stError) as exc:
                print(f"任务失败，跳过该账号: {exc}")
                return
            growth = self.collect(round_id)
            print(f"成长值：{growth or current.get('growth') or 0}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：收获值🟢 x{self.harvest}")
            save_script_earnings(self.cookie, self.beans, harvest=self.harvest)
            self.close()


def main() -> None:
    notify(
        "第一个号助力好友",
        "环境变量 PLANT_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 17 次。",
        "环境变量 PLANT_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。第一个号先助力好友，再按这个名单。",
        "环境变量 PLANT_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 inviter 的分享链接。排在优先 pin 之后。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    warn_missing_priority(assist_priority("PLANT_ASSIST_PRIORITY"), INVITE_CACHE)
    failed: List[str] = []
    total = len(accounts)
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        from author_tasks import author_open

        pairs = assist_targets(name, author_open("种豆得豆", index == 1))
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if pairs:
            shown = "、".join(label for label, _code in pairs)
            print(f"助力顺序：{shown}（每个助力码最多被助力{times_limit()}次）")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed.append(name)
            continue
        with account_session(profile):
            signed_in = check_login(cookie, index, name)
            if signed_in is LOGIN_HOT:
                continue
            if not signed_in:
                failed.append(name)
                continue
            ok = run_account(
                name,
                lambda cookie=cookie, pairs=pairs: PlantBeanClient(cookie).run(pairs),
                retry_reason="准备重试该账号",
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed.append(name)
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {len(failed)}/{total}")
    if failed:
        raise ApiError(f"{len(failed)}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
