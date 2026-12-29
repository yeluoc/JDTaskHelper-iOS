# -*- coding: utf-8 -*-
'''
new Env('测评乐园');
36 9 * * * jd_cply.py
版本：20261124
'''
"""
测评乐园：浏览测评换抽奖次数，再把次数抽完。

数据来自 Fiddler 抓包 评测乐园.har（2026-11-24）。业务请求都在 api.m.jd.com。

1. 首页       weGameHome            appid=wegame-hub           h5st appId=101aa
2. 任务列表   apTaskList            appid=activities_platform  h5st 固定为 null
3. 会场明细   apTaskDetail          appid=activities_platform  h5st 固定为 null
4. 领取浏览   apStartTaskTime       appid=activity_platform_se h5st appId=acb1e
5. 完成浏览   apDoLimitTimeTask     appid=activities_platform  h5st appId=ebecc
   这次都是 BROWSE_CHANNEL，timeLimitSwitch=1，等 timeLimitPeriod 秒。这次是 10 秒。
   会场地址在明细里。完成奖励是抽奖次数，不计入京豆。
6. 抽奖       weGameLottery         appid=wegame-hub           h5st appId=730a6
   次数在首页 assetVo.prizeNumVo.leftPrizeNum。奖品在 awardResultVO。只累计京豆。

下单、分享和这次没有完成请求的类型只打印后跳过。单个任务失败继续下一个。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_common import as_int, compact, float_int, money_text, print_gain, red_amount, titled
import task_ap

PAGE = "https://pro.m.jd.com/mall/active/2rTarwbMs2GUA6fQTo6ZSqqUumPv/index.html"
LINK_ID = "VdgojVj7_xX246iynlznwA"
API_HOST = "https://api.m.jd.com"
BROWSE_WAIT_SECONDS = 10
MAX_LOTTERY = 20
PRIZE_BEAN = 3
TASK_BROWSE = "BROWSE_CHANNEL"

FORM_APPID = {
    "weGameHome": "wegame-hub",
    "weGameLottery": "wegame-hub",
    **task_ap.FORM_APPID,
}
H5ST_APPID = {
    "weGameHome": "101aa",
    "weGameLottery": "730a6",
    **task_ap.H5ST_APPID,
}
# 首页和抽奖的抓包没有 loginType。带上之后网关会 403。
NO_LOGIN_FIELDS = {"weGameHome", "weGameLottery"}
# 任务列表和明细的表单在 cthr 前多这几项。
LIST_FIELDS = {"apTaskList", "apTaskDetail"}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务")


def task_key(task: Dict[str, Any]) -> str:
    pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
    return str(pipe.get("assignmentId") or task.get("id") or task_name(task))


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    limit = max(as_int(task.get("taskLimitTimes"), 1), 1)
    return as_int(task.get("taskDoTimes")) >= limit


def is_timed_browse(task: Dict[str, Any]) -> bool:
    if str(task.get("taskType") or "") != TASK_BROWSE:
        return False
    pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
    return task.get("timeLimitSwitch") in (1, "1", 2, "2") or pipe.get("timeLimitSwitch") in (1, "1", 2, "2")


def left_prize_num(data: Dict[str, Any]) -> int:
    raw = ((data.get("assetVo") or {}).get("prizeNumVo") or {}).get("leftPrizeNum")
    return max(as_int(raw), 0)


def award_of(data: Dict[str, Any]) -> Tuple[int, int]:
    """完成结果里的京豆和抽奖次数。只认 awardId。"""
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = payload.get("awardInfo") or []
    beans = 0
    chances = 0
    if not isinstance(rows, list):
        return beans, chances
    for row in rows:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("awardId") or "")
        amount = float_int(row.get("factAwardNum"))
        if kind == "BEAN":
            beans += amount
        elif kind == "CHANCE_NUM":
            chances += amount
    return beans, chances


def print_award(title: str, beans: int, chances: int) -> None:
    if beans:
        print_gain(title, beans)
        return
    if chances:
        print(f"{title}：抽奖次数 x{chances}")
        return
    print(f"{title}：已完成")


class ParkClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.red = carried_earnings()[1]
        self._bridge: Optional[EdgeBridge] = EdgeBridge(self.user_agent, PAGE, headless=None)

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        stamp = str(int(time.time() * 1000))
        appid = FORM_APPID[function_id]
        if function_id in H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                stamp,
            )
        else:
            h5st = "null"
        form = task_ap.ap_form(self, function_id, body, stamp, appid, h5st, PAGE, login=False)
        if function_id not in NO_LOGIN_FIELDS:
            form["loginType"] = "2"
            form["loginWQBiz"] = "wegame"
        if function_id not in LIST_FIELDS:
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

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return task_ap.page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"{API_HOST}/api?functionId={function_id}",
            lambda: self._form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
        )

    def home(self) -> Dict[str, Any]:
        data = self.call("weGameHome", {"linkId": LINK_ID, "inviter": ""})
        task_ap.ensure_ok(data, "查询测评乐园")
        info = data.get("data")
        return info if isinstance(info, dict) else {}

    def task_list(self) -> List[Dict[str, Any]]:
        return [row for row in task_ap.get_task_list(self.call, LINK_ID) if isinstance(row, dict)]

    def task_pipe(self, task: Dict[str, Any], material_id: str = "") -> Dict[str, Any]:
        pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        switch = pipe.get("timeLimitSwitch")
        if switch is None:
            switch = task.get("timeLimitSwitch")
        ext = {
            "taskType": pipe.get("taskType") or task.get("taskType") or "",
            "timeLimitSwitch": switch,
            "assignmentId": pipe.get("assignmentId") or "",
        }
        if material_id:
            ext["itemId"] = material_id
        return ext

    def browse_item(self, task: Dict[str, Any]) -> Tuple[str, str]:
        """返回会场地址和明细里的物料编号。"""
        data = self.call(
            "apTaskDetail",
            {
                "taskType": task.get("taskType"),
                "taskId": task.get("id"),
                "channel": task_ap.CHANNEL,
                "checkVersion": True,
                "linkId": LINK_ID,
                "pipeExt": self.task_pipe(task),
            },
        )
        task_ap.ensure_ok(data, "获取会场")
        items = (data.get("data") or {}).get("taskItemList") or []
        if not isinstance(items, list):
            return "", ""
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("itemId") or "").strip()
            if not item_id:
                continue
            material = ""
            item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
            if item_pipe.get("itemId") not in (None, ""):
                material = str(item_pipe.get("itemId"))
            return item_id, material
        return "", ""

    def do_browse(self, task: Dict[str, Any]) -> Dict[str, Any]:
        item_id, material = self.browse_item(task)
        if not item_id:
            raise ApiError(f"没有可浏览的会场: {task_name(task)}")
        task_ap.start_task(
            self.call,
            {
                "linkId": LINK_ID,
                "taskId": task.get("id"),
                "itemId": item_id,
                "taskInsert": False,
                "pipeExt": self.task_pipe(task, material),
                "channel": task_ap.CHANNEL,
            },
        )
        wait = as_int(task.get("timeLimitPeriod")) or BROWSE_WAIT_SECONDS
        return task_ap.finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS)

    def do_tasks(self) -> None:
        noted = set()
        stalled = set()
        for _ in range(20):
            chosen: Optional[Dict[str, Any]] = None
            title = ""
            for task in self.task_list():
                key = task_key(task)
                name = task_name(task)
                title = titled("浏览", name)
                if not is_timed_browse(task):
                    if key not in noted and not task_done(task):
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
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
            try:
                data = self.do_browse(chosen)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，继续下一个: {title} -> {exc}")
                stalled.add(key)
                continue
            beans, chances = award_of(data)
            self.beans += beans
            print_award(title, beans, chances)
            noted.add(key)

    def clear_timer(self) -> None:
        """进页面时会查一次正在计时的浏览。没有就不管。"""
        data = self.call("apDoLimitTimeTask", {"linkId": LINK_ID})
        code = str(data.get("code"))
        if code == task_ap.CODE_NO_TIMING:
            return
        if not task_ap.is_ok(data):
            print(f"完成浏览：{data.get('errMsg') or data.get('code') or '失败'}")
            return
        beans, chances = award_of(data)
        self.beans += beans
        print_award("浏览", beans, chances)

    def draw_once(self) -> Optional[int]:
        data = self.call("weGameLottery", {"linkId": LINK_ID})
        if not task_ap.is_ok(data):
            print(f"抽奖：{data.get('errMsg') or data.get('msg') or data.get('code') or '失败'}")
            return None
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        award = payload.get("awardResultVO") if isinstance(payload.get("awardResultVO"), dict) else {}
        name = str(award.get("prizeConfigName") or "")
        desc = str(award.get("prizeDesc") or award.get("codeDesc") or "")
        text = name or desc
        amount = float_int(award.get("amount"))
        if as_int(award.get("prizeType")) == PRIZE_BEAN or "京豆" in text:
            matched = re.search(r"(\d+)", text)
            got = amount or (int(matched.group(1)) if matched else 0)
            self.beans += got
            print_gain("抽奖", got)
        elif "红包" in text:
            self.red += red_amount(text, award.get("amount"))
            print(f"抽奖：{text}")
        elif text:
            print(f"抽奖：{text}")
        else:
            print("抽奖：已完成")
        return left_prize_num(payload)

    def draw_all(self, info: Dict[str, Any]) -> None:
        left = left_prize_num(info)
        print(f"抽奖次数：{left}")
        for _ in range(MAX_LOTTERY):
            if left <= 0:
                return
            try:
                now = self.draw_once()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"抽奖：{exc}")
                return
            if now is None or now >= left:
                return
            left = now

    def run(self) -> None:
        try:
            self.home()
            try:
                self.clear_timer()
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
    run_main(
        lambda cookie: ParkClient(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="有无水自测",
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
