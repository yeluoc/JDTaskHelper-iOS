# -*- coding: utf-8 -*-
'''
new Env('家电赚金币');
28 8,20 * * * jd_jdzjb.py
版本：20261202
'''
"""
家电赚金币：签到、做任务、兑换京豆、抓抓机抽奖。

数据来自 抓包/家电赚金币.har、抓包/家电赚金币兑换.har。
请求都在 api.m.jd.com，appid=home-channel，h5st appId=74333。

1. 开关      home.zzj.DoTask.validOpen              actionType=2
2. 签到状态  home.zzj.MyPage.querySignInTask        今天已在 signInDates 里就不再签
3. 任务列表  home.zzj.MyPage.queryInteractiveInfo
4. 签到/任务 home.zzj.DoTask.finishTask             签到 itemId 用任务上的 sign.itemId
   浏览 waitDuration 大于 0，或 outerTaskType 是 7、8、9：先 actionType=1 领取。
   领取带 ext.jumpUrl，值是会场 url。不带是「任务组件接口返回失败」。
   等 waitDuration 再加 2 秒，再 actionType=0。
   没领就交是「浏览任务未领取」。交早了是浏览时间不足，再领一次。
5. 金币      home.zzj.MyPage.myGold
6. 兑换      home.zzj.DoTask.exchangePrizes         assignmentDesc=duihuan 且奖励是京豆，带 actionType=2
7. 抽奖      home.zzj.DoTask.exchangePrizes         抓抓机，晚上八点后才抽，每次扣 exchangeRate 金币

浏览会场、关注、加购按列表里 status=1 的项做。浏览领取后等 waitDuration 再加 2 秒。
兑换和抽奖返回不在可兑奖时间时只打印，继续后面的步骤。
实物兑换、频道判定、国补、助力这次不做。金币只打印。兑换到的京豆计入账号收益。
"""

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from account_common import (
    EARNINGS_TZ,
    apply_device,
    carried_earnings,
    pause,
    run_entry,
    run_main,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_ap import page_call
from task_common import as_int, compact, titled

API = "https://api.m.jd.com/api"
PAGE_ID = "3mknCJXM9fpJGueqd7BDdknZgFpt"
PAGE = f"https://pro.m.jd.com/mall/active/{PAGE_ID}/index.html?babelChannel=ttt2"
APPID = "home-channel"
H5ST_APP = "74333"
PROJECT = "6pvWvhxzcHzeEiWsqP5oKgUbHEy"
SOURCE = "ace454250"
LOTTERY_DESC = "zhuazhuaji"
EXCHANGE_DESC = "duihuan"
ASSIST_ID = "36a4jWTk5hyZS5fq76FhWKHGHm9a"
REWARD_ID = "37L1B59B9PkwEx8HKqjTokDT7Cri"
NEW_REWARD_ID = "49MSMSjufgKFuc6x2wyNydUmv4mK"
TYPE_BROWSE = 1
TYPE_FOLLOW = 3
TYPE_CART = 4
TYPE_SIGN = 5
TASK_TYPES = {TYPE_BROWSE, TYPE_FOLLOW, TYPE_CART}
ACTION = {TYPE_BROWSE: "浏览", TYPE_FOLLOW: "关注", TYPE_CART: "加购"}
ITEM_STATUS_TODO = 1
ACTION_DO = 0
ACTION_START = 1
BROWSE_EXTRA = 2
COUNTDOWN_OUTER = (7, 8, 9)
CLOSED_MSG = "不在可兑奖时间范围内"
CLAIMED_MSG = ("success", "任务完成", "成功", "领取成功", "")
REWARD_COIN = 1
REWARD_BEAN = 3
DRAW_LIMIT = 10


def inner(data: Dict[str, Any]) -> Dict[str, Any]:
    body = data.get("data")
    return body if isinstance(body, dict) else {}


def assignments(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = data.get("assignmentList")
    if not isinstance(rows, list):
        rows = inner(data).get("assignmentList")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def assignment_name(row: Dict[str, Any]) -> str:
    return str(row.get("assignmentName") or "任务")


def finished(row: Dict[str, Any]) -> bool:
    if row.get("completionFlag") is True:
        return True
    limit = as_int(row.get("assignmentTimesLimit"))
    return limit > 0 and as_int(row.get("completionCnt")) >= limit


def todo_items(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    ext = row.get("ext") if isinstance(row.get("ext"), dict) else {}
    kind = as_int(row.get("assignmentType"))
    if kind == TYPE_FOLLOW:
        rows = ext.get("followChannel") or ext.get("followShop") or []
    elif kind == TYPE_BROWSE:
        rows = ext.get("shoppingActivity") or []
    elif kind == TYPE_CART:
        rows = ext.get("addCart") or []
    else:
        rows = []
    if not isinstance(rows, list):
        return []
    pending = []
    for item in rows:
        if isinstance(item, dict) and as_int(item.get("status"), ITEM_STATUS_TODO) == ITEM_STATUS_TODO:
            pending.append(item)
    return pending


def item_name(item: Dict[str, Any], fallback: str) -> str:
    return str(item.get("title") or item.get("shopName") or item.get("skuName") or fallback)


def bean_reward(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    rewards = row.get("rewards") if isinstance(row.get("rewards"), list) else []
    for item in rewards:
        if not isinstance(item, dict):
            continue
        name = str(item.get("rewardName") or "")
        if as_int(item.get("rewardType")) == REWARD_BEAN or "京豆" in name:
            return item
    return None


def exchange_rows(rows: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    picked: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for row in rows:
        if str(row.get("assignmentDesc") or "") != EXCHANGE_DESC:
            continue
        reward = bean_reward(row)
        if reward is not None:
            picked.append((row, reward))
    picked.sort(key=lambda pair: as_int(pair[0].get("exchangeRate")), reverse=True)
    return picked


def progress(name: str, done: int, limit: int) -> str:
    if limit > 1:
        return f"{name}({done}/{limit})"
    return name


class ApplianceClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.coins = 0
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, PAGE, headless="接口会被判定为 403"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        t = str(int(time_ms()))
        text = compact(body)
        client = "apple" if "iPhone" in self.user_agent or "iPad" in self.user_agent else "android"
        h5st = self._bridge.sign(
            function_id,
            text,
            H5ST_APP,
            APPID,
            client,
            self.profile.client_version,
            t,
        )
        area = self.profile.area or ""
        return {
            "functionId": function_id,
            "body": text,
            "appid": APPID,
            "loginType": "2",
            "area": area,
            "gpsArea": area,
            "client": client,
            "osVersion": self.profile.os_version,
            "networkType": self.profile.network_type or "wifi",
            "d_model": self.profile.d_model,
            "d_brand": self.profile.d_brand,
            "screen": self.profile.screen or "440*956",
            "openudid": self.profile.openudid or self.uuid,
            "clientVersion": self.profile.client_version,
            "ext": compact({
                "activityId": "01647428",
                "pageId": "5484560",
                "moduleId": 116046674,
                "encodeActivityId": PAGE_ID,
                "babelChannel": "ttt2",
            }),
            "t": t,
            "x-api-eid-token": self.eid_token,
            "h5st": h5st,
        }

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        data = page_call(
            self._bridge,
            self.cookie,
            function_id,
            API,
            lambda: self._form(function_id, body),
            self.retries,
        )
        code = str(data.get("code"))
        msg = str(data.get("msg") or data.get("message") or "")
        if code not in ("0", "200"):
            raise ApiError(f"{function_id}失败: code={code} msg={msg}", code, data)
        return data

    def note(self, title: str, amount: int, msg: str = "") -> None:
        if amount > 0:
            self.coins += amount
            print(f"{title}：金币 x{amount}")
            return
        if msg and msg not in ("success", "任务完成", "成功"):
            print(f"{title}：{msg}")
            return
        print(f"{title}：已完成")

    def reward(self, data: Dict[str, Any]) -> Tuple[int, str, Dict[str, Any]]:
        body = inner(data)
        msg = str(body.get("msg") or data.get("msg") or "")
        sub = str(body.get("subCode") or "0")
        amount = as_int(body.get("rewardsDetail")) if as_int(body.get("rewardsType"), REWARD_COIN) == REWARD_COIN else 0
        if sub not in ("0", "200"):
            return 0, msg or f"subCode={sub}", body
        return amount, msg, body

    def tasks(self) -> List[Dict[str, Any]]:
        data = self.call("home.zzj.MyPage.queryInteractiveInfo", {
            "encryptProjectId": PROJECT,
            "sourceCode": SOURCE,
            "ext": {
                "needNum": 50,
                "rewardEncryptAssignmentId": REWARD_ID,
                "assistEncryptAssignmentId": ASSIST_ID,
                "rewardEncryptNewAssignmentId": NEW_REWARD_ID,
                "assistInfoFlag": 4,
                "assistNum": 5,
            },
        })
        return assignments(data)

    def finish(
        self,
        assignment_id: str,
        item_id: str,
        action: Optional[int] = None,
        jump_url: str = "",
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "encryptAssignmentId": assignment_id,
            "itemId": item_id,
            "encryptProjectId": PROJECT,
        }
        if action is not None:
            body["actionType"] = action
        if jump_url and action == ACTION_START:
            body["ext"] = {"jumpUrl": jump_url}
        return self.call("home.zzj.DoTask.finishTask", body)

    def prizes(self, body: Dict[str, Any], title: str) -> Optional[Dict[str, Any]]:
        try:
            return self.call("home.zzj.DoTask.exchangePrizes", body)
        except ApiError as exc:
            if CLOSED_MSG in str(exc):
                print(f"{title}：{CLOSED_MSG}")
                return None
            raise

    def browse_item(
        self,
        title: str,
        assignment_id: str,
        item_id: str,
        jump_url: str,
        wait: int,
        done: int,
    ) -> int:
        for attempt in range(2):
            amount, msg, body = self.reward(self.finish(assignment_id, item_id, ACTION_START, jump_url))
            sub = str(body.get("subCode") or "0")
            counted = as_int(body.get("completionCnt"), done)
            if amount > 0 or (sub in ("0", "200") and counted > done):
                self.note(title, amount, msg)
                return max(counted, done + 1)
            if "未领取" in msg or (sub not in ("0", "1", "2", "200") and msg not in CLAIMED_MSG and "领取" not in msg):
                print(f"{title}：{msg or f'subCode={sub}'}")
                return done
            pause(wait + BROWSE_EXTRA, title)
            amount, msg, body = self.reward(self.finish(assignment_id, item_id, ACTION_DO))
            if "时间不足" in msg and attempt == 0:
                print(f"{title}：浏览时间不足，重新领取")
                continue
            counted = as_int(body.get("completionCnt"), done + (1 if amount or msg in ("success", "任务完成", "成功") else 0))
            self.note(title, amount, msg)
            return counted
        return done

    def sign(self, rows: List[Dict[str, Any]]) -> None:
        state = inner(self.call("home.zzj.MyPage.querySignInTask", {}))
        dates = state.get("signInDates") if isinstance(state.get("signInDates"), list) else []
        today = datetime.now(EARNINGS_TZ).strftime("%Y-%m-%d")
        if today in [str(item) for item in dates]:
            print("签到：已完成")
            return
        row = next((item for item in rows if as_int(item.get("assignmentType")) == TYPE_SIGN), None)
        if row is None or finished(row):
            print("签到：已完成")
            return
        ext = row.get("ext") if isinstance(row.get("ext"), dict) else {}
        sign = ext.get("sign") if isinstance(ext.get("sign"), dict) else {}
        item_id = str(sign.get("itemId") or "1")
        amount, msg, _body = self.reward(self.finish(str(row.get("encryptAssignmentId") or ""), item_id))
        self.note("签到", amount, msg)

    def do_tasks(self, rows: List[Dict[str, Any]]) -> None:
        for row in rows:
            kind = as_int(row.get("assignmentType"))
            if kind not in TASK_TYPES:
                continue
            if str(row.get("encryptAssignmentId") or "") == ASSIST_ID:
                continue
            name = assignment_name(row)
            limit = as_int(row.get("assignmentTimesLimit"))
            done = as_int(row.get("completionCnt"))
            if finished(row):
                self.note(titled(ACTION[kind], progress(name, done, limit)), 0)
                continue
            ext = row.get("ext") if isinstance(row.get("ext"), dict) else {}
            wait = as_int(ext.get("waitDuration"))
            outer = as_int(ext.get("outerTaskType"))
            countdown = kind == TYPE_BROWSE and (wait > 0 or outer in COUNTDOWN_OUTER)
            need = max(0, limit - done) if limit else len(todo_items(row))
            for item in todo_items(row)[:need]:
                item_id = str(item.get("itemId") or "")
                if not item_id:
                    continue
                title = titled(ACTION[kind], progress(item_name(item, name), done + 1, limit))
                assignment_id = str(row.get("encryptAssignmentId") or "")
                if countdown:
                    done = self.browse_item(
                        title,
                        assignment_id,
                        item_id,
                        str(item.get("url") or ""),
                        wait,
                        done,
                    )
                    continue
                amount, msg, body = self.reward(self.finish(assignment_id, item_id))
                done = as_int(body.get("completionCnt"), done + (1 if amount or msg in ("success", "任务完成", "成功") else 0))
                self.note(title, amount, msg)

    def gold(self) -> int:
        state = inner(self.call("home.zzj.MyPage.myGold", {"encryptProjectId": PROJECT}))
        mine = state.get("myGold") if isinstance(state.get("myGold"), dict) else {}
        return as_int(mine.get("num"))

    def exchange(self, rows: List[Dict[str, Any]]) -> None:
        picked = exchange_rows(rows)
        if not picked:
            print("兑换：没有京豆")
            return
        balance = self.gold()
        for row, reward in picked:
            name = str(reward.get("rewardName") or assignment_name(row))
            title = f"兑换 {name}"
            if finished(row):
                self.note(title, 0)
                continue
            if row.get("canParticipation") is False:
                print(f"{title}：不可兑换")
                continue
            if as_int(reward.get("reachUpperLimit")) == 1:
                print(f"{title}：已兑完")
                continue
            cost = as_int(row.get("exchangeRate"))
            if balance < cost:
                print(f"{title}：金币不足")
                continue
            data = self.prizes({
                "encryptAssignmentId": str(row.get("encryptAssignmentId") or ""),
                "actionType": 2,
                "encryptProjectId": PROJECT,
            }, title)
            if data is None:
                return
            body = inner(data)
            msg = str(body.get("msg") or data.get("msg") or "")
            sub = str(body.get("subCode") or "0")
            if sub not in ("0", "200"):
                print(f"{title}：{msg or f'subCode={sub}'}")
                continue
            beans = as_int(body.get("rewardsDetail")) if as_int(body.get("rewardsType")) == REWARD_BEAN else 0
            spent = as_int(body.get("increUsedScore"), cost)
            balance = max(0, balance - spent)
            if beans > 0:
                self.beans += beans
                print(f"{title}：京豆🥔 x{beans}")
            else:
                print(f"{title}：已完成")

    def draw(self, rows: List[Dict[str, Any]]) -> None:
        row = next((item for item in rows if str(item.get("assignmentDesc") or "") == LOTTERY_DESC), None)
        if row is None:
            row = next((item for item in rows if str(item.get("encryptAssignmentId") or "") == REWARD_ID), None)
        if row is None:
            print("抽奖：没有抓抓机")
            return
        limit = as_int(row.get("assignmentTimesLimit")) or 5
        done = as_int(row.get("completionCnt"))
        if finished(row):
            self.note(f"抽奖({done}/{limit})", 0)
            return
        cost = as_int(row.get("exchangeRate")) or 20
        balance = self.gold()
        assignment_id = str(row.get("encryptAssignmentId") or REWARD_ID)
        for _round in range(DRAW_LIMIT):
            if done >= limit:
                break
            if balance < cost:
                print(f"抽奖({done}/{limit})：金币不足")
                return
            title = f"抽奖({done + 1}/{limit})"
            data = self.prizes({
                "encryptAssignmentId": assignment_id,
                "encryptProjectId": PROJECT,
            }, title)
            if data is None:
                return
            amount, msg, body = self.reward(data)
            spent = as_int(body.get("increUsedScore"), cost)
            previous = done
            done = as_int(body.get("completionCnt"), done)
            balance = max(0, balance - spent + amount)
            self.note(f"抽奖({done or previous + 1}/{limit})", amount, msg)
            if "不足" in msg:
                return
            if done <= previous and amount <= 0:
                return

    def run(self) -> None:
        try:
            try:
                opened = inner(self.call("home.zzj.DoTask.validOpen", {"actionType": 2}))
                if opened.get("switchOpen") is False:
                    print("活动未开启")
                    return
                rows = self.tasks()
                self.sign(rows)
                rows = self.tasks()
                self.do_tasks(rows)
                rows = self.tasks()
                self.exchange(rows)
                if datetime.now(EARNINGS_TZ).hour >= 20:
                    rows = self.tasks()
                    self.draw(rows)
                else:
                    print("抽奖：晚上八点后执行")
            except (ApiError, H5stError) as exc:
                text = str(exc)
                if "火爆" in text:
                    raise
                print(f"任务失败，跳过该账号: {exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：金币 x{self.coins}")
            save_script_earnings(self.cookie, self.beans)
            self.close()


def time_ms() -> int:
    return int(datetime.now(EARNINGS_TZ).timestamp() * 1000)


def main() -> None:
    run_main(
        lambda cookie: ApplianceClient(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
