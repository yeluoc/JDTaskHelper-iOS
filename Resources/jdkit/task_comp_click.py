# -*- coding: utf-8 -*-
"""babel 楼层 comp_data 一类的「点商品攒进度领京豆」。导入名是 task_comp_click。

1. 查进度  comp_data_load                    h5st appId=6541b  返回 0040030200002 是没开通，先 fnCode=open
2. 点商品  在页面里点商品卡片，页面自己上报点击，约 1 秒后进度加 1
3. 领取    comp_data_interact fnCode=receive  h5st appId=50b20  rewardStandardKind=BEAN 的 beanNum 是京豆

表单 appid=pageBrowse，只有 functionId、body、h5st、x-api-eid-token。
token 是楼层脚本里正式环境的值，actKey 优先读页面，读不到用传入的值。

进度没有单独的接口。楼层脚本只查进度和领奖，服务端按这个页面的商品点击记数：
点瀑布流商品卡片时页面向 uranus.jd.com 上报 Babel_FlexCubePro，json_param.suburl 是商品地址。
ccc-x.jd.com/dsp/nc 只是广告位商品的计费点击，不带它的商品一样加进度，单独请求它不加进度。
页面要在写入 Cookie 之后再打开，否则是未登录的商品流。上报里的 pin 取自 Cookie 的 pwdt_id，
JD_COOKIE 只有 pt_key 和 pt_pin，所以点之前把 pt_pin 写成 pwdt_id，不带 pin 的点击不加进度。
签名和请求从活动页面里的浏览器发出。
在用的脚本：jd_lsxd.py（刮京豆频道点商品）。
"""

import json
import re
from typing import Any, Dict

import requests

from proxy_pool import pool
from account_common import pause
from edge_bridge import REQUEST_GAP_SECONDS, EdgeBridge, H5stError
from task_common import as_int
from task_plus import API, message_of, signed_json

APPID = "pageBrowse"
H5ST_APPID = {
    "comp_data_load": "6541b",
    "comp_data_interact": "50b20",
}
NOT_OPENED = "0040030200002"
MAX_CLICKS = 6

ACT_KEY = re.compile(r'"actKey"\s*:\s*"(guek[^"]+)"')
PT_PIN = re.compile(r"pt_pin=([^;\s]+)")

# 进度只认信息流商品点击（Babel_FlexCubePro）。卡片是 .masonryCard 里的 intelligentFeed，
# 可点的是 data-type=block 的 babel-pointer。价格的 ￥ 和数字分在两个节点里，不能按整段价格文字找。
# 调试接口的触摸在隐藏窗口里不返回，所以在页面里对这块调 click()。
# 商品流是滚动后才加载的，没有第 index 张时先等一会。
CLICK_CARD = r"""(async () => {
  const index = __INDEX__;
  const find = () => Array.from(document.querySelectorAll(
    '.masonryCard .intelligentFeed .babel-pointer[data-type="block"]'
  )).filter((el) => {
    const rect = el.getBoundingClientRect();
    return rect.width >= 80 && rect.height >= 80;
  });
  let cards = find();
  for (let i = 0; i < 16 && cards.length <= index; i++) {
    window.scrollTo(0, document.documentElement.scrollHeight);
    await new Promise((resolve) => setTimeout(resolve, 500));
    cards = find();
  }
  if (cards.length <= index) return { total: cards.length, clicked: false };
  const card = cards[index];
  card.scrollIntoView({ block: 'center' });
  await new Promise((resolve) => setTimeout(resolve, 800));
  const rect = card.getBoundingClientRect();
  let target = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height * 0.35);
  if (!target || !card.contains(target)) target = card;
  target.click();
  return { total: cards.length, clicked: true };
})()"""


def product_beans(data: Dict[str, Any]) -> int:
    """楼层领取结果。奖励种类是 BEAN 的 beanNum 就是京豆。"""
    total = 0
    rows = (data.get("data") or {}).get("rewardInfoList") or []
    if not isinstance(rows, list):
        return 0
    for row in rows:
        if not isinstance(row, dict) or str(row.get("rewardStandardKind") or "") != "BEAN":
            continue
        info = row.get("beanInfo") or {}
        total += as_int(info.get("beanNum"))
    return total


