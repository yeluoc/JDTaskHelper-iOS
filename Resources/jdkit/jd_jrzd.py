# -*- coding: utf-8 -*-
'''
new Env('金融赚京豆');
14 10 * * * jd_jrzd.py
版本：20261115
'''
"""
京东金融「赚京豆」频道：做跳转浏览和阅读任务领京豆。

数据来自 金融赚京豆.har（2026-11-12）和频道页、跳转页的脚本。
页面 https://member.jr.jd.com/member/coinQuest/coin/

1. 任务列表  getPageInfoSafetyTranslate?pageType=11189   AAR2 签 {sdkToken}
   任务在带 taskList 的楼层里。topData 的 coinNumber 是当前京豆数。
2. 接取      receiveMissionForNa                          AAR2 签 {channelCode, PIN, missionId}
   status=-1 且 receivingStatus=1 是还没接。0000 接取成功，0006 操作频繁，0013 要实名。
3. 跳转任务  getJumpInfoV3                                AAR2 签 {juid, aksSignId}
   missionType=3，链接是 jumpmission-v2 带 juid。请求带 finishFlag=1，返回 0000 任务就完成，
   抓包里 5 个都是这一步之后京豆 +1，任务从列表消失。
4. 浏览任务  queryReadMissionExtV3 → startReadMissionV3 → finishReadAndAwardV3
   missionType=2，链接里带 missionId 和 readTime。数据来自 金融赚京豆2.har。
   会自动连做（finishedIsAutoNextMission=1）且计时完成（finishType=1）的走这套。
   签的是 missionId、readTime、PIN。提交后用同一份签名再查下一个，只是把下一个接上，不跟着跳。
   不会自动连做的，仍按金融集电量的 finishReadMission 交。要滑到底的不做。

- 每做完一个任务重新拉列表，领到的京豆按 coinNumber 的增加算，不超过任务标的数量。
- 跳转返回里的广告曝光和点击地址不请求，商品页也不打开。
- 小程序、下单、开户、充值、保险、桌面组件、跳到别的 App 的任务不做。
- 阶梯奖励（赚 20/50/150/650 京豆次日多得）页面没有领取接口，不处理。

签名和请求都从频道页里的浏览器发出。青龙需要 node、chromium、xvfb。
请求基础见 utils/task_finance.py。
环境变量：JD_COOKIE。浏览器路径用 FARM_BROWSER。
"""

import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from proxy_pool import pool
from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, H5stError
from task_common import as_int, compact, titled
from task_finance import FINANCE_VERSION, GW, FinanceClient, read_target, result_data

PAGE = "https://member.jr.jd.com/member/coinQuest/coin/"
PAGE_KEY = "/member/coinQuest/coin/"
PAGE_TYPE = 11189
LIST_API = "getPageInfoSafetyTranslate"
LIST_PATH = "/gw2/generic/legogw/h5/m/" + LIST_API + "?pageType=" + str(PAGE_TYPE)
RECEIVE_PATH = "/gw2/generic/mission/newh5/m/receiveMissionForNa"
JUMP_URL = GW + "/gw2/generic/Mission/h5/m/getJumpInfoV3"
JUMP_SOURCE = "missionJumpPage"
JUMP_TOKEN = "cxilwAoZKI"

TYPE_READ = 2
TYPE_JUMP = 3
STATUS_NEW = -1
STATUS_RECEIVED = 0
CODE_OK = "0000"
CODE_BUSY = "0006"
CODE_REAL_NAME = "0013"


def text_of(node: Any) -> str:
    return str(node.get("text") or "").strip() if isinstance(node, dict) else ""


def task_link(task: Dict[str, Any]) -> str:
    jump = (task.get("button") or {}).get("jumpData") or {}
    return str(jump.get("jumpUrl") or "") if isinstance(jump, dict) else ""


def task_juid(task: Dict[str, Any]) -> str:
    link = task_link(task)
    if "jumpmission" not in link:
        return ""
    return (parse_qs(urlsplit(link).query).get("juid") or [""])[0].replace("#/", "")


