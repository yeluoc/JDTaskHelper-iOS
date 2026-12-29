# -*- coding: utf-8 -*-
"""种豆得豆页面：首页、气泡、收取，以及同一页面上的 ap 接口。导入名是 task_plant。

数据来自 Fiddler 抓包 种豆得豆任务.har、Stream 抓包 种豆得豆领豆.har（2026-11-12）
和 种豆得豆瓜分京豆.har（2026-11-16）。业务请求都在 api.m.jd.com。

1. 首页  plantBeanIndex       POST /  appid=signed_wh5  h5st appId=d246a
2. 气泡  plantBeanBubbleInfo  POST /  appid=signed_wh5  不签 h5st
3. 收取  cultureBean          POST /  appid=signed_wh5  h5st appId=6a216
4. 助力  plantHelpShare       POST /  appid=signed_wh5  h5st appId=c1728
5. 瓜分  receivedBean         POST /  appid=signed_wh5  h5st appId=d4a66

这几个接口的表单没有 t，签名里也不带。任务和守护豆田给的收获值先变成首页上的气泡，
cultureBean 收一次才进成长值。成功是 code 为 0，data.growth 是收完后的成长值，
prizeInfoNew 是顺带发的优惠券，不计入收益。开着 Fiddler 时 cultureBean 一直返回 411「活动太火爆」。
收获值只累计 cultureBean 收进成长值的气泡数量。
ap 接口（任务、守护豆田）走 /api?functionId=，表单见 utils/task_ap.py。
签名和请求都从活动页面里的浏览器发出。
在用的脚本：jd_zddd.py（种豆得豆）、jd_shdt.py（守护豆田）。
"""

import time
from typing import Any, Dict, List, Optional

from account_common import apply_device, carried_earnings
from edge_bridge import ApiError, EdgeBridge
from task_common import as_int, compact
from task_plus import device_eid, message_of
import task_ap

API_HOST = "https://api.m.jd.com"
PAGE_ID = "4Gck3RiwkxFEyA9ztVmQ2zwqjNRr"
PAGE = f"https://pro.m.jd.com/mall/active/{PAGE_ID}/index.html"
PAGE_URL = f"{PAGE}?source=baibaoxiang&babelChannel=ttt24&linkTag=zhongdoudedou"

PLANT_H5ST = {
    "plantBeanIndex": "d246a",
    "cultureBean": "6a216",
    "plantHelpShare": "c1728",
    "receivedBean": "d4a66",
}
PLANT_SOURCE = {"monitor_source": "plant_m_plant_index"}
# 夹在 monitor_source 和 version 中间。收取是 plant_index，瓜分京豆是 receivedBean。
PLANT_REFER = {
    "cultureBean": "plant_index",
    "receivedBean": "receivedBean",
}
# 上期可领瓜分京豆。6 是已经领过。
AWARD_READY = "5"
PLANT_VERSION = {"version": "9.2.4.6", "busiVersion": "2", "appType": 1}

ROUND_CURRENT = "2"


def wide_screen(screen: str) -> str:
    """种豆接口的 screen 是「高*宽」，和 ap 接口的「宽*高」相反。"""
    parts = screen.split("*")
    if len(parts) == 2 and as_int(parts[0]) < as_int(parts[1]):
        return f"{parts[1]}*{parts[0]}"
    return screen


def harvest_line(title: str, amount: int) -> str:
    return f"{title}：收获值🟢 x{amount}" if amount else f"{title}：已完成"