class ProductClick:
    """一个账号做一遍点商品。run 返回领到的京豆。"""

    def __init__(
        self,
        bridge: EdgeBridge,
        account: Any,
        page: str,
        marker: str,
        token: str,
        act_key: str,
        retries: int,
    ):
        self.bridge = bridge
        self.account = account
        self.page = page
        self.marker = marker
        self.token = token
        self.act_key = act_key
        self.retries = retries

    def run(self) -> int:
        self.bridge.goto(self.page, self.marker)
        self._read_act_key()
        state = self._state()
        if state["status"] != 1 and state["current"] < state["threshold"]:
            state = self._click_products(state)
        if state["status"] == 1 and state["receive_key"]:
            return self._receive(state["receive_key"])
        if state["current"] >= state["threshold"]:
            print("点击 商品：已完成")
            return 0
        print(f"点击 商品({state['current']}/{state['threshold']})：进度不够")
        return 0

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        eid_token = self.account.eid_token

        def build(body_text: str, _t: str, h5st: str) -> Dict[str, str]:
            return {
                "appid": APPID,
                "functionId": function_id,
                "body": body_text,
                "h5st": h5st,
                "x-api-eid-token": eid_token,
            }

        url = f"{API}/client.action?functionId={function_id}"
        return signed_json(
            self.bridge,
            self.account.cookie,
            self.retries,
            url,
            function_id,
            body,
            H5ST_APPID[function_id],
            APPID,
            build,
        )

    def _read_act_key(self) -> None:
        try:
            posted = pool.attempt(lambda: self.bridge.browser_post(self.page, {}, self.account.cookie, "GET"))
        except (H5stError, requests.RequestException):
            return
        matched = ACT_KEY.search(str(posted.get("text") or "").replace("\\/", "/"))
        if matched:
            self.act_key = matched.group(1)

    def _click_products(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """一张一张点卡片，每点一张查一次进度。点到的不是商品就不加进度，接着点下一张。"""
        # 查进度的请求已经把 Cookie 写进浏览器。这里重新打开，页面才是登录后的。
        self._write_pin()
        self.bridge.goto(self.page, self.marker)
        pause(REQUEST_GAP_SECONDS)
        for index in range(MAX_CLICKS):
            if state["status"] == 1 or state["current"] >= state["threshold"]:
                break
            before = state["current"]
            try:
                clicked = self.bridge.eval_js(CLICK_CARD.replace("__INDEX__", str(index)))
            except H5stError as exc:
                print(f"点击 商品：{exc}")
                break
            if not isinstance(clicked, dict) or not clicked.get("clicked"):
                print("点击 商品：页面上没有可点的商品")
                break
            pause(REQUEST_GAP_SECONDS)
            self._stay_on_page()
            state = self._state()
            if state["current"] > before:
                print(f"点击 商品({state['current']}/{state['threshold']})：已完成")
        return state

    def _write_pin(self) -> None:
        """页面上报点击时的 pin 取自 Cookie 里的 pwdt_id。只有 pt_key 和 pt_pin 时上报不带账号，进度不加。"""
        matched = PT_PIN.search(self.account.cookie)
        if not matched:
            return
        cookie = f"pwdt_id={matched.group(1)}; path=/; domain=.jd.com; Secure"
        try:
            self.bridge.eval_js(f"(() => {{ document.cookie = {json.dumps(cookie)}; return true; }})()")
        except H5stError as exc:
            print(f"点击 商品：账号没有写进页面 {exc}")

    def _stay_on_page(self) -> None:
        """点到的卡片如果把页面带走了，回到活动页。"""
        try:
            href = str(self.bridge.eval_js("location.href") or "")
        except H5stError:
            href = ""
        if self.marker not in href:
            self.bridge.goto(self.page, self.marker)
            pause(REQUEST_GAP_SECONDS)

    def _state(self) -> Dict[str, Any]:
        data = self._load()
        if str(data.get("errorCode") or "") == NOT_OPENED:
            self.call(
                "comp_data_interact",
                {
                    "token": self.token,
                    "fnCode": "open",
                    "commParams": {},
                    "bizParams": {"actKey": self.act_key},
                },
            )
            data = self._load()
        detail = data.get("data") or {}
        items = detail.get("rewardProgressItems") or []
        item = items[0] if isinstance(items, list) and items else {}
        if not isinstance(item, dict):
            item = {}
        return {
            "current": as_int(detail.get("totalProgressValue")),
            "threshold": max(as_int(item.get("progressThreshold"), 2), 1),
            "status": as_int(item.get("progressStatus")),
            "receive_key": str(item.get("rewardReceiveKey") or ""),
        }

    def _load(self) -> Dict[str, Any]:
        return self.call(
            "comp_data_load",
            {
                "token": self.token,
                "commParams": {},
                "bizParams": {"actKey": self.act_key},
            },
        )

    def _receive(self, receive_key: str) -> int:
        data = self.call(
            "comp_data_interact",
            {
                "token": self.token,
                "fnCode": "receive",
                "commParams": {},
                "bizParams": {"receiveKey": receive_key, "actKey": self.act_key},
            },
        )
        beans = product_beans(data)
        if beans:
            print(f"点击 商品：京豆🥔 x{beans}")
            return beans
        text = message_of(data)
        if "已" in text:
            print("点击 商品：已完成")
            return 0
        print(f"点击 商品：{text or '没有京豆'}")
        return 0
