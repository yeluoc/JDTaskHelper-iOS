# -*- coding: utf-8 -*-
'''
new Env('金融集电量');
1 1 1 1 1 1 jd_jrdl.py
版本：20261201
'''
"""
京东金融「点点2048」边玩边赚，领任务电量和在线时长盲盒。

数据来自 金融集电量.har（2026-11-08）。
页面 https://u.jr.jd.com/uc-fe-wxgrowing/jr_game/blast2048/index.html

1. 电量任务  lightTaskShowFloorNew     不签名
2. 阅读任务  查、接、交，见 utils/task_finance.py
3. 盲盒进度  queryGameBlindBoxRefresh
4. 累计时长  schedule                   每 10 秒一次，AAR2 签
5. 开盲盒    openGameBlindBox           AAR2 签

只做奖励名称是电量、链接里带 missionId 和 readTime 的浏览。
跳外部 App、没有 missionId 的围观不做。逛养大鹅不做。
在线盲盒按 gameTime 开。每 10 秒上报一次时长，够了就开。
一款游戏的盲盒都领完后，再做下一款。开盲盒时顺带计入热力值。每次返回的 totalObtained 是当天第几次，dailyLimit 是当天上限。

签名和请求都从金融页里的浏览器发出。青龙需要 node、chromium、xvfb。
定时是 2 月 31 日，不会自动跑，要跑时手动执行。
环境变量：JD_COOKIE。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Tuple
from urllib.parse import urlsplit

from account_common import note_expired_login, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError
from task_common import as_int
from task_finance import FinanceClient, read_target, unwrap

PAGE = "https://u.jr.jd.com/uc-fe-wxgrowing/jr_game/blast2048/index.html"
GAME = "/uc-fe-wxgrowing/jr_game/blast2048/index.html"
GAME_CODE = "DIANDIAN_2048"
SCHEDULE_SECONDS = 10
HEAT_LIMIT = 50


def medal_rows(opened: Dict[str, Any]) -> List[Tuple[int, int, int]]:
    """开盲盒一并返回的热力值。每条是数量、当天第几次、当天上限。"""
    data = opened.get("data")
    if not isinstance(data, dict):
        return []
    eat = ((data.get("pacManResponse") or {}).get("pacManEat") or {})
    rows = eat.get("medalGetList") if isinstance(eat, dict) else None
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        amount = as_int(row.get("medalGetNum"))
        obtained = as_int(row.get("totalObtained"))
        limit = as_int(row.get("dailyLimit"), HEAT_LIMIT) or HEAT_LIMIT
        if amount or obtained:
            found.append((amount, obtained, limit))
    return found


class PowerClient(FinanceClient):
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, PAGE, user_agent, retries)
        self.power = 0
        self.heat = 0
        self.heat_times = 0
        self.heat_limit = HEAT_LIMIT
        self.heat_capped = False

    def tasks(self) -> List[Dict[str, Any]]:
        info = self.device()
        data = self.post(
            "/gw2/generic/gamecenter/h5/m/lightTaskShowFloorNew",
            {
                "gameCode": GAME_CODE,
                "bizScene": "1",
                "appList": ["snssdk141://", "sinaweibo://"],
                "osType": self.os_name,
                "env": "JRAPP",
                "deviceInfo": info,
                "device": info,
            },
            "电量任务",
        )
        rows = unwrap(data, "电量任务").get("data") or []
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def browse(self, task: Dict[str, Any]) -> None:
        title = str(task.get("mainTitle") or "浏览").strip()
        award = as_int(task.get("awardNum"))
        award_name = str(task.get("awardName") or "")
        if award_name != "电量":
            return
        limit = max(as_int(task.get("totalTaskNum"), 1), 1)
        done = as_int(task.get("completedTaskNum"))
        if task.get("completedAllTask") or done >= limit:
            print(f"浏览 {title}：已完成")
            return
        mission_id, seconds, channel = read_target(str(task.get("link") or ""))
        if not mission_id:
            print(f"浏览 {title}：没有阅读任务，跳过")
            return
        label = f"浏览 {title}({done + 1}/{limit})" if limit > 1 else f"浏览 {title}"
        status = self.mission_status(mission_id, channel)
        if status == 2 and done + 1 < limit:
            self.receive_mission(mission_id, channel)
            status = self.mission_status(mission_id, channel)
        if status == 2:
            print(f"{label}：已完成")
            return
        if status == -9999:
            self.receive_mission(mission_id, channel)
        if not self.finish_read(mission_id, seconds, channel, label):
            return
        self.power += award
        print(f"{label}：电量⚡ x{award}")
        self.note_balance()

    def do_tasks(self) -> None:
        tasks = self.tasks()
        if not tasks:
            print("电量任务：今天没有任务")
            return
        for task in tasks:
            name = str(task.get("mainTitle") or "任务")
            if "逛养大鹅" in name:
                print(f"{name}：跳过")
                continue
            if as_int(task.get("taskType")) != 2:
                print(f"{name}：不是站内浏览，跳过")
                continue
            rounds = max(as_int(task.get("totalTaskNum"), 1) - as_int(task.get("completedTaskNum")), 0)
            for _ in range(rounds):
                before = self.power
                self.browse(task)
                if self.power == before:
                    break
                task["completedTaskNum"] = as_int(task.get("completedTaskNum")) + 1

    def box_state(self, uri: str) -> Tuple[int, List[Dict[str, Any]]]:
        info = self.device()
        data = self.post(
            "/gw2/generic/gamecenter/h5/m/queryGameBlindBoxRefresh",
            {
                "rankAwardYn": False,
                "uri": uri,
                "channelLv": "bwbznew",
                "queryRank": False,
                "parameters": {
                    "urlKey": uri,
                    "qdPageId": "BWBZ",
                    "qdPageName": "边玩边赚-新版",
                },
                "deviceInfo": info,
                "device": info,
            },
            "盲盒进度",
        )
        result = unwrap(data, "盲盒进度").get("data") or {}
        if not isinstance(result, dict):
            return 0, []
        rows = result.get("boxDetailList") or []
        boxes = [row for row in rows if isinstance(row, dict)]
        return as_int(result.get("totalTime")), boxes

    def open_ready(
        self,
        total: int,
        boxes: List[Dict[str, Any]],
        title: str,
        game_code: str,
        uri: str,
    ) -> int:
        opened = 0
        for box in boxes:
            award = box.get("boxAwardVO") or {}
            if not isinstance(award, dict) or award.get("takenYn"):
                continue
            need = as_int(box.get("gameTime"))
            if need <= 0 or total < need:
                continue
            opened_body = self.open_box(game_code, uri)
            amount = as_int(award.get("num"))
            rows = medal_rows(opened_body)
            got_power = bool(amount and "电量" in str(award.get("name") or ""))
            if got_power:
                self.power += amount
                opened += amount
                print(f"盲盒 {title} {need}秒：电量⚡ x{amount}")
            got_heat = self.note_heat(title, need, rows)
            if not got_power and not got_heat:
                print(f"盲盒 {title} {need}秒：已完成")
            self.note_balance(uri)
        return opened

    def open_box(self, game_code: str, uri: str) -> Dict[str, Any]:
        info = self.device()
        data = self.signed_post(
            "/gw2/generic/gamecenter/h5/m/openGameBlindBox",
            {
                "gameCode": game_code,
                "pennyType": 1,
                "parameters": {
                    "urlKey": uri,
                    "qdPageId": "BWBZ",
                    "qdPageName": "边玩边赚-新版",
                },
                "deviceInfo": info,
                "device": info,
            },
            "开盲盒",
        )
        return unwrap(data, "开盲盒")

    def note_heat(self, title: str, need: int, rows: List[Tuple[int, int, int]]) -> bool:
        """打印这次领到的热力值，带上当天第几次和上限。"""
        got = False
        for amount, obtained, limit in rows:
            if obtained > 0:
                self.heat_times = max(self.heat_times, obtained)
            elif amount:
                self.heat_times += 1
                obtained = self.heat_times
            self.heat_limit = limit or HEAT_LIMIT
            if amount <= 0:
                continue
            got = True
            self.heat += amount
            print(f"盲盒 {title} {need}秒：热力值🔥 x{amount}({obtained}/{self.heat_limit})")
            if obtained >= self.heat_limit and not self.heat_capped:
                self.heat_capped = True
                print(f"热力值：今日已达上限({obtained}/{self.heat_limit})")
        return got

    def bank_info(self) -> Dict[str, Any]:
        device = self.sign_device()
        signed = self.aar(device)
        data = self.post(
            "/gw2/generic/gamecenter/newh5/m/queryBankInfo",
            {
                "environment": "2",
                "channelLv": "sqpdwzjdlc",
                "messageId": "",
                "clientEnv": "2",
                "nonce": signed["nonce"],
                "signature": signed["signature"],
                "signData": signed["signData"],
                "device": device,
            },
            "查询电量",
        )
        result = unwrap(data, "查询电量").get("data")
        return result if isinstance(result, dict) else {}

    def note_balance(self, uri: str = GAME) -> None:
        try:
            info = self.bank_info()
        except ApiError as exc:
            if "未登录" in str(exc):
                raise
            print(f"查询电量失败: {exc}")
            return
        proc = ((info.get("pacManResponse") or {}).get("pacManProcess") or {})
        heat = as_int(proc.get("progress"))
        rank_text = ""
        try:
            rank_no, next_beans = self.rank_board(uri)
            shown = str(rank_no) if rank_no else "未上榜"
            rank_text = f"，排名 {shown}，次日奖励：京豆🥔 x{next_beans}"
        except ApiError as exc:
            if "未登录" in str(exc):
                raise
            print(f"查询排名失败: {exc}")
        print(f"总电量⚡ x{heat}{rank_text}")
        self.claim_beans(proc)

    def rank_board(self, uri: str) -> Tuple[int, int]:
        """实时排名在盲盒首页的 rankInfoCard。昨日榜 queryRankUserInfo 不会随这次得分变化。"""
        info = self.device()
        data = self.post(
            "/gw2/generic/gamecenter/h5/m/queryGameBlindBoxNew",
            {
                "rankAwardYn": True,
                "uri": uri,
                "channelLv": "bwbznew",
                "parameters": {
                    "urlKey": uri,
                    "qdPageId": "BWBZ",
                    "qdPageName": "边玩边赚-新版",
                },
                "deviceInfo": info,
                "device": info,
            },
            "查询排名",
        )
        result = unwrap(data, "查询排名").get("data")
        card = (result or {}).get("rankInfoCard") if isinstance(result, dict) else {}
        card = card if isinstance(card, dict) else {}
        return as_int(card.get("rankNo")), as_int(card.get("jingBeanNumMore"))

    def claim_beans(self, proc: Dict[str, Any]) -> None:
        progress = as_int(proc.get("progress"))
        info = self.device()
        for stage in proc.get("stageList") or []:
            if not isinstance(stage, dict) or stage.get("awardState"):
                continue
            if as_int(stage.get("value")) > progress:
                return
            data = self.post(
                "/gw2/generic/gamecenter/h5/m/jingBeanStore",
                {"rewardIndex": stage.get("index"), "deviceInfo": info, "device": info},
                "领京豆",
            )
            inner = unwrap(data, "领京豆").get("data")
            inner = inner if isinstance(inner, dict) else {}
            gained = as_int(inner.get("jingBeanSum")) - as_int(inner.get("jingBeanSumBefore"))
            if gained <= 0:
                gained = as_int(inner.get("randomJingBeanValue"))
            if gained > 0:
                self.beans += gained
                print(f"领京豆：京豆🥔 x{gained}")
            else:
                print("领京豆：已完成")
            proc = ((inner.get("pacManResponse") or {}).get("pacManProcess") or {})
            progress = as_int(proc.get("progress"), progress)

    def play_boxes(self, title: str, game_code: str, uri: str) -> None:
        stalled = 0
        while True:
            total, boxes = self.box_state(uri)
            if self.open_ready(total, boxes, title, game_code, uri):
                stalled = 0
                continue
            pending = []
            for box in boxes:
                award = box.get("boxAwardVO") or {}
                need = as_int(box.get("gameTime"))
                if isinstance(award, dict) and not award.get("takenYn") and need > total:
                    pending.append(need)
            if not pending:
                print(f"在线盲盒 {title}：已完成")
                return
            left = min(pending) - total
            info = self.device()
            steps = max(left // SCHEDULE_SECONDS + 1, 1)
            for index in range(steps):
                self.signed_post(
                    "/gw2/generic/gamecenter/h5/m/schedule",
                    {"uri": uri, "deviceInfo": info, "device": info},
                    "累计时长",
                    0,
                )
                remain = max(left - (index + 1) * SCHEDULE_SECONDS, 0)
                print(f"累计时长 {title}：下一档还差 {remain} 秒")
                if index < steps - 1:
                    time.sleep(SCHEDULE_SECONDS)
            after, _ = self.box_state(uri)
            if after <= total:
                stalled += 1
                if stalled >= 2:
                    print(f"在线盲盒 {title}：时长没有增加，停止")
                    return
                continue
            stalled = 0

    def next_games(self, uri: str) -> List[Tuple[str, str, str]]:
        """当前游戏做完后，推荐列表里的下一款。返回 (名称, gameCode, 路径)。"""
        info = self.device()
        data = self.post(
            "/gw2/generic/gamecenter/h5/m/queryGameBlindBoxNew",
            {
                "rankAwardYn": True,
                "uri": uri,
                "channelLv": "bwbznew",
                "parameters": {
                    "urlKey": uri,
                    "qdPageId": "BWBZ",
                    "qdPageName": "边玩边赚-新版",
                },
                "deviceInfo": info,
                "device": info,
            },
            "下一款游戏",
        )
        result = unwrap(data, "下一款游戏").get("data") or {}
        found: List[Tuple[str, str, str]] = []
        rows = result.get("recommendTaskList") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            return found
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("gameCode") or "")
            path = urlsplit(str(row.get("link") or "")).path
            title = str(row.get("mainTitle") or code)
            if code and path:
                found.append((title, code, path))
        return found

    def lobby_games(self) -> List[Tuple[str, str, str, str]]:
        """每日必玩和热门游戏。返回 (分区, 名称, gameCode, 路径)。"""
        device = self.sign_device()
        signed = self.aar(device)
        data = self.post(
            "/gw2/generic/legogw/h5/m/getPageInfoSafety?pageType=11189",
            {
                "clientVersion": "8.2.90",
                "clientType": "android",
                "pageType": 11267,
                "pageId": 11267,
                "ctp": 11267,
                "pageNum": -1,
                "buildCodes": ["common", "topData", "float", "tag"],
                "extParams": {
                    "channelCode": "outside",
                    "channelLv": "sqpdwzjdlc",
                    "messageId": "",
                    "clientEnv": "2",
                    "nonce": signed["nonce"],
                    "signature": signed["signature"],
                    "signData": signed["signData"],
                    "device": device,
                    "sourceVersion": "61",
                    "reqSource": "0",
                    "dynamicReq": True,
                    "pageUrl": "https://u.jr.jd.com/uc-fe-wxgrowing/game-polymerization/index/",
                    "urlKey": "/uc-fe-wxgrowing/game-polymerization/index/",
                    "clientName": "web",
                },
            },
            "游戏大厅",
        )
        page = unwrap(data, "游戏大厅")
        return hall_games(page)

    def play_all_boxes(self) -> None:
        try:
            games = self.lobby_games()
        except ApiError as exc:
            if "未登录" in str(exc):
                raise
            print(f"游戏大厅：{exc}")
            games = []
        if not games:
            games = [("在线盲盒", "点点2048", GAME_CODE, GAME)]
        seen = set()
        for section, title, code, uri in games:
            if uri in seen:
                continue
            seen.add(uri)
            print(f"赚电量 {section}：{title}")
            self.play_boxes(title, code, uri)

    def run(self) -> None:
        try:
            self.do_tasks()
            self.play_all_boxes()
        except ApiError as exc:
            if "未登录" not in str(exc):
                raise
            print("网页登录已失效。京东 App 仍显示登录时，重新抓一条请求，换上新的 pt_key 再跑")
            print("已经挂上的时长还在，不用从头计")
            note_expired_login(self.pin)
        finally:
            print(f"账号收益：电量⚡ x{self.power}")
            if self.heat or self.heat_times:
                print(f"账号收益：热力值🔥 x{self.heat}({self.heat_times}/{self.heat_limit})")
            if self.beans:
                print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

def hall_games(page: Any) -> List[Tuple[str, str, str, str]]:
    """从大厅楼层取出每日必玩和热门游戏。小程序入口没有网页地址，跳过。"""
    daily: List[Tuple[str, str, str, str]] = []
    hot: List[Tuple[str, str, str, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            floor = str(node.get("floorInstanceName") or "")
            games = ((node.get("templateData") or {}).get("homeGameList")) if floor else None
            if isinstance(games, list):
                section = "每日必玩" if "每日必玩" in floor else "热门游戏" if "热门游戏" in floor else ""
                bucket = daily if section == "每日必玩" else hot if section else None
                if bucket is not None:
                    for game in games:
                        if not isinstance(game, dict):
                            continue
                        link = str(game.get("jumpUrl") or "")
                        code = str(game.get("gameCode") or "")
                        title = str(game.get("mainTitle") or code)
                        path = urlsplit(link).path
                        if link.startswith("http") and code and path:
                            bucket.append((section, title, code, path))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(page)
    return daily + hot

def main() -> None:
    run_main(
        lambda cookie: PowerClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