class PlantClient:
    """一个账号一个种豆页面。子类在 FORM_APPID、H5ST_APPID 里补自己的 ap 接口。"""

    FORM_APPID: Dict[str, str] = dict(task_ap.FORM_APPID)
    H5ST_APPID: Dict[str, str] = dict(task_ap.H5ST_APPID)

    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans, _, _, self.harvest = carried_earnings()
        self.last_index: Dict[str, Any] = {}
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, PAGE_URL, headless="收取收获值会被判定为火爆"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    # 种豆接口

    def _plant_form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        profile = self.profile
        body_text = compact(body)
        form = {
            "functionId": function_id,
            "appid": "signed_wh5",
            "body": body_text,
            "ext": compact({"prstate": "0"}),
            "uemps": "0-2-999",
            "client": "ios",
            "uuid": self.uuid,
            "clientVersion": profile.client_version,
            "d_model": profile.d_model,
            "d_brand": profile.d_brand,
            "osVersion": profile.os_version,
            "eid": device_eid(self.eid_token),
            "networkType": "wifi",
            "screen": wide_screen(profile.screen or "440*956"),
            "partner": "",
            "openudid": self.openudid,
            "adid": "",
        }
        if function_id in PLANT_H5ST:
            form["h5st"] = self._bridge.sign(
                function_id,
                body_text,
                PLANT_H5ST[function_id],
                "signed_wh5",
                "ios",
                profile.client_version,
                "",
            )
            form["x-api-eid-token"] = self.eid_token
        return form

    def plant(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        refer_name = PLANT_REFER.get(function_id)
        refer = {"monitor_refer": refer_name} if refer_name else {}
        full = {**body, **PLANT_SOURCE, **refer, **PLANT_VERSION}
        return task_ap.page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"{API_HOST}/",
            lambda: self._plant_form(function_id, full),
            self.retries,
            http_prefix=f"{function_id} ",
        )

    def index(self) -> Dict[str, Any]:
        body = {"wxHeadImgUrl": "", "shareUuid": "", "channel": "baibaoxiang", "plantUpdateV1": "v1"}
        data = self.plant("plantBeanIndex", body)
        if str(data.get("code")) != "0":
            raise ApiError(f"查询种豆失败: {data.get('errorMessage') or message_of(data) or data.get('code')}")
        inner = data.get("data")
        self.last_index = inner if isinstance(inner, dict) else {}
        return data

    def current_round(self) -> Dict[str, Any]:
        data = self.index()
        rounds = (data.get("data") or {}).get("roundList") or []
        for row in rounds:
            if isinstance(row, dict) and str(row.get("roundState")) == ROUND_CURRENT:
                return row
        raise ApiError("查询种豆失败: 没有本期")

    def bubbles(self, round_id: str) -> List[Dict[str, Any]]:
        data = self.plant("plantBeanBubbleInfo", {"roundId": round_id})
        if str(data.get("code")) != "0":
            raise ApiError(f"查询气泡失败: {data.get('errorMessage') or message_of(data) or data.get('code')}")
        rows = (data.get("data") or {}).get("bubbleInfos") or []
        return [row for row in rows if isinstance(row, dict) and row.get("nutrientsType")]

    def collect(self, round_id: str) -> str:
        """收掉全部气泡，数量记进 self.harvest。返回最后一次成功收取后的成长值，没收到返回空。"""
        growth = ""
        for row in self.bubbles(round_id):
            name = str(row.get("name") or row.get("nutrientsType"))
            body = {"roundId": round_id, "nutrientsType": str(row.get("nutrientsType"))}
            data = self.plant("cultureBean", body)
            if str(data.get("code")) == "0":
                growth = str((data.get("data") or {}).get("growth") or growth)
                amount = as_int(row.get("nutrNum"))
                self.harvest += amount
                print(harvest_line(f"收取 {name}", amount))
            else:
                print(f"收取 {name}：{data.get('errorMessage') or message_of(data) or data.get('code')}")
        return growth

    def receive_beans(self, announce_done: bool) -> None:
        """领 awardState 为 5 的上期瓜分京豆。领到的数量记进 self.beans。"""
        ready = [
            row
            for row in (self.last_index.get("roundList") or [])
            if isinstance(row, dict) and str(row.get("awardState")) == AWARD_READY and row.get("roundId")
        ]
        if not ready:
            if announce_done:
                print("瓜分京豆：已完成")
            return
        for row in ready:
            name = str(row.get("dateDesc") or "瓜分京豆")
            data = self.plant("receivedBean", {"roundId": str(row.get("roundId"))})
            inner = data.get("data") if isinstance(data.get("data"), dict) else {}
            if str(data.get("code")) == "0" and "awardBean" in inner:
                beans = as_int(inner.get("awardBean"))
                self.beans += beans
                print(f"瓜分 {name}：京豆🥔 x{beans}" if beans else f"瓜分 {name}：已完成")
            else:
                print(f"瓜分 {name}：{data.get('errorMessage') or message_of(data) or data.get('code')}")

    # ap 接口

    def ext_extra(self, function_id: str) -> Optional[Dict[str, Any]]:
        """表单 ext 里 pageUrl 后面多带的字段。"""
        return None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        t = str(int(time.time() * 1000))
        appid = self.FORM_APPID[function_id]
        if function_id in self.H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                self.H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                t,
            )
        else:
            h5st = "null"
        return task_ap.ap_form(
            self, function_id, body, t, appid, h5st, PAGE, ext_extra=self.ext_extra(function_id)
        )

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