def task_kind(task: Dict[str, Any]) -> int:
    """能做的任务返回 TYPE_JUMP 或 TYPE_READ，其余返回 0。"""
    if not task.get("missionId") or not task.get("channelCode"):
        return 0
    if as_int(task.get("status"), 1) not in (STATUS_NEW, STATUS_RECEIVED):
        return 0
    kind = as_int(task.get("missionType"))
    if kind == TYPE_JUMP and task_juid(task):
        return TYPE_JUMP
    if kind == TYPE_READ:
        query = parse_qs(urlsplit(task_link(task)).query)
        if query.get("missionId") and query.get("readTime"):
            return TYPE_READ
    return 0


def page_tasks(data: Dict[str, Any]) -> Tuple[Optional[List[Dict[str, Any]]], Optional[int]]:
    """任务楼层和当前京豆数。没有任务楼层时第一项是 None。"""
    inner = result_data(data, "任务列表")
    tasks: Optional[List[Dict[str, Any]]] = None
    for floor in inner.get("resultList") or []:
        block = floor.get("templateData") if isinstance(floor, dict) else None
        rows = block.get("taskList") if isinstance(block, dict) else None
        if isinstance(rows, list):
            tasks = [row for row in rows if isinstance(row, dict)]
            break
    coin: Optional[int] = None
    top = inner.get("topData")
    for part in top.values() if isinstance(top, dict) else []:
        number = text_of(part.get("coinNumber")) if isinstance(part, dict) else ""
        if number.isdigit():
            coin = int(number)
            break
    return tasks, coin


class RealNameNeeded(Exception):
    """接取返回 0013，账号要先在金融 App 里实名。"""


