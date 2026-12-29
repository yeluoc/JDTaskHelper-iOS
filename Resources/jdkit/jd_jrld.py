# -*- coding: utf-8 -*-
'''
new Env('金融领豆');
32 9 * * * jd_jrld.py
版本：20261115
'''
"""
京东金融领豆：省钱频道、金融签到后的双签、游戏大厅。

数据来自 金融相关任务.har（2026-11-08 21:03）。

1. 省钱频道  queryAndReceiveReward
   页面 https://member.jr.jd.com/activity/invest-earn-more/index/?channel=jfyx
   打开页面才会领。rewardReceiveRecord.receiveFlag 为真才是这次领到了，数量是 rewardPoint。
2. 金融签到  queryWeekSignMain、dailyCashSignReceive
   页面 https://member.jr.jd.com/activity/new-sign-in/home/?channelLv=shouyedou
   签到本身是现金，不计入京豆。签完再查双签页，两边都签了且还没领就 jrSendSignAward，抓包是京豆 2。
3. 游戏大厅  queryShortcutSign、dailyGrantAward
   页面 https://u.jr.jd.com/uc-fe-wxgrowing/game-polymerization/index/
   用 channel=shortcut 表示从主界面进大厅。canGrant 为真才领，抓包是京豆 10。

签到和游戏大厅的 AAR2 签名跟抓包一样：签到签整段业务参数，大厅只签设备。
省钱领豆先打开多投多赚页，领完再回游戏大厅发后面的请求。青龙需要 node、chromium、xvfb。
请求基础见 utils/task_finance.py。
环境变量：JD_COOKIE。浏览器路径用 FARM_BROWSER。
"""

import json
import time
from typing import Any, Dict, Optional

import requests

from proxy_pool import HotSkip, pool
from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, H5stError
from task_common import compact, float_int
from task_finance import FINANCE_VERSION, FinanceClient, bean_count, unwrap_busi

PAGE = "https://u.jr.jd.com/uc-fe-wxgrowing/game-polymerization/index/"
SAVE_PAGE = "https://member.jr.jd.com/activity/invest-earn-more/index/"
GAME_PAGE = "https://u.jr.jd.com/uc-fe-wxgrowing/game-polymerization/index/"
ACTIVITY_ID = "GameHallJoyForNineDays"
ACTIVITY_NAME = "营销运营组_年货节游戏大厅九天乐"


def flagged(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) == 1
    return str(value or "").strip().lower() in {"1", "true", "yes"}

def save_record(data: Dict[str, Any]) -> Dict[str, Any]:
    """页面返回里的 rewardReceiveRecord。数量字段是 rewardPoint。"""
    found: Dict[str, Any] = {}

    def walk(node: Any) -> None:
        nonlocal found
        if isinstance(node, dict):
            record = node.get("rewardReceiveRecord")
            if isinstance(record, dict):
                found = record
            elif "receiveFlag" in node and "rewardPoint" in node:
                found = node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(unwrap_busi(data, "省钱领豆"))
    return found

def save_beans_amount(record: Dict[str, Any]) -> int:
    amount = float_int(record.get("rewardPoint"))
    if amount > 0:
        return amount
    for key in ("rewardNum", "count", "amount", "jdNum", "beanNum", "rewardAmount"):
        amount = float_int(record.get(key))
        if amount > 0:
            return amount
    return bean_count(compact(record))

