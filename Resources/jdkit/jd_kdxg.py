# -*- coding: utf-8 -*-
'''
new Env('快递小哥');
18 9 * * * jd_kdxg.py
版本：20261120
'''
"""
微信小程序京东快递小哥：签到、领券浏览、抽奖。

数据来自 Fiddler 抓包 快递小哥.har（2026-11-19）。
活动页在小程序 web-view 里，接口不签 h5st。身份是微信 unionId。
抽奖页请求头带 ptkey（这个号的 pt_key）、lanlv-key（unionId）和 tenantid。
小程序接口的头是 ptKey、lanlv-key、tenantId、mpVersion。
先用 ptKey 调 pinLoginVerify，返回的 pin 要和当前号一致。
活动编号 10104009。页面上的任务：

1. 加入活动  POST /jingxiaoge/lottery/join
2. 签到查询  POST /jingxiaoge/lottery/signInData    signInToday 为真是今天已签
3. 签到      POST /jingxiaoge/lottery/signIn        jingBeanNum 是京豆，另给抽奖次数
4. 领券浏览  POST /jingxiaoge/lottery/triggerPrecisionFission   type=10
             GET  /jingxiaoge/marketing/linkToNewPrecisionMarketing
             再查 join，viewPrecisionMarketingPageNum 大于 0 就领取
5. 领取次数  POST /jingxiaoge/lottery/collect       type 见下面
6. 抽奖      POST /jingxiaoge/lottery/draw          直到 remainingLotteryNum 为 0

collect 的 type：5 寄快递，9 邀请好友入群，10 领券浏览，11 邀请福利。
2 进群，4 邀请好友，6 邀请入群，7 分享朋友圈。
寄快递要真的下单。这次抓包没有下单，也没有拉粉页的浏览提交。
次数已经大于 0 就领取。领券浏览没做时按抓包把 type 10 交上去。
抽奖 lotteryType=6 是京豆，数量用 lotteryNum。优惠券和现金不累计。

请求走代理池的普通 HTTPS。unionId 从账号缓存读。
环境变量 KDXG_UNIONID 可写成 pt_pin=unionId，用 & 或换行分隔，写上后记进这个号的缓存。
"""

import os
import re
from typing import Any, Dict, Optional
from urllib.parse import unquote

from account_common import carried_earnings, current_profile, run_entry, run_main, save_profile, save_script_earnings
from edge_bridge import ApiError, request_json
from proxy_pool import pool
from task_common import as_int, print_gain

H5 = "https://qiwei-front.jdl.com"
API = "https://jingxiaoge-api-out.jdl.com"
ACTIVITY_ID = "10104009"
TENANT = "wwb68b4ed8517964e4"
MP_VERSION = "1.3.99"
# 京豆奖品。名称是「2京豆」，数量在 lotteryNum。
BEAN_TYPE = 6
MAX_DRAW = 20
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.80(0x1800503d) "
    "NetType/WIFI Language/zh_CN miniProgram/wxe96c8d344fc0b1d6"
)
UNION_RE = re.compile(r"o[A-Za-z0-9_-]{10,40}")

# 次数已经在 join 里时直接领取。领券浏览另外可以提交。
PENDING = (
    (2, "groupNum", "进群"),
    (4, "inviteNum", "邀请好友"),
    (5, "orderNum", "寄快递"),
    (6, "zfInviteToGroupNum", "邀请入群"),
    (7, "pyqInviteToGroupNum", "分享朋友圈"),
    (9, "viewFansFissionPageNum", "邀请好友入群"),
    (11, "viewInviteWelfarePageNum", "邀请福利"),
)


def env_union_ids() -> Dict[str, str]:
    raw = os.environ.get("KDXG_UNIONID", "")
    found: Dict[str, str] = {}
    for part in re.split(r"[&\r\n,]+", raw):
        pin, sep, union_id = part.strip().partition("=")
        if not sep:
            continue
        pin = unquote(pin.strip())
        union_id = union_id.strip()
        if pin and UNION_RE.fullmatch(union_id):
            found[pin] = union_id
    return found


