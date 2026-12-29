# -*- coding: utf-8 -*-
'''
new Env('东东农场转盘');
40 14 * * * jd_nczp.py
版本：20261115
'''
"""
东东农场转盘脚本。

数据来自 Fiddler 抓包 东东农场转盘.har（2026-10-28）。
只覆盖这次日志里实际出现的业务接口：

1. 剩余次数   weGameHome                         appid=wegame-hub           h5st appId=101aa
2. 任务列表   apTaskList                         appid=activities_platform  抓包里 h5st 固定为 null
3. 领取浏览   apStartTaskTime                    appid=activity_platform_se h5st appId=acb1e
4. 完成浏览   apDoLimitTimeTask                  appid=activities_platform  h5st appId=ebecc
5. 抽奖       weGameLottery                      appid=wegame-hub           h5st appId=730a6

自动做三类任务：
限时浏览会场（浏览会场、店铺、搜索、外部浏览、推荐，timeLimitSwitch 为 1 或 2；
会场地址不在列表里时先 apTaskDetail）、
限时浏览商品（BROWSE_PRODUCT，先 apTaskDetail 再领取）、
直播会场（BROWSE_CHANNEL 且 timeLimitSwitch=0，直接 apsDoTask）。
下单、分享、小组件这次没有完成请求，只打印后跳过。
单个任务失败会继续下一个。完成接口返回 2024（任务正在计时）时再等一轮后重试一次。
任务接口 2～4 见 utils/task_ap.py。

环境变量与晒家大赛.py 相同：JD_COOKIE、JD_UA。
首页和抽奖的 h5st 必须由转盘页面里的浏览器签出。Node 模拟的 tk03 会被网关 HTTP 403。
JD_EID_TOKEN 不再使用，设备令牌跟这次打开的浏览器走。
青龙需要 node、chromium、xvfb，和东东农场相同。
"""

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_common import compact
import task_ap

API_HOST = "https://api.m.jd.com"
PAGE = "https://pro.m.jd.com/mall/active/3RGwW369dRh1NqubovrqZsicb2u8/index.html"

# 转盘活动 id。首页、任务、抽奖的 body 都是这个 linkId。
LINK_ID = "8XzFabpT2Ihtpg4nPoAXeA"

# 同一个 functionId 在全部样本里 appid 和 h5st 第 3 段都不变。
FORM_APPID = {
    "weGameHome": "wegame-hub",
    "weGameLottery": "wegame-hub",
    **task_ap.FORM_APPID,
}
# 不在这里的接口不签 h5st：任务列表和明细这次抓包里 h5st 就是字符串 null。
H5ST_APPID = {
    "weGameHome": "101aa",
    "weGameLottery": "730a6",
    **task_ap.H5ST_APPID,
}

OK_CODES = {"0", 0}

BROWSE_WAIT_SECONDS = 15
MAX_LOTTERY = 20

# 首页和抽奖的抓包没有 loginType。带上之后网关会 403。
NO_LOGIN_FIELDS = {"weGameHome", "weGameLottery"}

def encode_item_id(value: str) -> str:
    """与页面 encodeURIComponent 一致。"""
    return quote(value, safe="-_.!~*'()")

