# -*- coding: utf-8 -*-
'''
new Env('JOY游记');
36 15 * * * jd_joyyj.py
版本：20261128
'''
"""
JOY 游记：签到领京豆，做任务领京豆和晶石。

数据来自 Fiddler 抓包 JOY游记.har（2026-11-17）、JOY游记任务.har（2026-11-28）。业务请求都在 api.m.jd.com。
京豆签到从零散小豆移来，仍走 utils/task_wegame.py。

1. 进入     apReportTaskPreInfo          appid=activities_platform  h5st 固定为 null
   签到页带 envType。首页访问带 onlyReport 和 babelChannel。
2. 京豆签到  weGameHome / weGameLottery   appid=wegame-hub           见 utils/task_wegame.py
   currentStatus=1 才签。这次抓包是 0，按钮写着「去逛逛热卖商品」，
   signMainVo.beforeTaskVo 是 BROWSE_RTB。先按种豆礼包的方式浏览，linkId 用签到这个。
   这次抓包没有交上这次浏览，也没有 weGameLottery。
3. 晶石签到  apsDoTask                    taskType=CONSECUTIVE_SIGN_IN
   奖励在 awardInfo，awardId=INTEGRAL。这次是 5 个晶石。
4. 浏览      apTaskList、apStartTaskTime、apDoLimitTimeTask
   见 utils/task_ap.py。做 BROWSE_RTB，以及 timeLimitSwitch 为 1 或 2 的 BROWSE_CHANNEL。
   商品号仍按原来的写法带 itemType 领取。没有商品号、itemId 是会场链接时再按链接领取。
   BROWSE_CHANNEL 的链接另带 taskInsert，不带 itemType。
   看 timeLimitPeriod 秒。这次「逛一逛精选活动」「逛逛限时活动」各 5 次，
   「看免费短剧赚现金」1 次，每次 25 晶石，倒计时 10 秒。
5. 首页访问  apTaskDrawAward              canDrawAwardNum 大于 0 才领
   channel 用任务上的频道。这次是 10 个京豆。
6. 小组件    apReportTaskPreInfo          babelChannel 用任务上的 ttt7
   先打开带这个频道的活动页。任务 linkId 带 onlyReport，签到 linkId 带 envType。
   上报前未完成、上报后完成，按任务上的晶石数打印。这次是 100 个晶石，返回里没有数量。
7. 天降福利  interact_act_invoke          appid=suprise_task  h5st appId=49e55
   表单在 h5st 前带 xAPIScval2=lx。loadAct 有浏览任务才做。
   开始和完成的 linkId 是福利自己的，也带 lx 和 actFlowCode。做完再 drawPrize。
   这次每次 1 个京豆。浏览项的 itemId 是会场链接，标题是「浏览页面得福利」。没有任务就跳过。
8. 其他活动  sendMarkInfo                 appid=activities_platform  h5st appId=6f2b6
   taskType=JOIN_OTHER_ACT。body 带 businessId=1 和任务上的 itemId。这次是「点击查收AI虚拟宠物」。

下单、订阅只打印后跳过。
晶石只打印，不写入收益记录。只累计京豆。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional

from account_common import (
    apply_device,
    carried_earnings,
    carried_extra,
    keep_extra,
    run_entry,
    run_main,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_common import as_int, titled
from task_plus import message_of
from task_wegame import SIGN_PENDING, wegame_call, wegame_sign
import task_ap

PAGE_ID = "3VeB2YCUT4XLVJKWM3W5wXMA7JXG"
PAGE = f"https://pro.m.jd.com/mall/active/{PAGE_ID}/index.html"
PAGE_URL = PAGE + "?babelChannel=ttt1"
CHANNEL = "ttt1"
# 京豆签到和任务列表不是同一个 linkId。天降福利又是另一个。
SIGN_LINK = "inunNxmIFaBl4Ex4Z3e90w"
TASK_LINK = "GDxb-wCSmkQ0oP80d2J9pw"
SURPRISE_LINK = "scp32gzb8n5pl76d4r2ak"
TASK_SIGN = "CONSECUTIVE_SIGN_IN"
TASK_RTB = "BROWSE_RTB"
TASK_CHANNEL = "BROWSE_CHANNEL"
TASK_JOIN = "JOIN_OTHER_ACT"
TASK_HOME = "FIXED_CHANNEL_DRAINAGE"
TASK_WIDGET = "ADD_WIDGET"
AWARD_BEAN = "BEAN"
AWARD_STONE = "INTEGRAL"
PRIZE_BEAN = 3
BROWSE_WAIT_SECONDS = 10
MAX_TASK_ROUNDS = 40
LINGXIAO_SCVAL = "lx"

FORM_APPID = {
    "apReportTaskPreInfo": "activities_platform",
    "interact_act_invoke": "suprise_task",
    "sendMarkInfo": "activities_platform",
    **task_ap.FORM_APPID,
}
H5ST_APPID = {
    "interact_act_invoke": "49e55",
    "sendMarkInfo": "6f2b6",
    **task_ap.H5ST_APPID,
}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务")


def task_key(task: Dict[str, Any]) -> str:
    pipe = task.get("pipeExt") or {}
    return str(pipe.get("assignmentId") or task.get("id") or task_name(task))


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("taskLimitTimes"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def timed(task: Dict[str, Any]) -> bool:
    return task.get("timeLimitSwitch") in (1, "1", 2, "2")


def sku_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """先取商品号，沿用原来的领取。没有商品号时再用会场链接。"""
    link = None
    for item in task.get("taskItemList") or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("itemId") or "").strip()
        if not item_id:
            continue
        if not item_id.startswith("http"):
            return item
        if link is None:
            link = item
    return link


def pipe_ext(task: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    pipe = task.get("pipeExt") or {}
    item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
    ext = {
        "taskType": str(task.get("taskType") or ""),
        "assignmentId": str(pipe.get("assignmentId") or ""),
        "itemId": str(item_pipe.get("itemId") or ""),
    }
    project = pipe.get("encryptProjectId")
    if project:
        ext["encryptProjectId"] = str(project)
    return ext


def browse_title(task: Dict[str, Any], times: Optional[int] = None) -> str:
    name = task_name(task)
    limit = task_limit(task)
    current = as_int(task.get("taskDoTimes")) if times is None else times
    if limit > 1:
        return f"浏览 {name}({current}/{limit})"
    return titled("浏览", name)


def hot(exc: BaseException) -> bool:
    return "火爆" in str(exc)


class JoyClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.stones = as_int(carried_extra("stones", 0))
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, PAGE_URL, headless="接口会被判定为 403"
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
                task_ap.compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                t,
            )
        else:
            h5st = "null"
        form = task_ap.ap_form(self, function_id, body, t, appid, h5st, PAGE)
        surprise = function_id == "interact_act_invoke" or body.get("linkId") == SURPRISE_LINK
        if not surprise:
            return form
        ordered: Dict[str, str] = {}
        for key, value in form.items():
            if key == "h5st":
                ordered["xAPIScval2"] = LINGXIAO_SCVAL
            ordered[key] = value
        return ordered

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """活动组件的结果包在 data 里，带自己的 code。拆出来再交给任务库判断。"""
        data = task_ap.page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"https://api.m.jd.com/api?functionId={function_id}",
            lambda: self._form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
        )
        inner = data.get("data")
        if isinstance(inner, dict) and "code" in inner:
            return inner
        return data

    def note_awards(self, rows: Any, title: str) -> None:
        beans = 0
        stones = 0
        parts: List[str] = []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                code = str(row.get("awardId") or row.get("awardName") or "")
                label = str(row.get("awardTitle") or "")
                amount = as_int(row.get("factAwardNum") or row.get("awardGivenNumber"))
                if code == AWARD_BEAN or label == "京豆" or "京豆" in label:
                    beans += amount
                    parts.append(f"京豆🥔 x{amount}" if amount else "京豆")
                    continue
                if code == AWARD_STONE or label == "晶石":
                    stones += amount
                    parts.append(f"晶石 x{amount}" if amount else "晶石")
                    continue
                name = label or code or "奖励"
                parts.append(f"{name} x{amount}" if amount else name)
        self.beans += beans
        self.stones += stones
        print(f"{title}：{'、'.join(parts) or '已完成'}")

    def report_rows(self, rows: tuple, name: str) -> None:
        for body in rows:
            try:
                data = self.call("apReportTaskPreInfo", body)
            except (ApiError, H5stError) as exc:
                if hot(exc):
                    raise
                print(f"{name}：{exc}")
                continue
            if data.get("code") not in task_ap.OK_CODES:
                print(f"{name}：{message_of(data) or data.get('code') or '失败'}")

    def report(self) -> None:
        self.report_rows(
            (
                {"envType": 1, "linkId": SIGN_LINK, "babelChannel": CHANNEL},
                {"linkId": TASK_LINK, "babelChannel": CHANNEL, "onlyReport": True},
            ),
            "进入活动",
        )

    def widget_stones(self, task: Dict[str, Any]) -> int:
        total = 0
        for row in task.get("configBaseList") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("awardName") or "")
            label = str(row.get("interactiveAwardName") or row.get("awardTitle") or "")
            if code == AWARD_STONE or label == "晶石":
                total += as_int(row.get("awardGivenNumber"))
        return total

    def do_widget(self, task: Dict[str, Any]) -> None:
        """从桌面小组件打开。完成请求是带 ttt7 的进入上报，返回里没有晶石数量。"""
        channel = str((task.get("pipeExt") or {}).get("itemId") or "")
        title = "访问 桌面小组件"
        if not channel:
            print(f"跳过 {task_name(task)}")
            return
        self._bridge.goto(f"{PAGE}?babelChannel={channel}", PAGE_ID)
        try:
            self.report_rows(
                (
                    {"linkId": TASK_LINK, "babelChannel": channel, "onlyReport": True},
                    {"envType": 1, "linkId": SIGN_LINK, "babelChannel": channel},
                ),
                title,
            )
        finally:
            self._bridge.goto(PAGE_URL, PAGE_ID)
        done = False
        for row in self.task_list():
            if task_key(row) == task_key(task):
                done = task_done(row)
                break
        if not done:
            print(f"{title}：没有记上")
            return
        amount = self.widget_stones(task)
        self.stones += amount
        print(f"{title}：晶石 x{amount}" if amount else f"{title}：已完成")

    def unlock_sign(self) -> None:
        """还不能签、按钮是浏览时，先把 beforeTaskVo 做掉。"""
        body = {
            "envType": 1,
            "linkId": SIGN_LINK,
            "babelChannel": CHANNEL,
            "customEntranceFlag": 1,
        }
        home = wegame_call(self._bridge, self, self.retries, PAGE, "weGameHome", body)
        if home.get("code") not in task_ap.OK_CODES and not home.get("success"):
            print(f"签到查询：{message_of(home) or home.get('code') or '失败'}")
            return
        sign = (home.get("data") or {}).get("signMainVo") or {}
        if not isinstance(sign, dict) or as_int(sign.get("currentStatus"), -1) != 0:
            return
        task = sign.get("beforeTaskVo")
        if (
            not isinstance(task, dict)
            or str(task.get("taskType") or "") != TASK_RTB
            or task.get("taskFinished")
        ):
            return
        self.do_browse(task, SIGN_LINK, False, titled("浏览", task_name(task)))

    def sign(self) -> None:
        try:
            self.unlock_sign()
        except (ApiError, H5stError) as exc:
            if hot(exc):
                raise
            print(f"签到浏览：{exc}")
        self.beans += wegame_sign(
            self._bridge, self, self.retries, PAGE_URL, PAGE_ID, SIGN_LINK, CHANNEL, "JOY游记"
        )

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "apTaskList",
            {
                "linkId": TASK_LINK,
                "queryType": 0,
                "channel": task_ap.CHANNEL,
                "area": task_ap.AREA,
            },
        )
        task_ap.ensure_ok(data, "获取任务列表")
        rows = data.get("data") or []
        if not isinstance(rows, list):
            raise ApiError(f"任务列表格式异常: {rows!r}")
        return [row for row in rows if isinstance(row, dict)]

    def do_browse(self, task: Dict[str, Any], link: str, flow: bool, title: str) -> bool:
        item = sku_item(task)
        if item is None:
            print(f"跳过 {task_name(task)}")
            return False
        item_id = str(item.get("itemId") or "")
        body: Dict[str, Any] = {
            "linkId": link,
            "taskId": task.get("id"),
            "itemId": item_id,
            "channel": task_ap.CHANNEL,
            "pipeExt": pipe_ext(task, item),
        }
        if not item_id.startswith("http"):
            body["itemType"] = str(item.get("itemType") or "1")
        elif str(task.get("taskType") or "") == TASK_CHANNEL:
            body["taskInsert"] = bool(item.get("taskInsert"))
        elif item.get("itemType") not in (None, ""):
            body["itemType"] = str(item.get("itemType"))
        if flow:
            body["actFlowCode"] = "apStartTaskTime"
        task_ap.start_task(self.call, body)
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS) + 1
        data = task_ap.finish_task(
            self.call,
            link,
            wait,
            BROWSE_WAIT_SECONDS,
            flow_code=flow,
            no_timing=True,
        )
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        self.note_awards(inner.get("awardInfo"), title)
        return True

    def do_crystal_sign(self, task: Dict[str, Any]) -> None:
        pipe = task.get("pipeExt") or {}
        ext: Dict[str, Any] = {
            "taskType": TASK_SIGN,
            "assignmentId": str(pipe.get("assignmentId") or ""),
        }
        if pipe.get("itemId") not in (None, ""):
            ext["itemId"] = str(pipe.get("itemId"))
        data = self.call(
            "apsDoTask",
            {
                "taskType": TASK_SIGN,
                "taskId": task.get("id"),
                "channel": task_ap.CHANNEL,
                "checkVersion": True,
                "linkId": TASK_LINK,
                "pipeExt": ext,
            },
        )
        task_ap.ensure_ok(data, "签到")
        inner = data.get("data") if isinstance(data.get("data"), dict) else {}
        self.note_awards(inner.get("awardInfo"), titled("签到", task_name(task)))

    def claim_home(self, task: Dict[str, Any]) -> None:
        pipe = task.get("pipeExt") or {}
        channel = str(pipe.get("itemId") or CHANNEL)
        data = self.call(
            "apTaskDrawAward",
            {
                "envType": 1,
                "linkId": TASK_LINK,
                "taskType": TASK_HOME,
                "taskId": task.get("id"),
                "channel": channel,
                "checkVersion": True,
                "pipeExt": {
                    "itemId": channel,
                    "taskType": TASK_HOME,
                    "assignmentId": str(pipe.get("assignmentId") or ""),
                },
            },
        )
        task_ap.ensure_ok(data, "领取奖励")
        self.note_awards(data.get("data"), titled("领取", task_name(task)))

    def do_join(self, task: Dict[str, Any]) -> None:
        """点进其他活动。sendMarkInfo 用任务上的 itemId，成功后任务列表里才算完成。"""
        pipe = task.get("pipeExt") or {}
        item = sku_item(task) or {}
        item_id = str(pipe.get("itemId") or item.get("itemId") or "")
        name = task_name(task)
        title = titled("点击", name)
        if not item_id:
            print(f"跳过 {name}")
            return
        data = self.call(
            "sendMarkInfo",
            {
                "businessId": 1,
                "taskId": task.get("id"),
                "linkId": TASK_LINK,
                "pipeExt": {
                    "itemId": item_id,
                    "taskType": TASK_JOIN,
                    "assignmentId": str(pipe.get("assignmentId") or ""),
                },
            },
        )
        task_ap.ensure_ok(data, title)
        done = False
        for row in self.task_list():
            if task_key(row) == task_key(task):
                done = task_done(row)
                break
        if not done:
            print(f"{title}：没有记上")
            return
        self.note_awards(task.get("configBaseList"), title)

    def do_tasks(self) -> None:
        tried: Dict[str, int] = {}
        noted = set()
        claimed = set()
        for _ in range(MAX_TASK_ROUNDS):
            chosen: Optional[Dict[str, Any]] = None
            for task in self.task_list():
                key = task_key(task)
                kind = str(task.get("taskType") or "")
                name = task_name(task)
                if kind == TASK_WIDGET:
                    if key in noted:
                        continue
                    noted.add(key)
                    if task_done(task):
                        print("访问 桌面小组件：已完成")
                        continue
                    try:
                        self.do_widget(task)
                    except (ApiError, H5stError) as exc:
                        if hot(exc):
                            raise
                        print(f"访问 桌面小组件：{exc}")
                    continue
                if kind == TASK_HOME:
                    if as_int(task.get("canDrawAwardNum")) > 0 and key not in claimed:
                        try:
                            self.claim_home(task)
                        except (ApiError, H5stError) as exc:
                            if hot(exc):
                                raise
                            print(f"领取 {name}：{exc}")
                        claimed.add(key)
                        noted.add(key)
                    elif key not in noted:
                        state = "已完成" if task.get("taskFinished") else "没有记上"
                        print(f"进入 {name}：{state}")
                        noted.add(key)
                    continue
                if kind == TASK_JOIN:
                    if key in noted:
                        continue
                    noted.add(key)
                    if task_done(task):
                        print(f"{titled('点击', name)}：已完成")
                        continue
                    try:
                        self.do_join(task)
                    except (ApiError, H5stError) as exc:
                        if hot(exc):
                            raise
                        print(f"{titled('点击', name)}：{exc}")
                    continue
                browse = kind in (TASK_RTB, TASK_CHANNEL)
                if (kind != TASK_SIGN and not browse) or (browse and not timed(task)):
                    if key not in noted and not task.get("taskFinished"):
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
                if task_done(task):
                    if key not in noted:
                        title = titled("签到", name) if kind == TASK_SIGN else browse_title(task)
                        print(f"{title}：已完成")
                        noted.add(key)
                    continue
                if tried.get(key, 0) >= task_limit(task):
                    print(f"跳过 {name}")
                    noted.add(key)
                    continue
                chosen = task
                break
            if chosen is None:
                return
            key = task_key(chosen)
            kind = str(chosen.get("taskType") or "")
            tried[key] = tried.get(key, 0) + 1
            try:
                if kind == TASK_SIGN:
                    self.do_crystal_sign(chosen)
                else:
                    title = browse_title(chosen, as_int(chosen.get("taskDoTimes")) + 1)
                    if not self.do_browse(chosen, TASK_LINK, False, title):
                        noted.add(key)
            except (ApiError, H5stError) as exc:
                if hot(exc):
                    raise
                print(f"{task_name(chosen)}：{exc}")
                noted.add(key)

    def draw_surprise(self) -> None:
        data = self.call(
            "interact_act_invoke",
            {"envType": 1, "linkId": SURPRISE_LINK, "actFlowCode": "drawPrize"},
        )
        task_ap.ensure_ok(data, "领取天降福利")
        prize = data.get("data") if isinstance(data.get("data"), dict) else {}
        if not prize or prize.get("sendResult") is False:
            print(f"领取 天降福利：{prize.get('prizeDesc') or message_of(data) or '失败'}")
            return
        amount = as_int(prize.get("amount"))
        name = str(prize.get("prizeConfigName") or prize.get("prizeDesc") or "")
        if as_int(prize.get("prizeType")) == PRIZE_BEAN or "京豆" in name:
            self.beans += amount
            print(f"领取 天降福利：京豆🥔 x{amount}" if amount else "领取 天降福利：已完成")
            return
        print(f"领取 天降福利：{name or '已完成'}")

    def surprise(self) -> None:
        try:
            self.call(
                "interact_act_invoke",
                {"envType": 1, "linkId": SURPRISE_LINK, "actFlowCode": "getStatic"},
            )
        except (ApiError, H5stError) as exc:
            if hot(exc):
                raise
            print(f"天降福利：{exc}")
        for index in range(MAX_TASK_ROUNDS):
            try:
                data = self.call(
                    "interact_act_invoke",
                    {"envType": 1, "linkId": SURPRISE_LINK, "actFlowCode": "loadAct"},
                )
                task_ap.ensure_ok(data, "天降福利")
            except (ApiError, H5stError) as exc:
                if hot(exc):
                    raise
                print(f"天降福利：{exc}")
                return
            info = data.get("data") if isinstance(data.get("data"), dict) else {}
            task = info.get("taskDetail") if isinstance(info, dict) else None
            if not isinstance(task, dict) or task_done(task) or str(task.get("taskType") or "") != TASK_RTB:
                if index == 0:
                    print("天降福利：已完成")
                return
            title = browse_title(task, as_int(task.get("taskDoTimes")) + 1)
            try:
                if not self.do_browse(task, SURPRISE_LINK, True, title):
                    return
                self.draw_surprise()
            except (ApiError, H5stError) as exc:
                if hot(exc):
                    raise
                print(f"天降福利：{exc}")
                return

    def run(self) -> None:
        try:
            try:
                self.report()
                self.sign()
                self.do_tasks()
                self.surprise()
            except (ApiError, H5stError) as exc:
                if hot(exc):
                    raise
                print(f"任务失败，跳过该账号: {exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：晶石 x{self.stones}")
            save_script_earnings(self.cookie, self.beans)
            keep_extra("stones", self.stones)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: JoyClient(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