class FinanceBeanClient(FinanceClient):
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, PAGE, user_agent, retries, REQUEST_GAP_SECONDS)

    def _save_body(self) -> Dict[str, Any]:
        device = self.sign_device()
        return {
            "deviceJson": compact({
                "sdkToken": device["sdkToken"],
                "appType": 1 if self.os_name == "ios" else 3,
            }),
            "riskPageUrl": SAVE_PAGE,
            "riskUrlKey": "?channel=jfyx&jrcontainer=h5&jrlogin=true",
            "riskQdPageId": "HKTS",
            "riskMdClickId": "",
            "riskChannelNo": "jfyx",
        }

    def _claim_save(self, bridge: EdgeBridge) -> Dict[str, Any]:
        """先打开多投多赚页，用页面自己的领取结果。页面没领到再按抓包补一次。"""
        page = SAVE_PAGE + "?channel=jfyx&jrcontainer=h5&jrlogin=true"
        data: Optional[Dict[str, Any]] = None
        try:
            caught = pool.attempt(lambda: bridge.listen(page, "queryAndReceiveReward", self.cookie))
            parsed = json.loads(str(caught.get("text") or ""))
            if isinstance(parsed, dict):
                data = parsed
        except HotSkip:
            raise
        except (H5stError, ValueError, ApiError, requests.RequestException, RuntimeError, TypeError):
            data = None
        if isinstance(data, dict):
            try:
                record = save_record(data)
            except ApiError:
                record = {}
            if flagged(record.get("receiveFlag")):
                pause(REQUEST_GAP_SECONDS)
                return data
        return self.post(
            "/gw2/generic/pointRule/h5/m/queryAndReceiveReward",
            self._save_body(),
            "省钱领豆",
        )

    def _report_save(self, data: Dict[str, Any]) -> None:
        record = save_record(data)
        if flagged(record.get("receiveFlag")):
            self.note("省钱领豆", save_beans_amount(record))
            return
        if record:
            print("省钱领豆：已领取，京豆将于2个工作日内到账")
            return
        print("省钱领豆：今日没有可领")

    def save_beans(self) -> None:
        bridge = self.bridge()
        try:
            self._report_save(self._claim_save(bridge))
        finally:
            try:
                bridge.open_page(PAGE)
            except H5stError:
                pass

    def sign_query(self) -> Dict[str, Any]:
        data = self.post(
            "/gw2/generic/jrSign/h5/m/queryWeekSignMain",
            {
                "channelSource": "JRAPP6.0",
                "site": "JD_JR_APP",
                "channelLv": "shouyedou",
                "signVersion": 12,
                "clientVersion": FINANCE_VERSION,
                "clientType": self.os_name,
            },
            "查询签到",
        )
        busi = unwrap_busi(data, "查询签到").get("resBusiData")
        return busi if isinstance(busi, dict) else {}

    def sign_today(self, user_day: str) -> None:
        device = self.sign_device()
        risk = compact({
            "fp": device["fp"],
            "sdkToken": device["sdkToken"],
            "eid": device["eid"],
        })
        self.signed_post(
            "/gw2/generic/jrSign/h5/m/dailyCashSignReceive",
            {
                "enId": "",
                "userDay": user_day,
                "signType": "sign",
                "site": "JD_JR_APP",
                "channelLv": "shouyedou",
                "channelSource": "JRAPP6.0",
                "signVersion": 12,
                "clientVersion": FINANCE_VERSION,
                "clientType": self.os_name,
                "riskDeviceParam": risk,
            },
            "金融签到",
        )
        print("金融签到：已完成")

    def double_state(self) -> Dict[str, Any]:
        data = self.post(
            "/gw2/generic/legogw/h5/m/getPageInfoDoubleSignInForH5",
            {
                "pageId": 11046,
                "buildCodes": ["common"],
                "extParams": {
                    "type": 9,
                    "channelLv": "",
                    "frontParam": {"channel": "JR", "belong": "jingdou"},
                    "riskDeviceParam": {},
                },
                "riskDeviceParam": {},
            },
            "查询双签",
        )
        inner = unwrap_busi(data, "查询双签")
        for floor in inner.get("resultList") or []:
            if not isinstance(floor, dict):
                continue
            block = (floor.get("templateData") or {}).get("data") or {}
            biz = block.get("businessData") if isinstance(block, dict) else None
            if isinstance(biz, dict) and "signInJr" in biz:
                return biz
        return {}

    def double_award(self) -> None:
        data = self.post(
            "/gw2/generic/DoubleSign/h5/m/jrSendSignAward",
            {"channel": "JR", "type": 3, "frontParam": {}, "riskDeviceParam": {}},
            "双签",
        )
        inner = unwrap_busi(data, "双签")
        amount = 0
        found = False

        def walk(obj: Any) -> None:
            nonlocal amount, found
            if isinstance(obj, dict):
                if obj.get("sendSuccessYn"):
                    found = True
                awards = obj.get("awardListVo")
                if isinstance(awards, list):
                    for row in awards:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name") or "")
                        if "京豆" in name:
                            amount += float_int(row.get("count")) or bean_count(name)
                for value in obj.values():
                    walk(value)
            elif isinstance(obj, list):
                for value in obj:
                    walk(value)

        walk(inner)
        self.note("双签", amount if found else 0)

    def sign_and_double(self) -> None:
        info = self.sign_query()
        user_day = str(info.get("today") or time.strftime("%Y%m%d"))
        if info.get("sign"):
            print("金融签到：已完成")
        else:
            self.sign_today(user_day)
        state = self.double_state()
        if not state:
            print("双签：已完成")
            return
        if state.get("get"):
            print("双签：已完成")
            return
        if not state.get("signInJd"):
            print("双签：京东今日未签到")
            return
        if not state.get("signInJr"):
            print("双签：金融今日未签到")
            return
        self.double_award()

    def game_body(self, node: str) -> Dict[str, Any]:
        """游戏大厅只签 device，签名结果放在外层。"""
        device = self.sign_device()
        return {
            "environment": "2",
            "parameters": {
                "activityId": ACTIVITY_ID,
                "activityName": ACTIVITY_NAME,
                "riskActivityType": "领取型",
                "riskActivityNode": node,
                "mdclickid": "",
                "qdPageId": "BWBZ",
                "qdPageName": "边玩边赚-新版",
                "chanlle": "table",
                "pageUrl": GAME_PAGE,
                "urlKey": "/uc-fe-wxgrowing/game-polymerization/index/",
            },
            "channel": "shortcut",
            "device": device,
            "clientType": "h5",
            "clientVersion": FINANCE_VERSION,
            "pageUrl": GAME_PAGE,
            "urlKey": "/uc-fe-wxgrowing/game-polymerization/index/",
        }

    def game_query(self, node: str) -> Dict[str, Any]:
        body = self.game_body(node)
        data = self.signed_post(
            "/gw2/generic/gamecenter/newh5/m/queryShortcutSign",
            body,
            "查询游戏大厅",
            sign=body["device"],
        )
        result = unwrap_busi(data, "查询游戏大厅").get("data")
        return result if isinstance(result, dict) else {}

    def game_grant(self) -> None:
        state = self.game_query("ZSHD")
        if not state.get("canGrant"):
            print("游戏大厅：已完成")
            return
        body = self.game_body("DJLQ")
        data = self.signed_post(
            "/gw2/generic/gamecenter/newh5/m/dailyGrantAward",
            body,
            "游戏大厅",
            sign=body["device"],
        )
        result = unwrap_busi(data, "游戏大厅").get("data")
        result = result if isinstance(result, dict) else {}
        amount = bean_count(str(result.get("awardMsg") or "")) if result.get("grantFlag") else 0
        if amount <= 0 and result.get("grantFlag"):
            amount = bean_count(str(state.get("title") or ""))
        self.note("游戏大厅", amount)

    def run(self) -> None:
        try:
            self.save_beans()
            self.sign_and_double()
            self.game_grant()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

def main() -> None:
    run_main(
        lambda cookie: FinanceBeanClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