class FarmWheelClient:
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        # Node 里换的 tk03 会被 weGameHome 打成 HTTP 403，签名和请求都在转盘页面里。
        self._bridge: Optional[EdgeBridge] = EdgeBridge(self.user_agent, PAGE, headless=None)
        self.retries = max(1, retries)
        self.prizes: List[Dict[str, Any]] = []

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
        form = task_ap.ap_form(self, function_id, body, t, appid, h5st, PAGE, login=False)
        if function_id not in NO_LOGIN_FIELDS:
            form["loginType"] = "2"
            form["loginWQBiz"] = "wegame"
        return form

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

    def get_home(self) -> Dict[str, Any]:
        data = self.call("weGameHome", {"linkId": LINK_ID, "inviter": ""})
        task_ap.ensure_ok(data, "查询转盘")
        return data.get("data") or {}

    def task_pipe(self, task: Dict[str, Any]) -> Dict[str, Any]:
        pipe = task.get("pipeExt") or {}
        return {
            "taskType": pipe.get("taskType") or task.get("taskType") or "",
            "timeLimitSwitch": limit_switch(task),
            "assignmentId": pipe.get("assignmentId") or "",
        }

    def get_product_item(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """浏览商品的商品 id 不在任务列表里，要先查 apTaskDetail。"""
        body = {
            "taskType": "BROWSE_PRODUCT",
            "taskId": task.get("id"),
            "channel": 4,
            "checkVersion": True,
            "linkId": LINK_ID,
            "pipeExt": self.task_pipe(task),
        }
        data = self.call("apTaskDetail", body)
        task_ap.ensure_ok(data, "获取商品")
        items = (data.get("data") or {}).get("taskItemList") or []
        for item in items:
            if isinstance(item, dict) and item.get("itemId"):
                return item
        raise ApiError(f"没有可浏览的商品: {task.get('taskShowTitle')}")

    def get_browse_item(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """会场地址不在任务列表里，点进去会先查 apTaskDetail。"""
        pipe = task.get("pipeExt")
        if not isinstance(pipe, dict):
            pipe = self.task_pipe(task)
        body = {
            "taskType": task.get("taskType"),
            "taskId": task.get("id"),
            "channel": 4,
            "checkVersion": True,
            "linkId": LINK_ID,
            "pipeExt": pipe,
        }
        data = self.call("apTaskDetail", body)
        task_ap.ensure_ok(data, "获取会场")
        items = (data.get("data") or {}).get("taskItemList") or []
        for item in items:
            if isinstance(item, dict) and item.get("itemId"):
                return item
        raise ApiError(f"没有可浏览的会场: {task.get('taskShowTitle')}")

    def start_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        url = task_url(task)
        if url:
            body = {
                "linkId": LINK_ID,
                "taskId": task.get("id"),
                "itemId": url,
                "channel": 4,
                "pipeExt": self.task_pipe(task),
            }
            return task_ap.start_task(self.call, body)
        item = self.get_browse_item(task)
        item_id = str(item.get("itemId"))
        pipe = self.task_pipe(task)
        extra = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
        for key in ("taskType", "timeLimitSwitch", "assignmentId"):
            if extra.get(key) not in (None, ""):
                pipe[key] = extra[key]
        # 页面把明细里的地址 encodeURIComponent 后再交给 startTaskTime。
        # 带网址的任务用原文就能领，这里两种都试，成功的那种留下。
        encoded = encode_item_id(item_id)
        candidates = [item_id]
        if encoded != item_id:
            candidates.append(encoded)
        last = None
        for candidate in candidates:
            body = {
                "linkId": LINK_ID,
                "taskId": task.get("id"),
                "itemId": candidate,
                "channel": 4,
                "pipeExt": pipe,
            }
            last = self.call("apStartTaskTime", body)
            if task_ap.is_ok(last):
                return last
        code = (last or {}).get("code")
        msg = (last or {}).get("errMsg") or (last or {}).get("msg") or "未知错误"
        shown = item_id if len(item_id) <= 180 else item_id[:180] + "..."
        raise ApiError(f"领取任务失败: code={code} msg={msg} itemId={shown}")

    def start_product(self, task: Dict[str, Any]) -> Dict[str, Any]:
        item = self.get_product_item(task)
        item_id = str(item.get("itemId"))
        pipe = self.task_pipe(task)
        pipe["itemId"] = item_id
        body = {
            "linkId": LINK_ID,
            "taskId": task.get("id"),
            "itemId": item_id,
            "taskInsert": bool(item.get("taskInsert")),
            "pipeExt": pipe,
            "channel": 4,
        }
        return task_ap.start_task(self.call, body)

    def do_live(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """直播会场不计时，直接 apsDoTask，不再走 apDoLimitTimeTask。"""
        body = {
            "taskType": "BROWSE_CHANNEL",
            "taskId": task.get("id"),
            "channel": 4,
            "checkVersion": True,
            "linkId": LINK_ID,
            "pipeExt": self.task_pipe(task),
            "itemId": task.get("taskSourceUrl") or "",
        }
        data = self.call("apsDoTask", body)
        task_ap.ensure_ok(data, "完成直播")
        return data

    def finish_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        wait = max(wait_seconds(task), BROWSE_WAIT_SECONDS)
        return task_ap.finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS)

    def lottery_once(self) -> Optional[int]:
        """抽一次。返回剩余次数；失败时返回 None，由调用方停止继续抽。"""
        print("抽奖")
        data = self.call("weGameLottery", {"linkId": LINK_ID})
        if data.get("code") not in OK_CODES or data.get("success") is False:
            msg = data.get("errMsg") or data.get("msg") or "未知错误"
            print(f"抽奖停止: code={data.get('code')} msg={msg}")
            return None
        award = (data.get("data") or {}).get("awardResultVO") or {}
        if award:
            prize = prize_view(award)
            self.prizes.append(prize)
            print(f"抽中: {format_prize(prize)}")
        else:
            print("本次没有奖品明细")
        return left_prize_num(data.get("data") or {})

    def drain_lottery(self, left: int) -> None:
        left = max(int(left or 0), 0)
        for _ in range(MAX_LOTTERY):
            if left <= 0:
                return
            print(f"剩余抽奖次数: {left}")
            new_left = self.lottery_once()
            if new_left is None:
                return
            if new_left >= left:
                print("剩余次数没有减少，停止抽奖")
                return
            left = new_left

    def run(self) -> None:
        try:
            self._run()
        finally:
            print_prize_summary(self.prizes)
            beans, red, water = prize_earnings(self.prizes)
            carried_beans, carried_red, carried_water, _ = carried_earnings()
            beans += carried_beans
            red += carried_red
            water += carried_water
            if water:
                print(f"账号收益：水滴💧 x{water}")
            save_script_earnings(self.cookie, beans, red, water=water)
            self.close()

    def _run(self) -> None:
        home = self.get_home()
        left = left_prize_num(home)
        print(f"当前剩余抽奖次数: {left}")
        self.drain_lottery(left)

        tasks = task_ap.get_task_list(self.call, LINK_ID)
        for task in tasks:
            if task.get("taskFinished"):
                print(f"已完成，跳过: {task.get('taskShowTitle') or task.get('taskTitle')}")
                continue
            kind = task_kind(task)
            if kind is None:
                title = task.get("taskShowTitle") or task.get("taskTitle")
                print(f"跳过: {title} {task.get('taskType')}")
                print(skip_fields(task))
                continue
            try:
                if kind == "live":
                    self.do_live(task)
                elif kind == "product":
                    self.start_product(task)
                    self.finish_task(task)
                else:
                    self.start_task(task)
                    self.finish_task(task)
            except ApiError as exc:
                print(f"任务失败，继续下一个: {task.get('taskShowTitle')} -> {exc}")
                continue
            self.drain_lottery(1)

def prize_view(award: Dict[str, Any]) -> Dict[str, Any]:
    """京豆用土豆，水滴用水滴。数量优先用接口的 amount。"""
    text = str(
        award.get("prizeDesc")
        or award.get("codeDesc")
        or award.get("prizeConfigName")
        or "未知奖品"
    )
    amount = award.get("amount")
    try:
        amount_num = int(float(amount))
    except (TypeError, ValueError):
        matched = re.search(r"(\d+)", text)
        amount_num = int(matched.group(1)) if matched else 0
    if "水滴" in text:
        kind, icon = "water", "💧"
    elif "京豆" in text:
        kind, icon = "bean", "🥔"
    else:
        kind, icon = "other", ""
    return {"kind": kind, "icon": icon, "text": text, "amount": amount_num}

def format_prize(prize: Dict[str, Any]) -> str:
    icon = prize.get("icon") or ""
    text = prize.get("text") or ""
    if icon:
        return f"{icon}{text}"
    return text

def prize_earnings(prizes: List[Dict[str, Any]]) -> Tuple[int, float, int]:
    """转盘奖品里记京豆个数、红包金额和水滴克数。"""
    beans = 0
    red = 0.0
    water = 0
    for item in prizes:
        text = str(item.get("text") or "")
        try:
            amount = float(item.get("amount") or 0)
        except (TypeError, ValueError):
            amount = 0.0
        if item.get("kind") == "water" or "水滴" in text:
            water += int(amount)
            continue
        if item.get("kind") == "bean" or "京豆" in text:
            beans += int(amount)
            continue
        if "红包" not in text:
            continue
        matched = re.search(r"(\d+(?:\.\d+)?)\s*元", text)
        red += float(matched.group(1)) if matched else amount
    return beans, red, water


def print_prize_summary(prizes: List[Dict[str, Any]]) -> None:
    print("本号奖品统计:")
    if not prizes:
        print("  无")
        return
    water = [item for item in prizes if item.get("kind") == "water"]
    beans = [item for item in prizes if item.get("kind") == "bean"]
    others = [item for item in prizes if item.get("kind") == "other"]
    if water:
        total = sum(int(item.get("amount") or 0) for item in water)
        print(f"  💧水滴 {total}g（{len(water)}次）")
    if beans:
        total = sum(int(item.get("amount") or 0) for item in beans)
        print(f"  🥔京豆 {total}（{len(beans)}次）")
    for item in others:
        print(f"  {format_prize(item)}")

def left_prize_num(data: Dict[str, Any]) -> int:
    raw = (((data.get("assetVo") or {}).get("prizeNumVo") or {}).get("leftPrizeNum"))
    try:
        return max(int(raw), 0)
    except (TypeError, ValueError):
        return 0

def wait_seconds(task: Dict[str, Any]) -> int:
    raw = task.get("timeLimitPeriod") or 0
    try:
        return max(int(raw), 0)
    except (TypeError, ValueError):
        return 6

# 页面把这些类型里 timeLimitSwitch 为 1 或 2 的都走 startTaskTime。
TIMED_TYPES = {
    "BROWSE_CHANNEL",
    "BROWSE_SHOP",
    "BROWSE_SEARCH",
    "BROWSE_MIDDLE_SEARCH",
    "EXTERNAL_BROWSE",
    "BROWSE_RTB",
}


def limit_switch(task: Dict[str, Any]) -> Any:
    """任务上和 pipeExt 里都可能带计时开关。有 1 或 2 就按限时浏览。"""
    pipe = task.get("pipeExt") or {}
    values = (task.get("timeLimitSwitch"), pipe.get("timeLimitSwitch"))
    for value in values:
        if value in (1, "1", 2, "2"):
            return value
    for value in values:
        if value is not None:
            return value
    return None


def task_url(task: Dict[str, Any]) -> str:
    url = str(task.get("taskSourceUrl") or "").strip()
    if url:
        return url
    items = task.get("taskItemList") or []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            for key in ("itemId", "itemUrl"):
                text = str(item.get(key) or "").strip()
                if text:
                    return text
    return ""


# 地址为空时，页面会先 apTaskDetail 再 startTaskTime。
DETAIL_TYPES = {"BROWSE_CHANNEL", "BROWSE_SHOP"}


def is_timed_browse(task: Dict[str, Any]) -> bool:
    """限时浏览。timeLimitSwitch 为 1 或 2。会场地址可以晚一点从明细里取。"""
    if task.get("taskType") not in TIMED_TYPES:
        return False
    if limit_switch(task) not in (1, "1", 2, "2"):
        return False
    if task_url(task):
        return True
    return task.get("taskType") in DETAIL_TYPES

def is_product_browse(task: Dict[str, Any]) -> bool:
    """浏览商品。商品 id 由 apTaskDetail 返回，领取后再等计时。"""
    if task.get("taskType") != "BROWSE_PRODUCT":
        return False
    pipe = task.get("pipeExt") or {}
    return pipe.get("timeLimitSwitch") in (2, "2")

def is_live_browse(task: Dict[str, Any]) -> bool:
    """直播会场。timeLimitSwitch=0，直接 apsDoTask。"""
    if task.get("taskType") != "BROWSE_CHANNEL":
        return False
    if limit_switch(task) not in (0, "0"):
        return False
    return task_url(task).startswith("http")

def skip_fields(task: Dict[str, Any]) -> str:
    """打印决定是否跳过的字段，方便对照任务列表。"""
    pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
    ext = task.get("ext") if isinstance(task.get("ext"), dict) else {}
    items = []
    raw_items = task.get("taskItemList") or []
    if isinstance(raw_items, list):
        for item in raw_items:
            if not isinstance(item, dict):
                items.append(item)
                continue
            picked = {
                key: item.get(key)
                for key in ("itemId", "itemUrl", "itemName")
                if item.get(key) not in (None, "")
            }
            items.append(picked or item)
    detail = {
        "id": task.get("id"),
        "timeLimitSwitch": task.get("timeLimitSwitch"),
        "pipeExt.timeLimitSwitch": pipe.get("timeLimitSwitch"),
        "timeLimitPeriod": task.get("timeLimitPeriod"),
        "taskSourceUrl": task.get("taskSourceUrl"),
        "forwardUrl": task.get("forwardUrl"),
        "backupSourceUrl": task.get("backupSourceUrl"),
        "taskItemList": items,
        "ext": {
            key: ext.get(key)
            for key in (
                "iosDeeplink",
                "androidDeeplink",
                "harmonyDeeplink",
                "backupSourceUrl",
            )
            if ext.get(key) not in (None, "")
        },
        "keys": sorted(task.keys()),
    }
    return json.dumps(detail, ensure_ascii=False, indent=2)


def task_kind(task: Dict[str, Any]) -> Optional[str]:
    if is_timed_browse(task):
        return "channel"
    if is_product_browse(task):
        return "product"
    if is_live_browse(task):
        return "live"
    return None

def main() -> None:
    run_main(
        lambda cookie: FarmWheelClient(cookie=cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