class EarnBeanClient(FinanceClient):
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, PAGE, user_agent, retries, REQUEST_GAP_SECONDS)
        self._from_page = False

    def _list_body(self) -> Dict[str, Any]:
        token = self.wg_token
        sign_data = {"sdkToken": token}
        signed = self.aar(sign_data)
        return {
            "clientVersion": FINANCE_VERSION,
            "clientType": self.os_name,
            "pageType": PAGE_TYPE,
            "pageId": PAGE_TYPE,
            "ctp": PAGE_TYPE,
            "pageNum": -1,
            "buildCodes": ["common", "topData", "float", "tag"],
            "extParams": {
                "channelCode": "inside",
                "signData": sign_data,
                "sdkToken": token,
                "nonce": signed["nonce"],
                "signature": signed["signature"],
                "deviceInfos": compact(sign_data),
                "riskQdPageId": "gainJDbean",
                "riskQdPageName": "赚京豆任务列表页",
                "aarVersion": "2",
                "osVersion": self.profile.os_version,
                "itemIds": [],
                "pageName": "pageCoinQuest",
                "clientEnv": "2",
                "jumpSource": "001",
                "abTest": "",
                "schemaList": [],
                "hasAddDeskComponent": "0",
                "platformFlag": "2",
                "eufv": "1",
                "sourceVersion": "62",
                "reqSource": "0",
                "dynamicReq": True,
                "pageUrl": "https:member.jr.jd.com" + PAGE_KEY,
                "urlKey": PAGE_KEY,
                "clientName": "web",
            },
        }

    def task_page(self) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """先按抓包直接请求。拿不到任务楼层就改成打开频道页，用页面自己请求的结果。"""
        if not self._from_page:
            try:
                tasks, coin = page_tasks(self.post(LIST_PATH, self._list_body(), "任务列表"))
            except ApiError as exc:
                if "未登录" in str(exc):
                    raise
                tasks, coin = None, None
            if tasks is not None:
                return tasks, coin
            self._from_page = True
        bridge = self.bridge()
        caught = pool.attempt(lambda: bridge.listen(PAGE, LIST_API, self.cookie))
        data = json.loads(str(caught.get("text") or ""))
        if not isinstance(data, dict):
            raise ApiError("任务列表失败: 页面返回不是任务列表")
        tasks, coin = page_tasks(data)
        if tasks is None:
            raise ApiError("任务列表失败: 页面没有返回任务楼层")
        pause(self.gap)
        return tasks, coin

    def receive(self, mission_id: str, channel: str) -> None:
        """接取任务。操作频繁时等一下再接一次。"""
        for attempt in range(2):
            signed = self.aar({"channelCode": channel, "PIN": self.pin, "missionId": as_int(mission_id)})
            data = self.post(
                RECEIVE_PATH,
                {
                    "environment": "2",
                    "missionId": mission_id,
                    "channelCode": channel,
                    "nonce": signed["nonce"],
                    "signature": signed["signature"],
                    "deviceInfo1": self.sign_device(),
                    "clientType": "h5",
                    "clientVersion": FINANCE_VERSION,
                },
                "接取任务",
            )
            inner = result_data(data, "接取任务")
            code = str(inner.get("code") or "")
            if code == CODE_OK:
                return
            if code == CODE_REAL_NAME:
                raise RealNameNeeded()
            if code == CODE_BUSY and attempt == 0:
                pause(REQUEST_GAP_SECONDS)
                continue
            raise ApiError(f"接取失败: {inner.get('msg') or code}", code, data)

    def jump(self, juid: str) -> None:
        """跳转页的请求。带 finishFlag=1，成功就是任务完成。"""
        sign_id = str(uuid.uuid4())
        signed = self.aar({"juid": juid, "aksSignId": sign_id})
        data = self.send(
            JUMP_URL,
            {
                "juid": juid,
                "signature": signed["signature"],
                "nonce": signed["nonce"],
                "aksSignId": sign_id,
                "jumpSignId": f"{juid}_{uuid.uuid4()}",
                "source": JUMP_SOURCE,
                "token": JUMP_TOKEN,
                "jrAppVersion": FINANCE_VERSION,
                "systemEnv": "ANDROID" if self.os_name == "android" else "IOS",
                "finishFlag": "1",
            },
            "完成任务",
            "GET",
        )
        inner = result_data(data, "完成任务")
        code = str(inner.get("code") or "")
        if code != CODE_OK:
            raise ApiError(f"完成失败: {inner.get('msg') or code}", code, data)

    def do_task(self, task: Dict[str, Any], kind: int, label: str) -> bool:
        mission_id = str(task.get("missionId"))
        channel = str(task.get("channelCode"))
        if as_int(task.get("status"), 1) == STATUS_NEW:
            self.receive(mission_id, channel)
        if kind == TYPE_JUMP:
            self.jump(task_juid(task))
            return True
        read_id, seconds, read_channel = read_target(task_link(task))
        return self.finish_browse(read_id, seconds, read_channel or channel, label)

    def do_tasks(self) -> None:
        tasks, coin = self.task_page()
        if not tasks:
            print("赚京豆：任务列表是空的")
            return
        tried = set()
        while True:
            picked = None
            for task in tasks:
                kind = task_kind(task)
                if kind and str(task.get("missionId")) not in tried:
                    picked = (task, kind)
                    break
            if picked is None:
                break
            task, kind = picked
            tried.add(str(task.get("missionId")))
            name = text_of(task.get("title")) or "任务"
            label = titled("浏览", name)
            award = as_int(re.sub(r"\D", "", text_of(task.get("awardNumber"))))
            try:
                done = self.do_task(task, kind, label)
            except RealNameNeeded:
                print(f"{label}：账号还没实名，先在京东金融 App 里实名。后面的任务不做")
                return
            except ApiError as exc:
                if "未登录" in str(exc):
                    raise
                print(f"{label}：{exc}")
                continue
            if not done:
                continue
            tasks, after = self.task_page()
            gained = 0
            if coin is not None and after is not None:
                gained = max(after - coin, 0)
                if award:
                    gained = min(gained, award)
            if after is not None:
                coin = after
            self.note(label, gained)
        left = sum(1 for task in tasks if str(task.get("missionId")) not in tried)
        if left:
            print(f"其余 {left} 个任务要下单、开户或跳到别的 App，不做")

    def run(self) -> None:
        try:
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: EarnBeanClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