def account_union_id(pin: str) -> str:
    profile = current_profile()
    union_id = env_union_ids().get(unquote(pin), "") or profile.union_id.strip()
    if not UNION_RE.fullmatch(union_id):
        return ""
    if union_id != profile.union_id:
        profile.union_id = union_id
        save_profile(profile)
    return union_id


class CourierLottery:
    def __init__(self, cookie: str):
        self.cookie = cookie
        profile = current_profile()
        self.pin = unquote(profile.pt_pin)
        self.pt_key = profile.pt_key.strip()
        self.union_id = account_union_id(self.pin)
        self.beans, _, _, _ = carried_earnings()
        self.state: Dict[str, Any] = {}

    def run(self) -> None:
        try:
            if not self.verify_pin() or not self.join():
                return
            self.sign()
            self.claim_pending()
            self.browse_coupon()
            self.draw_all()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)

    def headers(self, h5: bool, referer: str) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "User-Agent": UA,
            "Referer": referer,
            "lanlv-key": self.union_id,
        }
        if h5:
            headers["ptkey"] = self.pt_key
            headers["tenantid"] = TENANT
            headers["Origin"] = H5
        else:
            headers["ptKey"] = self.pt_key
            headers["tenantId"] = TENANT
            headers["mpVersion"] = MP_VERSION
        return headers

    def call(self, label: str, url: str, body: Optional[Dict[str, Any]] = None, query: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        h5 = url.startswith(H5)
        referer = H5 + "/" if h5 else "https://servicewechat.com/wxe96c8d344fc0b1d6/171/page-frame.html"

        def send(_attempt: int):
            headers = self.headers(h5, referer)
            if body is None:
                posted = pool.get(url, params=query, headers=headers, timeout=15, plain=True)
            else:
                posted = pool.post(url, json=body, headers=headers, timeout=15, plain=True)
            return getattr(posted, "status_code", 0), getattr(posted, "text", "")

        return request_json(label, send, 3, network_retry=False)

    def ok(self, data: Dict[str, Any], label: str) -> Optional[Dict[str, Any]]:
        if str(data.get("code")) != "0":
            print(f"{label}：{data.get('msg') or data.get('code')}")
            return None
        res = data.get("res")
        return res if isinstance(res, dict) else {}

    def remember(self, info: Optional[Dict[str, Any]]) -> None:
        if not isinstance(info, dict):
            return
        self.state.update(info)

    def verify_pin(self) -> bool:
        data = self.call(
            "京东登录",
            API + "/jingxiaoge/syyy/pinLogin/pinLoginVerify",
            query={"ptKey": self.pt_key},
        )
        if str(data.get("code")) != "0":
            print(f"京东登录：{data.get('msg') or data.get('code')}")
            return False
        pin = data.get("res")
        if isinstance(pin, dict):
            pin = pin.get("pin") or ""
        pin = unquote(str(pin or "")).strip()
        if pin and pin != self.pin:
            print(f"京东登录：这个 pt_key 对应 {pin}")
            return False
        return True

    def join(self) -> bool:
        data = self.call(
            "加入活动",
            H5 + "/jingxiaoge/lottery/join",
            {"activityId": ACTIVITY_ID, "unionId": self.union_id, "noShowLoading": True},
        )
        if str(data.get("code")) == "999":
            print("加入活动：活动已结束")
            return False
        info = self.ok(data, "加入活动")
        if info is None:
            return False
        self.remember(info)
        return True

    def sign(self) -> None:
        data = self.call(
            "签到查询",
            H5 + "/jingxiaoge/lottery/signInData",
            {"unionId": self.union_id, "activityId": ACTIVITY_ID, "noShowLoading": True},
        )
        info = self.ok(data, "签到查询")
        if info is None:
            return
        self.remember(info)
        if info.get("signInToday"):
            print(f"签到 每日签到：已完成，连续 {as_int(info.get('continuousSignInDays'))} 天")
            return
        done = self.call(
            "签到",
            H5 + "/jingxiaoge/lottery/signIn",
            {"unionId": self.union_id, "activityId": ACTIVITY_ID},
        )
        signed = self.ok(done, "签到")
        if signed is None:
            return
        self.remember(signed)
        beans = as_int(signed.get("jingBeanNum"))
        if beans:
            self.beans += beans
        print_gain("签到 每日签到", beans)

    def claim(self, task_type: int, name: str) -> None:
        data = self.call(
            "领取 " + name,
            H5 + "/jingxiaoge/lottery/collect",
            {"activityId": ACTIVITY_ID, "unionId": self.union_id, "type": task_type},
        )
        info = self.ok(data, "领取 " + name)
        if info is None:
            return
        if info.get("successFlag") is False:
            print(f"领取 {name}：{info.get('msg') or '失败'}")
            return
        self.remember(info)
        print_gain("领取 " + name, 0)

    def claim_pending(self) -> None:
        for task_type, field, name in PENDING:
            if as_int(self.state.get(field)) > 0:
                self.claim(task_type, name)

    def browse_coupon(self) -> None:
        if as_int(self.state.get("viewPrecisionMarketingPageNum")) > 0:
            self.claim(10, "领取快递优惠券")
            return
        if self.state.get("marketingViewFlag"):
            print("浏览 领取快递优惠券：已完成")
            return
        opened = self.call(
            "浏览领券",
            API + "/jingxiaoge/lottery/triggerPrecisionFission",
            {"type": 10, "unionId": self.union_id, "activityId": ACTIVITY_ID},
        )
        if self.ok(opened, "浏览 领取快递优惠券") is None:
            return
        self.call(
            "领券页",
            API + "/jingxiaoge/marketing/linkToNewPrecisionMarketing",
            query={"unionId": self.union_id},
        )
        print_gain("浏览 领取快递优惠券", 0)
        if not self.join():
            return
        if as_int(self.state.get("viewPrecisionMarketingPageNum")) > 0:
            self.claim(10, "领取快递优惠券")

    def draw_all(self) -> None:
        for _ in range(MAX_DRAW):
            if as_int(self.state.get("remainingLotteryNum")) <= 0:
                return
            data = self.call(
                "抽奖",
                H5 + "/jingxiaoge/lottery/draw",
                {"activityId": ACTIVITY_ID, "unionId": self.union_id, "noShowLoading": True},
            )
            if str(data.get("code")) == "999":
                print("抽奖：活动已结束")
                return
            info = self.ok(data, "抽奖")
            if info is None:
                return
            before = as_int(self.state.get("remainingLotteryNum"))
            self.remember(info)
            name = str(info.get("lotteryName") or "抽奖")
            beans = as_int(info.get("lotteryNum")) if as_int(info.get("lotteryType")) == BEAN_TYPE else 0
            if beans:
                self.beans += beans
            print_gain("抽奖 " + name, beans)
            if as_int(info.get("remainingLotteryNum")) >= before:
                return


def start(cookie: str) -> None:
    pin = unquote(current_profile().pt_pin)
    if not account_union_id(pin):
        print(f"账号 {pin} 缺少 unionId，跳过")
        return
    CourierLottery(cookie).run()


def main() -> None:
    run_main(
        start,
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError),
        fail_type=ApiError,
        notice=(
            "每个号填写自己抓到的微信 unionId。请求体里的 shareUnionId 是分享人的，不取。\n"
            "怎么抓：微信打开京东快递小哥，进抽奖页点一次签到。"
            "抓 qiwei-front.jdl.com 的 /jingxiaoge/lottery/signIn 或 /jingxiaoge/lottery/join，"
            "请求体里的 unionId 就是。同一份抓包 Cookie 里的 pt_pin 对上这个号。\n"
            "环境变量 KDXG_UNIONID：pt_pin=unionId，用 & 或换行分隔。"
            "不填则用账号缓存里的 unionId。写上后记进这个号的缓存。"
            "也可以在这个号的配置里写 unionId=。"
        ),
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError))
