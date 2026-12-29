# -*- coding: utf-8 -*-
"""weGame 游戏中心页面签到。导入名是 task_wegame。

1. 首页  weGameHome     h5st appId=101aa  signMainVo.currentStatus=1 才是可签
2. 签到  weGameLottery  h5st appId=730a6  status=1，奖励在 awardVo，awardName=BEAN 时 awardGivenNumber 是京豆

表单 appid=wegame-hub、loginWQBiz=wegame，带设备字段、wg-sdk-token 和 ext（pageUrl 是活动页去掉参数）。
client 按 UA 取 ios 或 android。签名和请求从活动页面里的浏览器发出。
在用的脚本：jd_joyyj.py（JOY 游记）、jd_zddd.py（种豆得豆）、jd_hdyx.py（互动游戏）。
"""

from typing import Any, Dict

from account_common import require_wg_token
from edge_bridge import EdgeBridge
from task_common import as_int, compact
from task_plus import API, message_of, signed_json

APPID = "wegame-hub"
H5ST_APPID = {
    "weGameHome": "101aa",
    "weGameLottery": "730a6",
}
SIGN_PENDING = 1


def wegame_call(
    bridge: EdgeBridge,
    account: Any,
    retries: int,
    page: str,
    function_id: str,
    body: Dict[str, Any],
) -> Dict[str, Any]:
    require_wg_token(account.profile)
    client = "ios" if "iphone" in account.user_agent.lower() or account.profile.d_brand.lower() == "iphone" else "android"
    profile = account.profile

    def build(body_text: str, t: str, h5st: str) -> Dict[str, str]:
        ext = {
            "appType": "jdapp",
            "systemType": "ios" if client == "ios" else "android",
            "bigScreen": False,
            "x-api-eid-token": account.eid_token,
            "wg-sdk-token": account.wg_token,
            "pageUrl": page.split("?", 1)[0],
        }
        return {
            "functionId": function_id,
            "body": body_text,
            "t": t,
            "appid": APPID,
            "client": client,
            "clientVersion": profile.client_version,
            "platform": "3",
            "loginType": "2",
            "loginWQBiz": "wegame",
            "h5st": h5st,
            "x-api-eid-token": account.eid_token,
            "uuid": account.uuid,
            "build": profile.build,
            "screen": profile.screen or "440*956",
            "networkType": "wifi",
            "d_brand": profile.d_brand,
            "d_model": profile.d_model,
            "lang": "zh_CN",
            "osVersion": profile.os_version,
            "partner": "-1",
            "wg-sdk-token": account.wg_token,
            "ext": compact(ext),
            "cthr": "1",
        }

    url = f"{API}/api?functionId={function_id}"
    return signed_json(
        bridge,
        account.cookie,
        retries,
        url,
        function_id,
        body,
        H5ST_APPID[function_id],
        APPID,
        build,
        with_t=True,
        client=client,
        client_version=profile.client_version,
    )


def wegame_sign(
    bridge: EdgeBridge,
    account: Any,
    retries: int,
    page: str,
    marker: str,
    link_id: str,
    channel: str,
    name: str,
) -> int:
    """首页可签才签到，返回领到的京豆。"""
    bridge.goto(page, marker)
    home = wegame_call(
        bridge,
        account,
        retries,
        page,
        "weGameHome",
        {
            "envType": 1,
            "linkId": link_id,
            "babelChannel": channel,
            "customEntranceFlag": 1,
        },
    )
    sign = ((home.get("data") or {}).get("signMainVo") or {})
    status = as_int(sign.get("currentStatus"), -1)
    if status != SIGN_PENDING:
        print(f"签到 {name}：已完成")
        return 0
    data = wegame_call(
        bridge,
        account,
        retries,
        page,
        "weGameLottery",
        {"envType": 1, "linkId": link_id, "status": 1, "markStr": ""},
    )
    award = (data.get("data") or {}).get("awardVo") or {}
    if not data.get("success"):
        print(f"签到 {name}：{message_of(data) or '失败'}")
        return 0
    if str(award.get("awardName") or "") != "BEAN":
        title = str(award.get("awardTitle") or "不是京豆")
        print(f"签到 {name}：{title}")
        return 0
    beans = as_int(award.get("awardGivenNumber"))
    if beans:
        print(f"签到 {name}：京豆🥔 x{beans}")
        return beans
    print(f"签到 {name}：已完成")
    return 0
