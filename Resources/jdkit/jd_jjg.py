# -*- coding: utf-8 -*-
'''
new Env('家居馆');
27 16 * * * jd_jjg.py
版本：20261119
'''
"""
家居馆签到、添加楼层和浏览领豆。

数据来自 Fiddler 抓包 家具馆.har（2026-11-19）。
页面 https://pro.m.jd.com/mall/active/2H8G6a7JecjqHH3t1ZWSoJjPtziP/index.html
babelChannel=ttt327。浏览任务先打开会场，等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

添加楼层是 hc_fixed_floor_addFloorPreTask、hc_fixed_floor_addFloorSendPrize，不签 h5st。
预检 data 为 true 再领奖。奖品名称是京豆才计入。

分享助力要好友，这次抓包没有助力请求，跳过。
完成和领奖从家居馆页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, Optional

import requests

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError
from proxy_pool import HotSkip, ProxyError, pool
from task_common import BEAN, as_int, compact, print_gain
from task_jxzy import JxzyActivity

PAGE_ID = "2H8G6a7JecjqHH3t1ZWSoJjPtziP"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId="
    + PAGE_ID
    + "&babelChannel=ttt327"
)
CRAFT_ID = "69ae8eb86a31c802e19f9f8f"
TTT_ID = "ttt327"
# 3 是浏览会场。
BROWSE_TYPES = {3}

API = "https://api.m.jd.com/api"
FLOOR_KEY = "28d7b03b76854ea6b7466052e99e5b21"
FLOOR_EXT = {
    "activityId": "01341504",
    "pageId": "6531715",
    "moduleId": 133774993,
    "encodeActivityId": PAGE_ID,
    "babelChannel": TTT_ID,
}


def app_client(user_agent: str) -> str:
    if "android" in (user_agent or "").lower():
        return "android"
    return "apple"


class JiajuActivity(JxzyActivity):
    def run(self) -> None:
        try:
            self.add_floor()
            self.do_sign()
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def add_floor(self) -> None:
        ready = self.floor_call("hc_fixed_floor_addFloorPreTask")
        if ready is None:
            return
        if not ready.get("success"):
            print(f"添加楼层：{ready.get('msg') or ready.get('code')}")
            return
        if ready.get("data") is not True:
            print("添加楼层：已完成")
            return
        claimed = self.floor_call("hc_fixed_floor_addFloorSendPrize")
        if claimed is None:
            return
        if not claimed.get("success"):
            print(f"添加楼层：{claimed.get('msg') or claimed.get('code')}")
            return
        prize = claimed.get("data") or {}
        if not isinstance(prize, dict):
            prize = {}
        beans = as_int(prize.get("prizeValue")) if str(prize.get("prizeName") or "") == BEAN else 0
        self.beans += beans
        print_gain("添加楼层", beans)

    def floor_call(self, function_id: str) -> Optional[Dict[str, Any]]:
        profile = self.profile
        form = {
            "functionId": function_id,
            "body": compact({"addFloorBusinessLineKey": FLOOR_KEY}),
            "appid": "home-marketing",
            "loginType": "2",
            "client": app_client(self.user_agent),
            "osVersion": profile.os_version,
            "networkType": profile.network_type or "wifi",
            "d_model": profile.d_model,
            "d_brand": profile.d_brand,
            "openudid": self.openudid or self.uuid,
            "clientVersion": profile.client_version,
            "ext": compact(FLOOR_EXT),
            "t": str(int(time.time() * 1000)),
        }
        if profile.screen:
            form["screen"] = profile.screen
        area = str(profile.area or "").replace("-", "_")
        if area:
            form["area"] = area
            form["gpsArea"] = area
        headers = {
            "User-Agent": self.user_agent,
            "Referer": self.page,
            "Origin": "https://pro.m.jd.com",
            "Cookie": self.cookie,
        }
        try:
            resp = pool.post(API, params=form, headers=headers, timeout=self.timeout)
        except (HotSkip, ProxyError):
            raise
        except requests.RequestException as exc:
            print(f"添加楼层：{exc}")
            return None
        try:
            data = resp.json()
        except ValueError:
            print("添加楼层：响应不是 JSON")
            return None
        if not isinstance(data, dict):
            print("添加楼层：响应格式异常")
            return None
        return data


def main() -> None:
    run_main(
        lambda cookie: JiajuActivity(cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, open_venue=True).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
