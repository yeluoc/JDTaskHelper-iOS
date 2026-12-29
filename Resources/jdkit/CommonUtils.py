# -*- coding: utf-8 -*-
"""
通用助力。不是单独脚本，供其他脚本调用。
只做好友服务器下发的任务：author_tasks 按活动链接用 runner_for() 选方法。不读环境变量，不自己互助。

荣耀京东自营旗舰店「邀请入会领100京豆」。

数据来自 荣耀邀请领豆.har（2026-11-26）。
页面 https://crmcjyy-isv.isvjcloud.com/prod/cc/interaction/v2/10006/，模板在下一段路径上，1001 和 1002 都走这一套。
业务在同一域名 /prod/cc/interaction/v2/api，请求体和返回的 data 用固定 AES-128-CBC。
密钥 Hd5W5ONsYKmGm9QA，向量 2JjUvJEAsA2Yog==。不签 h5st。

1. 登录票  api.m.jd.com 的 isvObfuscator。活动页里叫 requestIsvToken，source 是 01。
2. 登录    POST /user/login
   换 pinToken。后面的请求带 Pin-Token、Shop-Id、Activity-Id、Activity-Type、Template-Code、isvToken。
3. 助力    POST /{活动类型}/openCard/doTask
   body 带下发的 shareId。code 200 是成功，页面提示助力成功。每个号只能入会一次。
   店铺号、活动号、活动类型都从下发的活动链接取。链接没有店铺号就不入会、不助力。
   失败原因里有关注或会员，按 关注加会员.har 先关注再入会：getShopOpenCardInfo、bindWithVender，follow 为 1。
   渠道是 801 接活动类型。h5st appId=281e2，appid=pages_jd_com，用 node 签名后直接请求。
   关注并入会成功后再助力一次。手机号已绑在别的号上就停下，不重试。

现金大富翁。数据来自 现金大富翁.har（2026-11-30）。
页面 https://pro.m.jd.com/mall/active/6DipttdUvrj7rCDFH5aGfyknGrQ/index.html
下发的活动链接或助力码要带 inviterId 和 instanceId，就是分享链接上的邀请人和场次。

1. 预检    comp_data_interact  actFlowCode=preCheckHelp  appid=wechatcash  h5st appId=855a4
   canHelp 才继续。不能助力就用返回的原因停下，不再浏览。
2. 浏览    页面弹层 guestHelpTaskPopup 是 BROWSE_RTB，timeLimitSwitch 为 2。
   先 apStartTaskTime，等 timeLimitPeriod 秒再 apDoLimitTimeTask。这次是 6 秒。
   弹层上的 6 秒是自动跳转倒计时，计时从 apStartTaskTime 开始。
3. 确认    comp_data_interact  actFlowCode=getTaskHelpResult
   helpResultSuccess 才算助力成功。

店铺号、活动号从页面读。token、actKey 也从页面读。助力没有京豆，不记入收益。

邀请入会得豆。数据来自 邀请入会得豆.har（2026-12-01）。
页面 https://jingyun-rc.isvjcloud.com/mp_h5/pages/shareGift/shareGift1
下发的活动链接带 userId、id，邀请人是链接或助力码上的 inviterXid。

1. 登录票  isvObfuscator，地址用 https://m.jd.com。source 是 01。
2. 登录    POST /front/fans/login。后面的请求带 isvToken、jyXid，以及上一次返回的 nonce、ts、s。
3. 活动    POST /front/activity/loadFrontAct、/front/activity/loadShareSetting
   needFocusBeforeHelp 为 1 且还没关注，就 POST /front/activity/reportActionLog，actionType 是 favouriteShop。
   还要入会时 actionType 用 focusAndJoin。
4. 入会    店铺号、商家号用活动里的 user。getShopOpenCardInfo、bindWithVender，渠道 401。
5. 助力    POST /front/activity/postShareAward。带邀请人的 inviterAesXid 和 helpConfigs 里的 awardId。
   result.succ 才算助力成功。不能帮自己、已经助力过、好友已领完都停下。

福袋豆。数据来自 福袋豆.har、福袋豆2.har（2026-12-01）。
页面 https://lzkj-isv.isvjcloud.com/prod/cc/interactsaas/index
activityType 是 10057。下发的活动链接带 activityId，助力码是 shareUserId。福袋豆2 是从自己的口令进的，shareUserId 取这次 getUserId 的返回。

1. 登录票  isvObfuscator，地址用 https://m.jd.com。source 是 01。
2. 登录    POST /prod/cc/interactsaas/api/user-info/login。tokenPin 是登录票，带 activityId 和 shareUserId。
3. 自己的编号  POST /prod/cc/interactsaas/api/task/share/getUserId。和助力码相同就不助力。
4. 助力    POST /prod/cc/interactsaas/api/fudai/help，body 是 shareUserId。data 为 true 才算已完成。
   失败原因里有关注或会员时，用登录返回的店铺号按 关注加会员.har 关注并入会，然后再试一次。

邀新入会。数据来自 燕京邀请入会.har（2026-12-01）。
页面和福袋豆同一个 https://lzkj-isv.isvjcloud.com/prod/cc/interactsaas/index
activityType 是 10070。下发的活动链接带 activityId，助力码是 shareUserId。

福袋的 fudai/help、邀请入会得豆的 postShareAward 都不能完成这次助力。
登录和 getUserId 跟福袋豆一样。还没入会时，登录的 joinCode 是 1005。
先 POST /task/followShop/follow 关注店铺，再按 newOpenCardUrl 开卡，渠道用这条地址。
开卡是 getShopOpenCardInfo、bindWithVender，follow 为 1。请求从开卡页发出，用页面上的设备令牌。生日用 1980-01-01，ext 带活动编号和 venderType。
开完再登录进活动，POST /task/member/rank/getMember，isSuccess 为 1 才算记上助力。
已经入会时登录和 join/check 都是 1001，可以参加活动。这时 rank/getMember 的 isSuccess 为 0，页面提示助力失败，不算成功。
status 为 0 仍先关注再开卡。status 不是 0 时 joinCode 1004 只关注，1002、1003、1006 只开卡。
排行榜没有返回时再 POST /task/member/getMember，isSuccess 为 1 就不再做。
getUserId 失败且原因里有关注时，先 POST /task/followShop/follow，再取一次 getUserId。
还失败，或原因里有会员时，再用登录返回的店铺号按 关注加会员.har 关注并入会，再取一次 getUserId。
这次仍是会员等级不足，就继续 getMember 和开卡，不拿这句停下。
商家号、渠道优先用登录里的 newOpenCardUrl，没有就商家号等于店铺号、渠道 102。
助力没有京豆，不记入收益。

邀请关注店铺。数据来自 e6f3f4d4e2dcdf4252d68ae90132ac2d.har、9bf8c39f7c8e00e2ab11af3ae2d651c5.har（2026-12-10）。
页面和福袋豆同一个 https://lzkj-isv.isvjcloud.com/prod/cc/interactsaas/index
activityType 是 10068。下发的活动链接带 activityId，助力码是 shareUserId。
登录带 shareUserId。getUserId 和助力码相同就不助力。
成功的那次先是 joinCode 1005，未关注并且不是会员。
先 POST /task/followShop/follow，再按 newOpenCardUrl 入会，bindWithVender 的 follow 为 1。
开卡的 activityId 用 getShopOpenCardInfo 里 interestsInfo.activityId，店铺活动号只放 ext.activityId。
然后重新登录。进来时已经是 1001 的不算助力。
重新登录后先 getInviteInfo，再 POST /task/inviteFollowShop/follow。
data.flag 为 true 时提示「您已成功完成助力」。返回已经助力过该活动也算已完成，结果里带这句。joinCode 1001 只表示可以参加，不算助力。
进来时已经是 1001 的也要调这次关注接口，flag 不是 true 就不算。
1004 只关注，1002、1003、1006 只入会。不记入收益。

组队瓜分京豆。数据来自 组队得豆.har（2026-12-04）。
页面 https://crmcjyy-isv.isvjcloud.com/prod/cc/interaction/v2/10033/，模板在下一段路径上。
登录、加密和关注入会同上面的邀请入会领豆。下发的活动链接带 shopId、activityId、shareId、groupId。

1. 登录    POST /user/login。activityType 是 10033。
2. 进活动  getThreshold、getActivityBase、getActivityConfig、getNotice，再 POST /10033/activity，body 是 shareId。
3. 资格    followQualify 或 levelQualify 为 false，或门槛写着关注、会员，就按关注加会员先关注再入会。
4. 加入    POST /10033/doTask/doTask，body 带 shareId 和 groupId。code 200 才算已完成。
   自己的 shareId 和邀请人相同就不加入。队伍已满、邀请失效都停下。不记入收益。

店铺组队瓜分京豆。数据来自 fd5e8bb5960087426f7f903e7054ee8e.har（2026-12-09）。
页面 https://cjhydz-isv.isvjcloud.com/wxTeam/activity ，活动号是 activityId，助力码是 signUuid。一车 5 人。
登录票仍是 isvObfuscator。再 GET /customer/initPinToken 换 secretPin。
加入是 POST /wxTeam/saveMember。进场先 POST /dingzhi/common/followShopArray。
joinConfig 里 follow 为 0，或加入返回尚未关注，再 POST /wxActionCommon/newFollowShop，然后重新加入。
openCard 为 0，或返回不是会员，再入会。只缺一项就只做那一项。不记入收益。

登录票从京东页面里的浏览器去换。活动页域名发 isvObfuscator 会被拒绝。活动请求直接发。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import base64
import hashlib
import json
import random
import re
import string
import subprocess
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

import requests

from proxy_pool import ProxyError, pool
from account_common import (
    ACCOUNT_ATTEMPTS,
    NoAccounts,
    account_session,
    apply_device,
    check_login,
    pause,
    ready_accounts,
)
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, H5stError
from task_ap import FORM_APPID as AP_FORM
from task_ap import H5ST_APPID as AP_SIGN
from task_ap import ap_form, finish_task, page_call, start_task
from task_common import as_int, compact
from task_plus import signed_json


def assist_log(*args, **kwargs) -> None:
    """通用助力的过程。只有测试脚本打开 ASSIST_TRACE，并且本库 DEBUG_ASSIST 为 True 时才打印。"""
    if DEBUG_ASSIST and ASSIST_TRACE:
        print(*args, **kwargs)


# 测试脚本打开后，打印每次活动请求和返回。票、口令和 Cookie 不打印。
ASSIST_TRACE = False
_TRACE_HIDE = {
    "token",
    "tokenpin",
    "isvtoken",
    "pintoken",
    "cookie",
    "ptkey",
    "h5st",
    "envinfo",
    "reserveenvinfo",
    "sign",
}


def _trace_value(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "..."
    if isinstance(value, dict):
        shown: Dict[str, Any] = {}
        for key, item in value.items():
            name = str(key).lower().replace("_", "").replace("-", "")
            shown[str(key)] = "已隐藏" if name in _TRACE_HIDE else _trace_value(item, depth + 1)
        return shown
    if isinstance(value, list):
        return [_trace_value(item, depth + 1) for item in value[:40]]
    if isinstance(value, str) and len(value) > 800:
        return value[:800] + "…"
    return value


def assist_trace(title: str, request: Any = None, response: Any = None, status: Any = None) -> None:
    """测试脚本排查用。平时不打印。"""
    if not ASSIST_TRACE:
        return
    if isinstance(response, str) and response[:1] in ("{", "["):
        try:
            response = json.loads(response)
        except ValueError:
            pass
    print(f"---- {title}", flush=True)
    if request is not None:
        print("请求 " + json.dumps(_trace_value(request), ensure_ascii=False), flush=True)
    if response is not None or status is not None:
        head = f"返回 HTTP {status} " if status is not None else "返回 "
        print(head + json.dumps(_trace_value(response), ensure_ascii=False), flush=True)

# 通用助力的版本。请求好友服务器时带上，服务器按它决定能下发哪些活动链接。
# 格式是当天日期加序号，同一天再改就递增，例如 20261201.1、20261201.2。
ASSIST_VERSION = "20261218.1"
# 通用助力的过程开关。本库保持 True，打包分享库时写成 False。
# 普通脚本仍不打印。要看到过程，测试脚本还得把 ASSIST_TRACE 打开。
DEBUG_ASSIST = False
# 这个版本会做的活动。以后新增活动，在这里加链接前缀和对应方法。
HONOR_LINK = "https://crmcjyy-isv.isvjcloud.com/prod/cc/interaction/v2/10006/"
TEAM_LINK = "https://crmcjyy-isv.isvjcloud.com/prod/cc/interaction/v2/10033/"
WX_TEAM_LINK = "https://cjhydz-isv.isvjcloud.com/wxTeam/activity"
WX_TEAM_ORIGIN = "https://cjhydz-isv.isvjcloud.com"
CASH_LINK = "https://pro.m.jd.com/mall/active/6DipttdUvrj7rCDFH5aGfyknGrQ/"
CASH_PAGE = "https://pro.m.jd.com/mall/active/6DipttdUvrj7rCDFH5aGfyknGrQ/index.html"
CASH_APPID = "wechatcash"
CASH_API = "https://api.m.jd.com"
CASH_H5ST = {
    "comp_data_load": "993a7",
    "comp_data_interact": "855a4",
}
CASH_MARK = "6DipttdUvrj7rCDFH5aGfyknGrQ"
GIFT_LINK = "https://jingyun-rc.isvjcloud.com/mp_h5/pages/shareGift/shareGift1/"
GIFT_ORIGIN = "https://jingyun-rc.isvjcloud.com"
FUDAI_LINK = "https://lzkj-isv.isvjcloud.com/prod/cc/interactsaas/index/"
FUDAI_ORIGIN = "https://lzkj-isv.isvjcloud.com"
FUDAI_TYPE = "10057"
MEMBER_LINK = FUDAI_LINK + "?activityType=10070"
MEMBER_TYPE = "10070"
FOLLOW_LINK = FUDAI_LINK + "?activityType=10068"
FOLLOW_TYPE = "10068"
ACT_KEY = re.compile(r'"actKey"\s*:\s*"([A-Za-z0-9]+)"')
CASH_TOKEN = re.compile(r'"token"\s*:\s*"([A-Za-z0-9]{8,})"')
SUPPORTS = (HONOR_LINK, TEAM_LINK, WX_TEAM_LINK, CASH_LINK, GIFT_LINK, FUDAI_LINK, MEMBER_LINK, FOLLOW_LINK,)

# isvObfuscator 的 sv=111 签名串末尾这一段。页面里的 requestIsvToken 走京东 App，脚本用同一张票。
SIGN_KEY = "12aea658f76e453faf803d15c40a72e0"
AES_KEY = "Hd5W5ONsYKmGm9QA"
AES_IV = "2JjUvJEAsA2Yog=="
MEMBER_PAGE = "https://pages.jd.com/member/card"
MEMBER_APPID = "pages_jd_com"
MEMBER_H5ST = "281e2"
MEMBER_BIZ = "shopmember_m_jd_com"
MEMBER_KEY = "vygmwcxg14ui3jxw"
_ALPHABET = string.ascii_letters + string.digits
_AES_JS = r"""
const crypto = require("crypto");
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const key = Buffer.from(input.key, "utf8");
const iv = Buffer.from(input.iv, "utf8");
if (input.decrypt) {
  const decipher = crypto.createDecipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    decipher.update(Buffer.from(input.data, "base64")),
    decipher.final(),
  ]).toString("utf8"));
} else {
  const cipher = crypto.createCipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    cipher.update(Buffer.from(input.data, "utf8")),
    cipher.final(),
  ]).toString("base64"));
}
"""


def aes_box(data: str, decrypt: bool) -> str:
    """和页面 CryptoJS 一样：AES-128-CBC、PKCS7。密文是 base64。"""
    try:
        done = subprocess.run(
            ["node", "-e", _AES_JS],
            input=json.dumps({"data": data, "key": AES_KEY, "iv": AES_IV, "decrypt": decrypt}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError(f"加密失败: {exc}") from exc
    if done.returncode != 0 or not (done.stdout or ""):
        detail = (done.stderr or done.stdout or "").strip()
        raise ApiError(f"加密失败: {detail[:180]}")
    return done.stdout


def noise() -> str:
    """页面在每个请求体上拼 32 位随机串和当前毫秒。"""
    prefix = "".join(random.choice(_ALPHABET) for _ in range(32))
    return prefix + str(int(time.time() * 1000))


def activity_from_link(link: str) -> Dict[str, str]:
    """店铺号、活动号、活动类型都从下发的活动链接取。没有店铺号或活动号就报错。"""
    parts = urlsplit(str(link or "").strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("活动链接不对")
    query = parse_qs(parts.query)
    shop_id = (query.get("shopId") or [""])[0].strip()
    activity_id = (query.get("activityId") or [""])[0].strip()
    vender_id = (query.get("venderId") or [""])[0].strip() or shop_id
    segments = [item for item in parts.path.split("/") if item]
    activity_type = ""
    template_code = ""
    if "v2" in segments:
        index = segments.index("v2")
        if index + 2 < len(segments):
            activity_type = segments[index + 1]
            template_code = segments[index + 2]
    if not shop_id:
        raise ValueError("活动链接里没有店铺号")
    if not activity_id:
        raise ValueError("活动链接里没有活动号")
    if not activity_type.isdigit() or not template_code.isdigit():
        raise ValueError("活动链接里没有活动类型")
    return {
        "page": quote(parts.geturl(), safe=":/?#[]@!$&'()*+,;=%"),
        "origin": f"{parts.scheme}://{parts.netloc}",
        "api": f"{parts.scheme}://{parts.netloc}/prod/cc/interaction/v2/api",
        "shop_id": shop_id,
        "vender_id": vender_id,
        "activity_id": activity_id,
        "activity_type": activity_type,
        "template_code": template_code,
        "channel": "801" + activity_type,
    }


class HonorClient:
    def __init__(self, cookie: str, link: str):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        info = activity_from_link(link)
        self.page = info["page"]
        self.origin = info["origin"]
        self.api = info["api"]
        self.shop_id = info["shop_id"]
        self.vender_id = info["vender_id"]
        self.activity_id = info["activity_id"]
        self.activity_type = info["activity_type"]
        self.template_code = info["template_code"]
        self.channel = int(info["channel"])
        apply_device(self)
        self.token = ""
        self.pin_token = ""
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, "https://pro.m.jd.com/", headless="接口会被判定为失败"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _isv_token(self) -> str:
        body = json.dumps({"url": self.page, "id": ""}, separators=(",", ":"))
        plain = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": "wh5",
            "clientVersion": "1.0.0",
            "appid": "babelh5",
        }
        token = HonorClient._token_from(self, plain)
        if token:
            return token
        client = "apple"
        version = self.profile.client_version or "10.1.4"
        device = self.uuid or "".join(random.choice("0123456789abcdef") for _ in range(40))
        stamp = str(int(time.time() * 1000))
        signed_raw = "&".join(
            [
                "functionId=isvObfuscator",
                f"body={body}",
                f"uuid={device}",
                f"client={client}",
                f"clientVersion={version}",
                f"st={stamp}",
                "sv=111",
                SIGN_KEY,
            ]
        )
        signed = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": client,
            "clientVersion": version,
            "uuid": device,
            "st": stamp,
            "sv": "111",
            "sign": hashlib.md5(signed_raw.encode("utf-8")).hexdigest(),
        }
        token = HonorClient._token_from(self, signed)
        if token:
            return token
        raise ApiError("登录票获取失败")

    def _token_from(self, form: Dict[str, str]) -> str:
        posted = pool.attempt(
            lambda: self._bridge.browser_post(
                "https://api.m.jd.com/client.action?functionId=isvObfuscator",
                form,
                self.cookie,
            ),
            watch_hot=True,
        )
        text = str(posted.get("text") or "")
        status = int(posted.get("status") or 0)
        if status != 200 or not text:
            HonorClient._ticket_fail(self, status, None, text)
            return ""
        try:
            data = json.loads(text)
        except ValueError:
            HonorClient._ticket_fail(self, status, None, text)
            return ""
        if not isinstance(data, dict):
            HonorClient._ticket_fail(self, status, None, text)
            return ""
        token = str(data.get("token") or "")
        if not token and isinstance(data.get("data"), dict):
            token = str(data["data"].get("token") or "")
        if token.startswith("AA"):
            return token
        HonorClient._ticket_fail(self, status, data, text)
        return ""

    def _ticket_fail(self, status: int, data: Any, text: str) -> None:
        """换票失败时把京东的返回打出来。票本身不打印。"""
        if isinstance(data, dict):
            echo = str(data.get("echo") or data.get("message") or data.get("msg") or "")
            code = data.get("code")
            token = str(data.get("token") or "")
            if not token and isinstance(data.get("data"), dict):
                token = str(data["data"].get("token") or "")
            if token:
                assist_log(f"登录票格式不对: HTTP {status} code={code} 开头={token[:6]}", flush=True)
                return
            if echo or code not in (None, "", 0, "0"):
                assist_log(f"登录票没有返回: HTTP {status} code={code} {echo[:160]}", flush=True)
                return
        brief = " ".join(str(text or "").split())[:160]
        assist_log(f"登录票没有返回: HTTP {status} {brief}", flush=True)

    def _post(self, path: str, body: Dict[str, Any], *, with_noise: bool) -> Tuple[Any, str]:
        payload = dict(body)
        if with_noise:
            payload["x"] = noise()
        raw = aes_box(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), False)
        page = urlsplit(self.page)
        env = {
            "userAgent": self.user_agent,
            "url": page.netloc + page.path,
            "urlQStr": page.query,
            "language": "zh_CN",
            "browser": "applewebkit_chrome",
            "browserVersion": None,
            "os": "NA",
            "osVersion": "NA",
            "screenResolution": "956x440",
            "timezoneOffset": -8,
            "sessionStorage": "true",
            "localStorage": "true",
            "indexedDb": "true",
            "openDatabase": "false",
            "hardwareConcurrency": 4,
            "doNotTrack": "NA",
            "platform": "iPhone",
            "canvasFp": "",
            "webglFp": "",
            "fp": hashlib.md5((self.uuid or self.user_agent).encode("utf-8")).hexdigest(),
            "randomId": hashlib.md5(("honor:" + (self.uuid or "")).encode("utf-8")).hexdigest(),
        }
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json; charset=UTF-8",
            "Origin": self.origin,
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "isvtoken": self.token,
            "reserveflowtype": "1",
            "reserveisvtoken": self.token,
            "reserveenvinfo": base64.b64encode(
                json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).decode("ascii"),
            "reservejsversion": "1.0.0",
            "reserveclienttype": "h5",
        }
        if self.pin_token:
            headers["pin-token"] = self.pin_token
            headers["shop-id"] = self.shop_id
            headers["activity-id"] = self.activity_id
            headers["activity-type"] = self.activity_type
            headers["template-code"] = self.template_code

        def once():
            kwargs: Dict[str, Any] = {
                "headers": headers,
                "data": raw.encode("utf-8"),
                "timeout": 20,
                "allow_redirects": False,
            }
            proxies = pool.proxies()
            if proxies:
                kwargs["proxies"] = proxies
            session = requests.Session()
            url = self.api + path
            resp = session.post(url, **kwargs)
            # 业务码 302 的正文是 JSON，不是跳转。只有带 Location 的才重发 POST。
            for _ in range(3):
                code = int(resp.status_code or 0)
                loc = resp.headers.get("Location") or ""
                if code not in (301, 302, 303, 307, 308) or not loc:
                    break
                loc = urljoin(resp.url, loc)
                if urlsplit(loc).netloc != urlsplit(url).netloc:
                    break
                resp = session.post(loc, **kwargs)
            return resp

        resp = pool.attempt(once)
        text = resp.text or ""
        if int(resp.status_code or 0) != 200 or not text:
            assist_trace(path, payload, text, resp.status_code)
            loc = (resp.headers.get("Location") or "")[:180]
            brief = " ".join(text.split())[:120]
            extra = f" -> {loc}" if loc else (f" {brief}" if brief else "")
            raise ApiError(f"{path.rsplit('/', 1)[-1]}失败: HTTP {resp.status_code}{extra}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"响应不是 JSON: {text[:120]}")
        inner = data.get("data")
        if isinstance(inner, str) and inner:
            try:
                inner = json.loads(aes_box(inner, True))
            except (ValueError, ApiError) as exc:
                raise ApiError(f"响应解密失败: {exc}") from exc
            revealed = json.dumps({"code": data.get("code"), "message": data.get("message"), "data": inner}, ensure_ascii=False)
            if "火爆" in revealed and "火爆" not in text:
                if pool.watch(revealed):
                    return self._post(path, body, with_noise=with_noise)
        elif "火爆" in json.dumps(inner, ensure_ascii=False) and "火爆" not in text:
            if pool.watch(json.dumps(inner, ensure_ascii=False)):
                return self._post(path, body, with_noise=with_noise)
        message = str(data.get("message") or "")
        code = data.get("code")
        assist_trace(path, payload, {"code": code, "message": message, "data": inner}, resp.status_code)
        if code not in (200, "200"):
            if "火爆" in message:
                if pool.watch(text if "火爆" in text else message):
                    return self._post(path, body, with_noise=with_noise)
            return inner, message or "失败"
        pause(REQUEST_GAP_SECONDS)
        return inner, ""

    def login(self) -> None:
        self.token = self._isv_token()
        body = {
            "token": self.token,
            "source": "01",
            "activityType": self.activity_type,
            "templateCode": self.template_code,
            "activityId": self.activity_id,
            "shopId": self.shop_id,
            "uuid": self.uuid or "",
            "timestamp": int(time.time() * 1000),
        }
        info, message = self._post("/user/login", body, with_noise=False)
        if not isinstance(info, dict) or not info.get("pinToken"):
            raise ApiError(f"登录失败: {message or '没有 pinToken'}")
        self.pin_token = str(info.get("pinToken") or "")

    def enter(self) -> None:
        """进活动页。抓包里先拉这些接口，直接助力会被当成非法请求。"""
        for path in (
            "/common/getThreshold",
            "/common/getActivityBase",
            "/common/getActivityConfig",
            "/common/getNotice",
            f"/{self.activity_type}/getPrizes",
        ):
            _info, message = self._post(path, {}, with_noise=True)
            if message:
                assist_log(f"{path.rsplit('/', 1)[-1]}：{message}", flush=True)

    def _member_call(
        self,
        function_id: str,
        body: Dict[str, Any],
        *,
        appid: str,
        client: str,
        version: str,
        signed: bool,
        with_key: bool = False,
    ) -> Dict[str, Any]:
        """会员开卡。有浏览器时从开卡页发出，用页面上的设备令牌和网页 Cookie。"""
        body_text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        stamp = str(int(time.time() * 1000))
        area = self.profile.area or "12_978_4459_36521"
        form = {
            "functionId": function_id,
            "body": body_text,
            "t": stamp,
            "appid": appid,
            "clientVersion": version,
            "client": client,
            "area": area,
            "screen": self.profile.screen or "1320*2868",
            "uuid": "88888" if signed else (self.uuid or "88888"),
            "xAPIClientLanguage": "zh_CN",
            "realTimeArea": area,
            "clientQueryType": "member",
        }
        if with_key:
            form["x_app_key"] = MEMBER_KEY
        if self._bridge is not None:
            if not getattr(self, "_card_ready", False):
                self._bridge.goto(self._card_page(), "member/card")
                self._card_ready = True
            form["x-api-eid-token"] = self._bridge.eid()
            if signed:
                form["h5st"] = self._bridge.sign(
                    function_id, body_text, MEMBER_H5ST, appid, client, version, stamp
                )
            posted = pool.attempt(
                lambda: self._bridge.browser_post(
                    "https://api.m.jd.com/client.action",
                    {key: "" if value is None else str(value) for key, value in form.items()},
                    self.cookie,
                )
            )
            status = int(posted.get("status") or 0)
            text = str(posted.get("text") or "")
        else:
            if signed:
                from jd_h5st_app import H5stApp
                from jd_h5st_app import H5stError as NodeH5stError

                try:
                    form["h5st"] = H5stApp().sign(
                        function_id,
                        body_text,
                        appid,
                        MEMBER_H5ST,
                        client,
                        version,
                        MEMBER_PAGE,
                        True,
                    )
                except NodeH5stError as exc:
                    raise ApiError(f"{function_id}签名失败: {exc}") from exc
            if self.eid_token:
                form["x-api-eid-token"] = self.eid_token

            def once():
                headers = {
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Origin": "https://pages.jd.com",
                    "Referer": "https://pages.jd.com/",
                    "User-Agent": self.user_agent,
                    "Cookie": self.cookie,
                }
                kwargs: Dict[str, Any] = {"headers": headers, "data": form, "timeout": 20}
                proxies = pool.proxies()
                if proxies:
                    kwargs["proxies"] = proxies
                return requests.post("https://api.m.jd.com/client.action", **kwargs)

            resp = pool.attempt(once)
            status = int(resp.status_code or 0)
            text = resp.text or ""
        assist_trace(function_id, body, text, status)
        if status != 200 or not text:
            raise ApiError(f"{function_id}失败: HTTP {status} {text[:120]}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"{function_id}响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"{function_id}响应不是 JSON: {text[:120]}")
        return data

    def _card_page(self) -> str:
        """手机这次打开的开卡页。没有下发地址时按店铺号和渠道拼。"""
        url = str(getattr(self, "card_url", "") or "")
        if url.startswith("https://pages.jd.com/"):
            return url
        return "https://pages.jd.com/member/card?" + urlencode({
            "venderId": self.vender_id,
            "shopId": self.shop_id,
            "channel": self.channel,
            "venderType": "1",
        })

    def join_shop(self) -> Tuple[bool, str]:
        """不是店铺会员时，按加入会员.har 领卡。成功或本来已是会员返回 True。"""
        shop = {"shopId": self.shop_id, "venderId": self.vender_id, "channel": self.channel}
        opened = self._member_call(
            "getShopOpenCardInfo",
            {
                **shop,
                "payUpShop": True,
                "queryVersion": "10.5.2",
                "appid": "27004",
                "needSecurity": True,
                "bizId": MEMBER_BIZ,
            },
            appid=MEMBER_APPID,
            client="H5",
            version="9.2.0",
            signed=True,
        )
        activity = str(getattr(self, "member_activity_id", "") or "")
        card_id = _card_activity_id(opened if isinstance(opened, dict) else {})
        ext = {
            "channel": str(self.channel),
            "closeBtn": "0",
            "memberSceneType": "xview",
            "shopId": self.shop_id,
            "venderId": self.vender_id,
            "venderType": "1",
        }
        payload = {
            "venderId": self.vender_id,
            "shopId": self.shop_id,
            "bindByVerifyCodeFlag": 1,
            "liveId": "",
            "anchorId": "",
            "appid": "27004",
            "bizId": MEMBER_BIZ,
            "needSecurity": True,
            "registerExtend": {"v_birthday": "1980-01-01"},
            "writeChildFlag": 0,
            "follow": 1,
            "channel": self.channel,
            "ext": ext,
        }
        if card_id:
            payload["activityId"] = int(card_id) if card_id.isdigit() else card_id
        elif activity:
            payload["activityId"] = activity
        if activity:
            ext["activityId"] = activity
        bound = self._member_call(
            "bindWithVender",
            payload,
            appid=MEMBER_APPID,
            client="H5",
            version="9.2.0",
            signed=True,
            with_key=True,
        )
        message = str(bound.get("message") or bound.get("msg") or "")
        busi = str(bound.get("busiCode") if bound.get("busiCode") is not None else "")
        if busi in ("0",) or any(word in message for word in ("成功", "已是会员", "已经是会员", "已加入")):
            return True, "已完成" if busi in ("0",) or "成功" in message else message
        return False, message or "加入会员失败"

    def assist(self, share_id: str) -> Tuple[str, str]:
        status, message = self._assist_once(share_id)
        shop = {
            "shop_id": self.shop_id,
            "vender_id": self.vender_id,
            "channel": str(self.channel),
        }
        if status == "fail" and shop_gap(message) and follow_join(self, shop):
            status, message = self._assist_once(share_id)
        return status, message

    def _assist_once(self, share_id: str) -> Tuple[str, str]:
        self.enter()
        task_path = f"/{self.activity_type}/openCard/doTask"
        _info, message = self._post(task_path, {"shareId": share_id}, with_noise=True)
        if not message:
            return "ok", ""
        if any(word in message for word in ("上限", "已满", "足够")):
            return "full", message
        if any(word in message for word in ("失效", "不存在", "无效")):
            return "invalid", message
        return "fail", message


def shop_gap(message: str) -> bool:
    """失败原因要先关注或入会，才去补关注和加入会员。"""
    text = str(message or "")
    return any(word in text for word in ("关注", "会员", "加入"))


def _card_activity_id(opened: Dict[str, Any]) -> str:
    """开卡页返回的会员活动号。bindWithVender 的 activityId 用这个，不是店铺活动号。"""
    rows = opened.get("result") if isinstance(opened.get("result"), list) else []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rules = row.get("interestsRuleList") if isinstance(row.get("interestsRuleList"), list) else []
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            info = rule.get("interestsInfo") if isinstance(rule.get("interestsInfo"), dict) else {}
            activity_id = str(info.get("activityId") or "").strip()
            if activity_id.isdigit():
                return activity_id
    return ""


def open_card(owner: Any, shop: Dict[str, str]) -> Tuple[bool, str]:
    """按关注加会员.har 领卡。bindWithVender 的 follow 为 1，关注和入会一起做。"""
    member = HonorClient.__new__(HonorClient)
    member.cookie = owner.cookie
    member.profile = owner.profile
    member.user_agent = owner.user_agent
    member.uuid = owner.uuid
    member.eid_token = owner.eid_token
    member.shop_id = shop["shop_id"]
    member.vender_id = shop["vender_id"]
    member.channel = int(shop["channel"])
    member._bridge = getattr(owner, "_bridge", None)
    return member.join_shop()


def follow_join(owner: Any, shop: Dict[str, str]) -> bool:
    """关注并加入会员。成功才再试一次助力。"""
    if not shop.get("shop_id") or not str(shop.get("channel") or "").isdigit():
        assist_log("关注店铺：没有店铺号", flush=True)
        return False
    try:
        joined, note = open_card(owner, shop)
    except (ApiError, H5stError) as exc:
        joined, note = False, str(exc)
    if joined:
        assist_log("关注店铺：已完成", flush=True)
        assist_log(f"加入会员 {shop['shop_id']}：{note}", flush=True)
        return True
    assist_log(f"关注店铺：{note or '失败'}", flush=True)
    return False


def team_target(link: str, code: str) -> Dict[str, str]:
    """店铺、活动和这次要加入的队伍都从下发的链接取。助力码是 shareId。"""
    info = activity_from_link(link)
    if info["activity_type"] != "10033":
        raise ValueError("活动链接不是组队瓜分京豆")
    query = parse_qs(urlsplit(str(link or "")).query)
    share_id = str((query.get("shareId") or [""])[-1] or "").strip()
    group_id = str((query.get("groupId") or [""])[-1] or "").strip()
    raw = str(code or "").strip()
    if "|" in raw:
        left, right = raw.split("|", 1)
        share_id = left.strip() or share_id
        group_id = right.strip() or group_id
    elif raw:
        share_id = raw
    if not share_id or not group_id:
        raise ValueError("活动链接里没有队伍")
    info["share_id"] = share_id
    info["group_id"] = group_id
    return info


class TeamClient(HonorClient):
    """组队瓜分京豆。登录和关注入会跟邀请入会领豆同一套，加入战队走 doTask。"""

    def enter(self) -> None:
        self.base: Dict[str, Any] = {}
        for path in (
            "/common/getThreshold",
            "/common/getActivityBase",
            "/common/getActivityConfig",
            "/common/getNotice",
        ):
            info, message = self._post(path, {}, with_noise=True)
            if path.endswith("/getActivityBase") and isinstance(info, dict):
                self.base = info
            if message:
                assist_log(f"{path.rsplit('/', 1)[-1]}：{message}", flush=True)

    def _card_needed(self) -> bool:
        info = self.base if isinstance(getattr(self, "base", None), dict) else {}
        if info.get("followQualify") is False or info.get("levelQualify") is False:
            return True
        rows = info.get("thresholdResponseList") or []
        if not isinstance(rows, list):
            return False
        for item in rows:
            if not isinstance(item, dict) or item.get("thresholdStatus") not in (0, "0"):
                continue
            text = str(item.get("thresholdTitle") or "") + str(item.get("thresholdContent") or "")
            if shop_gap(text):
                return True
        return False

    def assist(self, share_id: str, group_id: str) -> Tuple[str, str]:
        status, message = self._join_once(share_id, group_id)
        shop = {
            "shop_id": self.shop_id,
            "vender_id": self.vender_id,
            "channel": str(self.channel),
        }
        if status == "fail" and shop_gap(message) and follow_join(self, shop):
            status, message = self._join_once(share_id, group_id)
        return status, message

    def _join_once(self, share_id: str, group_id: str) -> Tuple[str, str]:
        self.enter()
        own, _message = self._post(
            "/common/getShareConfig",
            {"url": self.page, "extra": {}},
            with_noise=True,
        )
        if isinstance(own, dict) and str(own.get("shareId") or "").strip() == share_id:
            return "self", "不能帮自己"
        if self._card_needed():
            shop = {
                "shop_id": self.shop_id,
                "vender_id": self.vender_id,
                "channel": str(self.channel),
            }
            follow_join(self, shop)
        _info, message = self._post(
            f"/{self.activity_type}/activity",
            {"shareId": share_id},
            with_noise=True,
        )
        if message and any(word in message for word in ("失效", "不存在", "无效")):
            return "invalid", message
        _info, message = self._post(
            f"/{self.activity_type}/doTask/doTask",
            {"shareId": share_id, "groupId": group_id},
            with_noise=True,
        )
        if not message:
            return "ok", ""
        if any(word in message for word in ("上限", "已满", "足够", "满员")):
            return "full", message
        if any(word in message for word in ("失效", "不存在", "无效")):
            return "invalid", message
        return "fail", message


WX_TEAM_AVATAR = (
    "https://img10.360buyimg.com/imgzone/jfs/t1/21383/2/6633/3879/"
    "5c5138d8E0967ccf2/91da57c5e2166005.jpg"
)


def wx_team_target(link: str, code: str) -> Dict[str, str]:
    """店铺组队。活动号和 signUuid 从链接取，助力码可以改掉链接上的 signUuid。"""
    parts = urlsplit(str(link or "").strip())
    if parts.scheme not in ("http", "https") or "wxteam/activity" not in parts.path.lower():
        raise ValueError("活动链接不是店铺组队")
    query = parse_qs(parts.query)
    activity_id = str((query.get("activityId") or [""])[-1] or "").strip()
    sign_uuid = str((query.get("signUuid") or [""])[-1] or "").strip()
    raw = str(code or "").strip()
    if raw:
        sign_uuid = raw
    shop_id = str((query.get("shopId") or [""])[-1] or "").strip()
    vender_id = str((query.get("venderId") or [""])[-1] or "").strip()
    if not activity_id or not sign_uuid:
        raise ValueError("活动链接里没有队伍")
    page = "%s/wxTeam/activity?activityId=%s&signUuid=%s" % (WX_TEAM_ORIGIN, activity_id, sign_uuid)
    if shop_id:
        page += "&shopId=" + shop_id
    if vender_id:
        page += "&venderId=" + vender_id
    return {
        "activity_id": activity_id,
        "sign_uuid": sign_uuid,
        "shop_id": shop_id,
        "vender_id": vender_id,
        "page": page,
    }


def _wx_channel(card: Dict[str, Any]) -> str:
    for key in ("newOpenCardLink", "openCardLink"):
        channel = str((parse_qs(urlsplit(str(card.get(key) or "")).query).get("channel") or [""])[-1] or "")
        if channel.isdigit():
            return channel
    return "801100"


class WxTeamClient:
    """cjhydz 店铺组队。一车 5 人，助力码是 signUuid。"""

    def __init__(self, cookie: str, target: Dict[str, str]):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        self.activity_id = target["activity_id"]
        self.sign_uuid = target["sign_uuid"]
        self.shop_id = target.get("shop_id") or ""
        self.vender_id = target.get("vender_id") or ""
        self.page = target["page"]
        self.origin = WX_TEAM_ORIGIN
        apply_device(self)
        self.secret_pin = ""
        self.pin_img = WX_TEAM_AVATAR
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, "https://pro.m.jd.com/", headless="接口会被判定为失败"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _keep(self, resp) -> None:
        """把活动页下发的会话写回 Cookie。shopInfo 会发 LZ_TOKEN，后面的请求要带上。"""
        raw = ""
        headers = getattr(resp, "headers", None)
        if headers is not None:
            raw = str(headers.get("set-cookie") or headers.get("Set-Cookie") or "")
        parts: Dict[str, str] = {}
        for piece in (self.cookie or "").split(";"):
            if "=" not in piece:
                continue
            key, value = piece.split("=", 1)
            key = key.strip()
            if key:
                parts[key] = value.strip()
        for line in raw.split("\n"):
            item = line.split(";", 1)[0].strip()
            if "=" not in item:
                continue
            key, value = item.split("=", 1)
            key = key.strip()
            if key and key.lower() not in ("expires", "path", "domain", "max-age", "samesite"):
                parts[key] = value.strip()
        jar = getattr(resp, "cookies", None)
        if jar is not None:
            for item in jar:
                name = str(getattr(item, "name", "") or "").strip()
                if name:
                    parts[name] = str(getattr(item, "value", "") or "")
        if parts:
            self.cookie = ";".join(f"{key}={value}" for key, value in parts.items())

    def _enter(self) -> None:
        """先打开活动页。没有这一页下发的会话，shopInfo 会回 HTTP 200 空正文。"""
        headers = {
            "Accept": "text/html,application/xhtml+xml",
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "Cookie": self.cookie,
        }
        resp = pool.get(self.page, headers=headers, timeout=20, plain=True)
        self._keep(resp)
        status = int(resp.status_code or 0)
        if status != 200:
            raise ApiError(f"活动页失败: HTTP {status}")
        if "LZ_TOKEN_KEY" not in self.cookie or "LZ_TOKEN_VALUE" not in self.cookie:
            raise ApiError("活动页没有下发会话")

    def _form(self, path: str, fields: Dict[str, str]) -> Tuple[Any, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": self.origin,
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "X-Requested-With": "XMLHttpRequest",
            "Cookie": self.cookie,
        }
        resp = pool.post(self.origin + path, headers=headers, data=fields, timeout=20, plain=True)
        self._keep(resp)
        text = resp.text or ""
        status = int(resp.status_code or 0)
        shown = {key: value for key, value in fields.items() if key.lower() not in ("pin", "buyerpin")}
        assist_trace(path, shown, text, status)
        if status != 200 or not text:
            note = text[:120] if text else "空正文"
            raise ApiError(f"{path.rsplit('/', 1)[-1]}失败: HTTP {status} {note}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"响应不是 JSON: {text[:120]}")
        if data.get("result") is True or data.get("isOk") is True:
            pause(REQUEST_GAP_SECONDS)
            return data.get("data"), ""
        message = str(data.get("errorMessage") or data.get("msg") or "失败")
        return data.get("data"), message

    def _open(self, url: str, query: Dict[str, str]) -> Tuple[Any, str]:
        headers = {
            "Accept": "application/json",
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "X-Requested-With": "XMLHttpRequest",
            "Cookie": self.cookie,
        }
        resp = pool.get(url, headers=headers, params=query, timeout=20, plain=True)
        self._keep(resp)
        text = resp.text or ""
        status = int(resp.status_code or 0)
        if status != 200 or not text:
            note = text[:120] if text else "空正文"
            raise ApiError(f"initPinToken失败: HTTP {status} {note}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict) or data.get("result") is not True:
            message = ""
            if isinstance(data, dict):
                message = str(data.get("errorMessage") or data.get("msg") or "")
            raise ApiError(message or "登录失败")
        pause(REQUEST_GAP_SECONDS)
        return data.get("data"), ""

    def login(self) -> None:
        self._enter()
        shop, message = self._form("/wxTeam/shopInfo", {"activityId": self.activity_id})
        if isinstance(shop, dict):
            self.shop_id = str(shop.get("sid") or self.shop_id or "").strip()
            self.vender_id = str(shop.get("userId") or self.vender_id or "").strip()
        elif message:
            raise ApiError(f"店铺信息失败: {message}")
        if not self.vender_id:
            raise ApiError("活动里没有商家号")
        self.token = HonorClient._isv_token(self)
        profile = self.profile
        ua = self.user_agent or ""
        info, _message = self._open(
            self.origin + "/customer/initPinToken",
            {
                "activityId": self.activity_id,
                "jdToken": self.token,
                "source": "01",
                "venderId": self.vender_id,
                "uuid": self.uuid or "",
                "clientTime": str(int(time.time() * 1000)),
                "fromType": "APP",
                "riskType": "1",
                "client": "iOS" if "iPhone" in ua or "iphone" in ua else "android",
                "clientVersion": profile.client_version or "16.1.90",
                "osVersion": profile.os_version or "",
                "model": profile.d_model or "",
                "userAgent": ua,
            },
        )
        secret = str((info or {}).get("secretPin") or "").strip() if isinstance(info, dict) else ""
        if not secret:
            raise ApiError("登录没有口令")
        self.secret_pin = secret
        user, _user_message = self._form(
            "/wxActionCommon/getUserInfo",
            {"pin": self.secret_pin, "activityId": self.activity_id},
        )
        image = ""
        if isinstance(user, dict):
            image = str(user.get("yunMidImageUrl") or "").strip()
        if image.startswith("http"):
            self.pin_img = image

    def _card(self) -> Dict[str, Any]:
        info, message = self._form(
            "/common/joinConfig/check",
            {
                "venderId": self.vender_id,
                "pin": self.secret_pin,
                "activityType": "100",
                "activityId": self.activity_id,
            },
        )
        if message and not isinstance(info, dict):
            return {}
        return info if isinstance(info, dict) else {}

    def _need_follow(self, card: Dict[str, Any], message: str) -> bool:
        if card.get("follow") in (0, "0"):
            return True
        return any(word in message for word in ("未关注", "还未关注", "尚未关注"))

    def _need_member(self, card: Dict[str, Any], message: str) -> bool:
        if card.get("openCard") in (0, "0"):
            return True
        return any(word in message for word in ("不是会员", "还不是店铺会员", "还不是会员"))

    def _shop_follow(self) -> str:
        """活动页一进来就关注。这一步失败不拦后面的 newFollowShop。"""
        try:
            _info, note = self._form(
                "/dingzhi/common/followShopArray",
                {
                    "venderIds": self.vender_id,
                    "pin": self.secret_pin,
                    "activityId": self.activity_id,
                    "type": "100",
                },
            )
        except ApiError as exc:
            assist_log(f"关注店铺：{exc}")
            return str(exc)
        return note or ""

    def _repair(self, card: Dict[str, Any], message: str) -> str:
        """缺关注就先关注，缺会员再入会。只缺一项就只做那一项。"""
        if self._need_follow(card, message):
            array_note = self._shop_follow()
            _info, note = self._form(
                "/wxActionCommon/newFollowShop",
                {
                    "activityId": self.activity_id,
                    "venderId": self.vender_id,
                    "buyerPin": self.secret_pin,
                    "activityType": "100",
                },
            )
            if note and array_note and not any(word in note for word in ("未关注", "还未关注", "尚未关注")):
                return note
            assist_log("关注店铺：已完成" if not note or not array_note else f"关注店铺：{note}")
        if self._need_member(card, message):
            shop = {
                "shop_id": self.shop_id or self.vender_id,
                "vender_id": self.vender_id,
                "channel": _wx_channel(card),
            }
            if not shop["shop_id"] or not str(shop["channel"]).isdigit():
                return "加入会员失败：没有店铺号"
            try:
                joined, note = open_card(self, shop)
            except (ApiError, H5stError) as exc:
                joined, note = False, str(exc)
            if not joined:
                assist_log(f"加入会员：{note or '失败'}")
                return note or "加入会员失败"
            assist_log(f"加入会员 {shop['shop_id']}：{note or '已完成'}")
        return ""

    def _content(self) -> Tuple[Any, str]:
        return self._form(
            "/wxTeam/activityContent",
            {"activityId": self.activity_id, "pin": self.secret_pin, "signUuid": self.sign_uuid},
        )

    def _own_team(self, info: Dict[str, Any]) -> bool:
        """活动页把打开的队伍编号原样放在 signUuid。自己的编号在 share 和 list 里，而且 pin 是本人。"""
        share = info.get("share") if isinstance(info.get("share"), dict) else {}
        rows = [share]
        own_list = info.get("list") or []
        if isinstance(own_list, list):
            rows.extend(item for item in own_list if isinstance(item, dict))
        for item in rows:
            code = str(item.get("signUuid") or "").strip()
            pin = str(item.get("pin") or "").strip()
            if code and code == self.sign_uuid and pin == self.secret_pin:
                return True
        return False

    def _save(self) -> Tuple[str, str]:
        info, message = self._content()
        if isinstance(info, dict) and self._own_team(info):
            return "self", "不能帮自己"
        if isinstance(info, dict):
            joined = (info.get("joinMap") or {}).get("memberList") or []
            if isinstance(joined, list):
                for item in joined:
                    if isinstance(item, dict) and str(item.get("pin") or "").strip() == self.secret_pin:
                        return "fail", "已经在队伍里"
        if message and any(word in message for word in ("失效", "不存在", "无效", "结束")):
            return "invalid", message
        _saved, message = self._form(
            "/wxTeam/saveMember",
            {
                "activityId": self.activity_id,
                "signUuid": self.sign_uuid,
                "pin": self.secret_pin,
                "pinImg": self.pin_img,
                "venderId": self.vender_id,
            },
        )
        if not message:
            return "ok", ""
        if any(word in message for word in ("上限", "已满", "满员", "足够")):
            return "full", message
        if any(word in message for word in ("失效", "不存在", "无效")):
            return "invalid", message
        if any(word in message for word in ("已经", "已加入", "已参加", "已参与")):
            return "fail", message
        return "fail", message

    def assist(self) -> Tuple[str, str]:
        card = self._card()
        self._shop_follow()
        if self._need_follow(card, "") or self._need_member(card, ""):
            note = self._repair(card, "")
            if note:
                return "fail", note
        status, message = self._save()
        if status == "fail" and (self._need_follow({}, message) or self._need_member({}, message)):
            note = self._repair({}, message)
            if note:
                return "fail", note
            status, message = self._save()
        return status, message


def wx_team_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的店铺组队。每个号加入这一条队伍一次，成功记一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "店铺组队瓜分京豆").strip() or "店铺组队瓜分京豆"
    if not code:
        assist_log("通用助力没有助力码")
        return 0
    if not link:
        assist_log("通用助力没有活动链接")
        return 0
    try:
        target = wx_team_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = WxTeamClient(profile.cookie, target)
            try:
                client.login()
                status, message = client.assist()
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def cash_ids(raw: str) -> Dict[str, str]:
    """从分享链接上取邀请人和场次。不是链接就没有。"""
    parts = urlsplit(str(raw or "").strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return {}
    query = parse_qs(parts.query)
    found: Dict[str, str] = {}
    for key in ("inviterId", "instanceId"):
        value = (query.get(key) or [""])[0].strip()
        if value:
            found[key] = value
    return found


def cash_page(link: str, code: str) -> str:
    """活动页带上下发的邀请人和场次。链接和助力码里谁有用谁的。"""
    found: Dict[str, str] = {}
    found.update(cash_ids(link))
    found.update(cash_ids(code))
    bare = str(code or "").strip()
    if "inviterId" not in found and bare and "://" not in bare and "&" not in bare:
        found["inviterId"] = bare
    if not found.get("inviterId"):
        raise ValueError("活动链接里没有邀请人")
    if not found.get("instanceId"):
        raise ValueError("活动链接里没有场次")
    return f"{CASH_PAGE}?{urlencode(found)}"


def page_source(html: str) -> str:
    text = str(html or "")
    if '"actKey"' in text:
        return text
    return text.replace('\\"', '"').replace("\\/", "/")


def json_object(text: str, start: int) -> str:
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return ""


def guest_task(html: str) -> Dict[str, Any]:
    """客态助力弹层里的浏览任务。没有弹层就是这次不用浏览。"""
    text = page_source(html)
    at = text.find('"popupCode":"guestHelpTaskPopup"')
    if at < 0:
        return {}
    info = text.find('"popupInfo":', at)
    if info < 0:
        return {}
    start = text.find("{", info)
    if start < 0:
        return {}
    try:
        parsed = json.loads(json_object(text, start))
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    task = parsed.get("taskDetailVO")
    return task if isinstance(task, dict) else {}


def cash_reason(data: Dict[str, Any]) -> str:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    for source in (inner, data):
        for key in ("reason", "message", "msg", "errMsg"):
            text = str(source.get(key) or "").strip()
            if text and text.lower() != "null":
                return text
    status = str(inner.get("status") or "").strip()
    return status


def cash_outcome(reason: str, ok: bool) -> str:
    if ok:
        return "ok"
    if any(word in reason for word in ("上限", "已满", "足够", "已助力", "已经助力", "助力过")):
        return "full"
    if any(word in reason for word in ("失效", "不存在", "无效", "结束")):
        return "invalid"
    return "fail"


class CashClient:
    """一个账号助力一次现金大富翁。先预检，能助力再按页面把浏览做满，最后确认。"""

    def __init__(self, cookie: str, page: str):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        self.page = page
        apply_device(self)
        self.token = ""
        self.act_key = ""
        self.task: Dict[str, Any] = {}
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, page, cookie, headless="接口会被判定为失败"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def load(self) -> None:
        bridge = self._bridge
        if bridge is None:
            raise ApiError("签名浏览器已关闭")
        bridge.goto(self.page, CASH_MARK)
        pause(REQUEST_GAP_SECONDS)
        posted = pool.attempt(lambda: bridge.browser_post(self.page, {}, self.cookie, "GET"))
        html = page_source(str(posted.get("text") or ""))
        matched = ACT_KEY.search(html)
        token = CASH_TOKEN.search(html)
        if not matched or not token:
            raise ApiError("活动页没有活动号")
        self.act_key = matched.group(1)
        self.token = token.group(1)
        self.task = guest_task(html)

    def comp(self, flow: str) -> Dict[str, Any]:
        bridge = self._bridge
        if bridge is None:
            raise ApiError("签名浏览器已关闭")
        body = {
            "token": self.token,
            "commParams": {},
            "bizParams": {
                "actKey": self.act_key,
                "openChannel": "jdAppHome",
                "actFlowCode": flow,
            },
            "fnCode": "invoke",
        }

        def build(body_text: str, _t: str, h5st: str) -> Dict[str, str]:
            return {
                "appid": CASH_APPID,
                "functionId": "comp_data_interact",
                "body": body_text,
                "h5st": h5st,
                "x-api-eid-token": self.eid_token,
            }

        url = (
            f"{CASH_API}/client.action?actFlowCode={flow}"
            "&functionId=comp_data_interact&proid=dongCashFission"
        )
        return signed_json(
            bridge,
            self.cookie,
            ACCOUNT_ATTEMPTS,
            url,
            "comp_data_interact",
            body,
            CASH_H5ST["comp_data_interact"],
            CASH_APPID,
            build,
        )

    def ap(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        bridge = self._bridge
        if bridge is None:
            raise ApiError("签名浏览器已关闭")

        def build() -> Dict[str, str]:
            stamp = str(int(time.time() * 1000))
            appid = AP_FORM[function_id]
            sign_id = AP_SIGN.get(function_id) or ""
            if not sign_id:
                raise ApiError(f"没有签名: {function_id}")
            signed = bridge.sign(
                function_id,
                compact(body),
                sign_id,
                appid,
                "ios",
                self.profile.client_version,
                stamp,
            )
            return ap_form(self, function_id, body, stamp, appid, signed, self.page)

        return page_call(
            bridge,
            self.cookie,
            function_id,
            f"{CASH_API}/api?functionId={function_id}",
            build,
            ACCOUNT_ATTEMPTS,
        )

    def browse(self) -> None:
        task = self.task
        item = browse_item(task)
        if item is None:
            raise ApiError("没有浏览任务")
        pipe = {}
        task_pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
        item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
        pipe.update(task_pipe)
        pipe.update(item_pipe)
        body: Dict[str, Any] = {
            "linkId": self.act_key,
            "taskId": task.get("id"),
            "itemId": quote(str(item.get("itemId") or ""), safe=""),
            "pipeExt": pipe,
            "channel": 4,
            "actFlowCode": "apStartTaskTime",
        }
        if "taskInsert" in item:
            body["taskInsert"] = bool(item.get("taskInsert"))
        start_task(self.ap, body)
        seconds = max(as_int(task.get("timeLimitPeriod")), 6)
        name = str(task.get("taskShowTitle") or "热卖商品推荐")
        assist_log(f"浏览 {name}，等{seconds}秒")
        finish_task(self.ap, self.act_key, seconds + 1, seconds + 1, flow_code=True)
        assist_log(f"浏览 {name}：已完成")

    def assist(self) -> Tuple[str, str]:
        self.load()
        checked = self.comp("preCheckHelp")
        inner = checked.get("data") if isinstance(checked.get("data"), dict) else {}
        if inner.get("canHelp") is not True:
            reason = cash_reason(checked) or "不能助力"
            return cash_outcome(reason, False), reason
        if self.task.get("taskFinished") is True:
            return "fail", "任务已完成无法进行任务助力"
        self.browse()
        result = self.comp("getTaskHelpResult")
        result_inner = result.get("data") if isinstance(result.get("data"), dict) else {}
        if result_inner.get("helpResultSuccess") is True:
            return "ok", ""
        reason = cash_reason(result) or "任务未完成"
        return cash_outcome(reason, False), reason


def browse_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for item in task.get("taskItemList") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("itemId") or "").startswith("http"):
            return item
    return None


def show_assist(label: str, status: str, message: str) -> None:
    if status == "ok":
        assist_log(f"助力 {label}：{message or '已完成'}")
        return
    assist_log(f"助力 {label}：{message}")


def activity_key(url: str) -> str:
    """活动链接只比协议、主机和路径。查询参数不参与，路径补上末尾斜杠。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    path = parts.path or "/"
    if not path.endswith("/"):
        path += "/"
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"


def activity_type_of(url: str) -> str:
    parts = urlsplit(str(url or "").strip())
    return str((parse_qs(parts.query).get("activityType") or [""])[0]).strip()


def _saas_holds_fudai(path_key: str, activity_type: str) -> bool:
    """福袋豆和邀新入会是同一条路径。不写 activityType 的旧登记只留给福袋豆。"""
    return "interactsaas/index/" in path_key and activity_type not in ("", FUDAI_TYPE)


def runner_for(link: str):
    """按活动链接选出助力方法。对不上就没有。"""
    key = activity_key(link)
    if not key:
        return None
    activity_type = activity_type_of(link)
    loose = None
    for pattern, func in ACTIVITIES:
        base = activity_key(pattern)
        if not base or not key.startswith(base):
            continue
        pattern_type = activity_type_of(pattern)
        if pattern_type:
            if pattern_type == activity_type:
                return func
            continue
        if loose is None and not _saas_holds_fudai(key, activity_type):
            loose = func
    return loose


def _assist_limit(item: Dict[str, Any]) -> Tuple[set, int]:
    """已提示或已成功的号跳过。need 是这次还要的成功次数，到了就停。"""
    raw = item.get("skipPins") if isinstance(item, dict) else None
    skip = set()
    if isinstance(raw, list):
        skip = {str(pin).strip() for pin in raw if str(pin).strip()}
    need = as_int(item.get("need")) if isinstance(item, dict) else 0
    return skip, need if need > 0 else 0


def honor_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的荣耀入会。每个号用这一条助力码试一次，成功记一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "活动").strip() or "活动"
    if not code:
        assist_log("通用助力没有助力码")
        return 0
    if not link:
        assist_log("通用助力没有活动链接")
        return 0
    try:
        activity_from_link(link)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = HonorClient(profile.cookie, link)
            try:
                client.login()
                status, message = client.assist(code)
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def team_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的组队瓜分京豆。每个号加入这一条队伍一次，成功记一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "组队瓜分京豆").strip() or "组队瓜分京豆"
    if not code:
        assist_log("通用助力没有助力码")
        return 0
    if not link:
        assist_log("通用助力没有活动链接")
        return 0
    try:
        target = team_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = TeamClient(profile.cookie, link)
            try:
                client.login()
                status, message = client.assist(target["share_id"], target["group_id"])
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def cash_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的现金大富翁。每个号用这一条分享链接试一次，成功记一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "现金大富翁").strip() or "现金大富翁"
    if not code and not link:
        assist_log("通用助力没有助力码")
        return 0
    try:
        page = cash_page(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = None
            try:
                client = CashClient(profile.cookie, page)
                status, message = client.assist()
            except (ApiError, H5stError, ValueError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                if client is not None:
                    client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def gift_target(link: str, code: str) -> Dict[str, str]:
    """店铺号、活动号、邀请人都从下发的链接或助力码取。"""
    raw_link = str(link or "").strip()
    raw_code = str(code or "").strip()
    if "://" in raw_code and "shareGift" in raw_code and not raw_link:
        raw_link = raw_code
    found: Dict[str, str] = {}
    for raw in (raw_link, raw_code):
        parts = urlsplit(raw)
        if parts.scheme not in ("http", "https"):
            continue
        query = parse_qs(parts.query)
        for key, field in (("userId", "user_id"), ("id", "act_id"), ("inviterXid", "inviter")):
            value = (query.get(key) or [""])[0].strip()
            if value and not found.get(field):
                found[field] = value
    if not found.get("inviter") and raw_code and "://" not in raw_code:
        found["inviter"] = raw_code
    if not found.get("user_id") or not found.get("act_id"):
        raise ValueError("活动链接里没有店铺或活动号")
    if not found.get("inviter"):
        raise ValueError("活动链接里没有邀请人")
    query = urlencode({
        "userId": found["user_id"],
        "id": found["act_id"],
        "actForm": "single",
        "inviterXid": found["inviter"],
    })
    found["page"] = f"{GIFT_ORIGIN}/mp_h5/pages/shareGift/shareGift1?{query}"
    return found


def gift_award_id(setting: Dict[str, Any]) -> str:
    """助力用的奖品号在 helpConfigs 里。没有就不是这次可帮的奖。"""
    configs = setting.get("helpConfigs")
    if isinstance(configs, str) and configs:
        try:
            configs = json.loads(configs)
        except ValueError:
            configs = None
    if not isinstance(configs, list):
        return ""
    for item in configs:
        if not isinstance(item, dict):
            continue
        award = item.get("award") if isinstance(item.get("award"), dict) else item
        award_id = str((award or {}).get("id") or "").strip()
        if award_id:
            return award_id
    return ""


class GiftClient:
    def __init__(self, cookie: str, target: Dict[str, str]):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        self.page = target["page"]
        self.user_id = target["user_id"]
        self.act_id = target["act_id"]
        self.inviter = target["inviter"]
        apply_device(self)
        self.token = ""
        self.xid = ""
        self.nonce = ""
        self.ts = ""
        self.sign = ""
        self.env_info = ""
        self.session = requests.Session()
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, "https://pro.m.jd.com/", headless="接口会被判定为失败"
        )

    def close(self) -> None:
        self.session.close()
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _ticket(self) -> str:
        probe = HonorClient.__new__(HonorClient)
        probe.cookie = self.cookie
        probe.page = "https://m.jd.com"
        probe.uuid = self.uuid
        probe.profile = self.profile
        probe._bridge = self._bridge
        return probe._isv_token()

    def _env(self) -> str:
        page = urlsplit(self.page)
        payload = {
            "userAgent": self.user_agent,
            "url": page.netloc + page.path,
            "urlQStr": page.query,
            "language": "zh_CN",
            "browser": "applewebkit_chrome",
            "browserVersion": None,
            "os": "NA",
            "osVersion": "NA",
            "screenResolution": "956x440",
            "timezoneOffset": -8,
            "sessionStorage": "true",
            "localStorage": "true",
            "indexedDb": "true",
            "openDatabase": "false",
            "hardwareConcurrency": 4,
            "doNotTrack": "NA",
            "platform": "iPhone",
            "canvasFp": "",
            "webglFp": "",
            "fp": hashlib.md5((self.uuid or self.user_agent).encode("utf-8")).hexdigest(),
            "randomId": hashlib.md5(("gift:" + (self.uuid or "")).encode("utf-8")).hexdigest(),
        }
        return base64.b64encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")

    def _call(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        body_params = dict(params)
        body_params["method"] = path
        if self.xid:
            body_params["aesXid"] = self.xid
        raw = json.dumps(
            {"appJsonParams": body_params, "sysParams": {"sign": "123", "timestamp": 123456}},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Origin": GIFT_ORIGIN,
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "isvToken": self.token,
            "envInfo": self.env_info,
            "jsVersion": "4.0.5",
            "clientType": "h5",
        }
        if self.xid:
            headers["jyXid"] = self.xid
        if self.nonce:
            headers["nonce"] = self.nonce
            headers["ts"] = self.ts
            headers["s"] = self.sign

        def once():
            kwargs: Dict[str, Any] = {
                "headers": headers,
                "data": raw.encode("utf-8"),
                "timeout": 20,
            }
            proxies = pool.proxies()
            if proxies:
                kwargs["proxies"] = proxies
            return self.session.post(GIFT_ORIGIN + path, **kwargs)

        resp = pool.attempt(once)
        assist_trace(path, body_params, resp.text or "", resp.status_code)
        self.nonce = str(resp.headers.get("_nonce") or self.nonce)
        self.ts = str(resp.headers.get("_ts") or self.ts)
        self.sign = str(resp.headers.get("_s") or self.sign)
        text = resp.text or ""
        if int(resp.status_code or 0) != 200 or not text:
            raise ApiError(f"{path.rsplit('/', 1)[-1]}失败: HTTP {resp.status_code} {text[:120]}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"{path.rsplit('/', 1)[-1]}响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"{path.rsplit('/', 1)[-1]}响应不是 JSON: {text[:120]}")
        message = str(data.get("message") or "")
        if "火爆" in message or str(data.get("code")) == "500":
            if pool.watch(text if "火爆" in text else message):
                return self._call(path, params)
        pause(REQUEST_GAP_SECONDS)
        return data

    def login(self) -> None:
        self.token = self._ticket()
        self.env_info = self._env()
        data = self._call("/front/fans/login", {
            "id": self.act_id,
            "userId": self.user_id,
            "source": "01",
            "token": self.token,
            "envInfo": self.env_info,
        })
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        self.xid = str(result.get("aesXid") or "")
        if str(data.get("code")) not in ("200",) or not data.get("succ") or not self.xid:
            raise ApiError(f"登录失败: {data.get('message') or '没有粉丝号'}")

    def _join(self, shop_id: str, vender_id: str) -> Tuple[bool, str]:
        member = HonorClient.__new__(HonorClient)
        member.cookie = self.cookie
        member.profile = self.profile
        member.user_agent = self.user_agent
        member.uuid = self.uuid
        member.eid_token = self.eid_token
        member.shop_id = shop_id
        member.vender_id = vender_id
        member.channel = 401
        member._bridge = self._bridge
        return member.join_shop()

    def assist(self) -> Tuple[str, str]:
        status, message = self._gift_once()
        shop = getattr(self, "_shop_card", None) or {}
        if status == "fail" and shop_gap(message) and follow_join(self, shop):
            status, message = self._gift_once()
        return status, message

    def _gift_once(self) -> Tuple[str, str]:
        self._shop_card = {}
        if self.xid == self.inviter:
            return "fail", "不能帮自己助力"
        home = self._call("/front/activity/loadFrontAct", {
            "id": self.act_id,
            "userId": self.user_id,
            "actForm": "single",
        })
        if not home.get("succ"):
            return "fail", str(home.get("message") or "活动没有打开")
        result = home.get("result") if isinstance(home.get("result"), dict) else {}
        user = result.get("user") if isinstance(result.get("user"), dict) else {}
        shop_id = str(user.get("shopId") or self.user_id)
        vender_id = str(user.get("venderId") or shop_id)
        self._shop_card = {"shop_id": shop_id, "vender_id": vender_id, "channel": "401"}
        followed = bool(result.get("isFavouriteShop"))
        member = bool(result.get("isMember"))
        share = self._call("/front/activity/loadShareSetting", {
            "id": self.act_id,
            "userId": self.user_id,
            "inviterAesXid": self.inviter,
        })
        if not share.get("succ"):
            return "fail", str(share.get("message") or "助力信息没有打开")
        info = share.get("result") if isinstance(share.get("result"), dict) else {}
        helped = info.get("hadHelp") if isinstance(info.get("hadHelp"), dict) else {}
        if helped and not helped.get("succ"):
            return "fail", str(helped.get("errorMsg") or helped.get("errorCode") or "不能助力")
        setting = info.get("fissionCouponSetting") if isinstance(info.get("fissionCouponSetting"), dict) else {}
        award_id = gift_award_id(setting)
        need_focus = as_int(setting.get("needFocusBeforeHelp")) == 1 and not followed
        need_member = as_int(setting.get("needMemberBeforeHelp")) == 1 and not member
        if need_focus or need_member:
            action = "focusAndJoin" if need_focus and need_member else ("favouriteShop" if need_focus else "joinMember")
            reported = self._call("/front/activity/reportActionLog", {
                "id": self.act_id,
                "userId": self.user_id,
                "actionType": action,
                "shopId": shop_id,
                "actForm": "single",
            })
            if not reported.get("succ"):
                return "fail", str(reported.get("message") or "关注店铺失败")
            if need_focus:
                assist_log("关注店铺：已完成", flush=True)
        if need_member:
            try:
                joined, note = self._join(shop_id, vender_id)
            except (ApiError, H5stError) as exc:
                joined, note = False, str(exc)
            assist_log(f"加入会员：{note}", flush=True)
            if not joined:
                return "fail", note or "加入会员失败"
        award_body = {
            "id": self.act_id,
            "userId": self.user_id,
            "inviterAesXid": self.inviter,
        }
        if award_id:
            award_body["awardId"] = award_id
        awarded = self._call("/front/activity/postShareAward", award_body)
        if not awarded.get("succ"):
            message = str(awarded.get("message") or awarded.get("errorMsg") or "助力失败")
            return "fail", message
        prize = awarded.get("result") if isinstance(awarded.get("result"), dict) else {}
        if prize.get("succ"):
            return "ok", ""
        message = str(prize.get("errorMsg") or awarded.get("message") or "助力失败")
        if any(word in message for word in ("上限", "已满", "足够", "领完")):
            return "full", message
        return "fail", message


def gift_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的邀请入会。每个号关注店铺、加入会员后再助力一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "邀请入会得豆").strip() or "邀请入会得豆"
    if not code and not link:
        assist_log("通用助力没有助力码")
        return 0
    try:
        target = gift_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = GiftClient(profile.cookie, target)
            try:
                client.login()
                status, message = client.assist()
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def fudai_target(link: str, code: str) -> Dict[str, str]:
    """活动链接上的 activityId，助力码是 shareUserId。码也可以只给数字。"""
    raw_link = str(link or "").strip()
    raw_code = str(code or "").strip()
    source = raw_link if raw_link.startswith("http") else raw_code
    parts = urlsplit(source if source.startswith("http") else "https://lzkj-isv.isvjcloud.com/prod/cc/interactsaas/index")
    query = parse_qs(parts.query)
    activity_id = str((query.get("activityId") or [""])[0]).strip()
    share = str((query.get("shareUserId") or query.get("shareuserid") or [""])[0]).strip()
    if raw_code and not raw_code.startswith("http"):
        share = raw_code
    activity_type = str((query.get("activityType") or [FUDAI_TYPE])[0]).strip()
    if activity_type != FUDAI_TYPE:
        raise ValueError("不是福袋活动")
    if not activity_id:
        raise ValueError("没有活动编号")
    if not re.fullmatch(r"\d{6,}", share):
        raise ValueError("没有助力码")
    page = raw_link if raw_link.startswith("http") else (
        FUDAI_ORIGIN + "/prod/cc/interactsaas/index?" + urlencode({
            "activityType": FUDAI_TYPE,
            "activityId": activity_id,
            "nodeId": "101001",
            "prd": "cjwx",
            "shareUserId": share,
        })
    )
    return {"activity_id": activity_id, "share_user_id": share, "page": page}


class FudaiClient:
    def __init__(self, cookie: str, target: Dict[str, str]):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        self.activity_id = target["activity_id"]
        self.share_user_id = target["share_user_id"]
        self.page = target["page"]
        apply_device(self)
        self.isv = ""
        self.jwt = ""
        self.join_info: Dict[str, Any] = {}
        self.card = {"shop_id": "", "vender_id": "", "channel": "102"}
        self.session = requests.Session()
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, "https://pro.m.jd.com/", headless="接口会被判定为失败"
        )

    def close(self) -> None:
        self.session.close()
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _ticket(self) -> str:
        probe = HonorClient.__new__(HonorClient)
        probe.cookie = self.cookie
        probe.page = "https://m.jd.com"
        probe.uuid = self.uuid
        probe.profile = self.profile
        probe._bridge = self._bridge
        return probe._isv_token()

    def _env(self) -> str:
        page = urlsplit(self.page)
        payload = {
            "userAgent": self.user_agent,
            "url": page.netloc + page.path,
            "urlQStr": page.query,
            "language": "zh_CN",
            "browser": "applewebkit_chrome",
            "browserVersion": None,
            "os": "NA",
            "osVersion": "NA",
            "screenResolution": "956x440",
            "timezoneOffset": -8,
            "sessionStorage": "true",
            "localStorage": "true",
            "indexedDb": "true",
            "openDatabase": "false",
            "hardwareConcurrency": 4,
            "doNotTrack": "NA",
            "platform": "iPhone",
            "canvasFp": "",
            "webglFp": "",
            "fp": hashlib.md5((self.uuid or self.user_agent).encode("utf-8")).hexdigest(),
            "randomId": hashlib.md5(("fudai:" + (self.uuid or "")).encode("utf-8")).hexdigest(),
        }
        return base64.b64encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")

    def _call(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        raw = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": FUDAI_ORIGIN,
            "Referer": self.page,
            "User-Agent": self.user_agent,
            "reserveisvtoken": self.isv,
            "token": self.jwt,
        }

        def once():
            kwargs: Dict[str, Any] = {"headers": headers, "data": raw.encode("utf-8"), "timeout": 20}
            proxies = pool.proxies()
            if proxies:
                kwargs["proxies"] = proxies
            return self.session.post(FUDAI_ORIGIN + path, **kwargs)

        resp = pool.attempt(once)
        text = resp.text or ""
        name = path.rsplit("/", 1)[-1]
        assist_trace(name, params, text, resp.status_code)
        if int(resp.status_code or 0) != 200 or not text:
            raise ApiError(f"{name}失败: HTTP {resp.status_code} {text[:120]}")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ApiError(f"{name}响应不是 JSON: {text[:120]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"{name}响应不是 JSON: {text[:120]}")
        message = str(data.get("resp_msg") or data.get("message") or "")
        if "火爆" in text or "火爆" in message:
            if pool.watch(text if "火爆" in text else message):
                return self._call(path, params)
        if data.get("resp_code") not in (0, "0", None):
            raise ApiError(f"{name}失败: {message or '失败'}")
        pause(REQUEST_GAP_SECONDS)
        return data

    def _login_call(self) -> None:
        self.isv = self._ticket()
        client = "iOS" if "iphone" in self.user_agent.lower() or "ipad" in self.user_agent.lower() else "android"
        logged = self._call("/prod/cc/interactsaas/api/user-info/login", {
            "status": "0",
            "activityId": self.activity_id,
            "tokenPin": self.isv,
            "source": "01",
            "shareUserId": self.share_user_id,
            "uuid": self.uuid,
            "client": client,
            "clientVersion": self.profile.client_version or "",
            "osVersion": self.profile.os_version or "",
            "model": getattr(self.profile, "d_model", "") or "",
            "userAgent": self.user_agent,
            "envInfo": self._env(),
        })
        info = logged.get("data") if isinstance(logged.get("data"), dict) else {}
        self.jwt = str(info.get("token") or "")
        if not self.jwt:
            raise ApiError("登录没有返回 token")
        self.join_info = info.get("joinInfo") if isinstance(info.get("joinInfo"), dict) else {}
        self.card = shop_card(info)

    def login(self) -> None:
        try:
            self._login_call()
        except ApiError as exc:
            if not _login_blocked(exc):
                raise
            from author_tasks import ask_assist_proxy

            proxy = ask_assist_proxy(getattr(self.profile, "pt_pin", ""))
            if not proxy:
                raise
            pool.adopt(proxy)
            assist_log(f"登录被拦，改用服务器代理 {proxy}", flush=True)
            self._login_call()

    def assist(self) -> Tuple[str, str]:
        status, message = self._once()
        if status == "fail" and shop_gap(message) and follow_join(self, self.card):
            status, message = self._once()
        return status, message

    def _once(self) -> Tuple[str, str]:
        try:
            return self._assist_call()
        except ApiError as exc:
            return "fail", str(exc)

    def _assist_call(self) -> Tuple[str, str]:
        own = self._call("/prod/cc/interactsaas/api/task/share/getUserId", {})
        mine = own.get("data") if isinstance(own.get("data"), dict) else {}
        if str(mine.get("shareUserId") or "") == self.share_user_id:
            return "self", "不能帮自己助力"
        helped = self._call("/prod/cc/interactsaas/api/fudai/help", {"shareUserId": self.share_user_id})
        if helped.get("data") is True:
            return "ok", ""
        message = str(helped.get("resp_msg") or "助力失败")
        if any(word in message for word in ("自己",)):
            return "self", message or "不能帮自己助力"
        if any(word in message for word in ("上限", "已满", "足够", "领完")):
            return "full", message
        if any(word in message for word in ("已经", "助力过", "已助力")):
            return "done", message
        return "fail", message


def _login_blocked(exc: BaseException) -> bool:
    """活动登录被拦成网页。只这一句才向好友服务器要代理。"""
    text = str(exc)
    return "login失败" in text and "493" in text and "doctype" in text.lower()


def fudai_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的福袋。每个号登录后按 shareUserId 助力一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "福袋豆").strip() or "福袋豆"
    if not code and not link:
        assist_log("通用助力没有助力码")
        return 0
    try:
        target = fudai_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = FudaiClient(profile.cookie, target)
            try:
                client.login()
                status, message = client.assist()
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def member_card(url: str) -> Dict[str, str]:
    """入会地址上的店铺号、商家号和渠道。页面这次用的就是这一条。"""
    query = parse_qs(urlsplit(str(url or "")).query)
    shop_id = str((query.get("shopId") or [""])[0]).strip()
    vender_id = str((query.get("venderId") or [""])[0]).strip() or shop_id
    channel = str((query.get("channel") or [""])[0]).strip()
    return {"shop_id": shop_id, "vender_id": vender_id, "channel": channel}


def shop_card(info: Dict[str, Any]) -> Dict[str, str]:
    """登录返回的店铺。有 newOpenCardUrl 就用它的商家号和渠道，没有则渠道 102。"""
    shop_id = str(info.get("shopId") or "").strip()
    join = info.get("joinInfo") if isinstance(info.get("joinInfo"), dict) else {}
    card = card_from_join(join)
    shop_id = card["shop_id"] or shop_id
    vender_id = card["vender_id"] or shop_id
    channel = card["channel"] if str(card["channel"]).isdigit() else "102"
    return {"shop_id": shop_id, "vender_id": vender_id, "channel": channel}


def card_from_join(join: Dict[str, Any]) -> Dict[str, str]:
    """开卡地址。页面这次打开的是 newOpenCardUrl，渠道跟着这条。"""
    url = str(join.get("newOpenCardUrl") or join.get("openCardUrl") or "")
    return member_card(url)


def member_helped(info: Dict[str, Any]) -> bool:
    flag = info.get("isSuccess")
    return flag is True or str(flag) in ("1",)


def member_target(link: str, code: str) -> Dict[str, str]:
    """活动链接上的 activityId，助力码是 shareUserId。类型必须是 10070。"""
    raw_link = str(link or "").strip()
    raw_code = str(code or "").strip()
    source = raw_link if raw_link.startswith("http") else raw_code
    parts = urlsplit(source if source.startswith("http") else FUDAI_LINK)
    query = parse_qs(parts.query)
    activity_id = str((query.get("activityId") or [""])[0]).strip()
    share = str((query.get("shareUserId") or query.get("shareuserid") or [""])[0]).strip()
    if raw_code and not raw_code.startswith("http"):
        share = raw_code
    activity_type = str((query.get("activityType") or [""])[0]).strip()
    if activity_type != MEMBER_TYPE:
        raise ValueError("不是邀新入会")
    if not activity_id:
        raise ValueError("没有活动编号")
    if not re.fullmatch(r"\d{6,}", share):
        raise ValueError("没有助力码")
    page = raw_link if raw_link.startswith("http") else (
        FUDAI_ORIGIN + "/prod/cc/interactsaas/index?" + urlencode({
            "activityType": MEMBER_TYPE,
            "activityId": activity_id,
            "shareUserId": share,
        })
    )
    return {"activity_id": activity_id, "share_user_id": share, "page": page}


class MemberClient(FudaiClient):
    """登录跟福袋豆一样。先关注店铺再开卡，isSuccess 为 1 才算助力。"""

    def _member(self) -> Dict[str, Any]:
        data = self._call(
            "/prod/cc/interactsaas/api/task/member/getMember",
            {"shareUserId": self.share_user_id},
        )
        info = data.get("data")
        return info if isinstance(info, dict) else {}

    def _rank_member(self) -> Dict[str, Any]:
        """排行榜活动页一进来就取这个。重新进活动页时由它记上助力。"""
        try:
            data = self._call(
                "/prod/cc/interactsaas/api/task/member/rank/getMember",
                {"shareUserId": self.share_user_id},
            )
        except ApiError as exc:
            if "火爆" in str(exc):
                raise
            return {}
        info = data.get("data")
        return info if isinstance(info, dict) else {}

    def _credited(self, info: Optional[Dict[str, Any]] = None) -> bool:
        """先看排行榜进活动的记录，再看 getMember。isSuccess 为 1 才算记上。"""
        if member_helped(self._rank_member()):
            return True
        if isinstance(info, dict):
            return member_helped(info)
        return member_helped(self._member())

    def _join(self, shop: Dict[str, str]) -> Tuple[bool, str]:
        member = HonorClient.__new__(HonorClient)
        member.cookie = self.cookie
        member.profile = self.profile
        member.user_agent = self.user_agent
        member.uuid = self.uuid
        member.eid_token = self.eid_token
        member.shop_id = shop["shop_id"]
        member.vender_id = shop["vender_id"]
        member.channel = int(shop["channel"])
        member._bridge = self._bridge
        member.member_activity_id = self.activity_id
        join = self.join_info if isinstance(self.join_info, dict) else {}
        member.card_url = str(join.get("newOpenCardUrl") or "")
        return member.join_shop()

    def _follow_shop(self) -> Tuple[bool, str]:
        """活动页的关注。task/followShop/follow，和开卡里的 follow 不是同一步。"""
        try:
            self._call("/prod/cc/interactsaas/api/task/followShop/follow", {})
        except ApiError as exc:
            assist_log(f"关注店铺：{exc}", flush=True)
            return False, str(exc)
        assist_log("关注店铺：已完成", flush=True)
        return True, "已完成"

    def _join_gate(self) -> Tuple[str, Dict[str, str]]:
        data = self._call("/prod/cc/interactsaas/api/join/check", {"status": "0"})
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        join = info.get("joinInfo") if isinstance(info.get("joinInfo"), dict) else {}
        code_info = join.get("joinCodeInfo") if isinstance(join.get("joinCodeInfo"), dict) else {}
        shop = card_from_join(join)
        return str(code_info.get("joinCode") or ""), shop

    def _login_code(self) -> str:
        join = self.join_info if isinstance(self.join_info, dict) else {}
        code_info = join.get("joinCodeInfo") if isinstance(join.get("joinCodeInfo"), dict) else {}
        return str(code_info.get("joinCode") or "")

    def _card_shop(self, member_url: str = "") -> Dict[str, str]:
        shop = card_from_join(self.join_info if isinstance(self.join_info, dict) else {})
        if shop.get("shop_id") and str(shop.get("channel") or "").isdigit():
            return shop
        shop = member_card(member_url)
        if shop.get("shop_id"):
            return shop
        return self.card

    def _open_card(self, shop: Dict[str, str]) -> Tuple[str, str]:
        if not shop.get("shop_id") or not str(shop.get("channel") or "").isdigit():
            return "fail", "没有入会地址"
        try:
            joined, note = self._join(shop)
        except (ApiError, H5stError) as exc:
            joined, note = False, str(exc)
        assist_log(f"加入会员 {shop['shop_id']}：{note}", flush=True)
        if not joined:
            return "fail", note or "加入会员失败"
        if self._credited():
            return "ok", ""
        try:
            self.login()
        except (ApiError, H5stError) as exc:
            return "fail", str(exc)
        if self._credited():
            return "ok", ""
        return "fail", "入会后没有记上助力"

    def _open_from_login(self) -> Tuple[str, str]:
        """登录还是 1005 时，先关注再按 newOpenCardUrl 开卡，然后重新进活动。"""
        code = self._login_code()
        if code not in ("1002", "1003", "1005", "1006"):
            return "", ""
        if code == "1005":
            followed, note = self._follow_shop()
            if not followed:
                return "fail", note or "关注失败"
        return self._open_card(self._card_shop())

    def _viewer(self) -> Dict[str, Any]:
        own = self._call("/prod/cc/interactsaas/api/task/share/getUserId", {})
        mine = own.get("data") if isinstance(own.get("data"), dict) else {}
        return mine

    def _own_id(self) -> Dict[str, Any]:
        """自己的助力码。新号还没入会时，getUserId 会返回会员等级不足。"""
        try:
            return self._viewer()
        except ApiError as exc:
            return self._own_after(str(exc), followed=False)

    def _own_after(self, reason: str, followed: bool) -> Dict[str, Any]:
        if "火爆" in reason:
            raise ApiError(reason)
        member_gap = any(word in reason for word in ("关注", "会员"))
        if not member_gap:
            raise ApiError(reason)
        if "关注" in reason and not followed:
            self._follow_shop()
            try:
                return self._viewer()
            except ApiError as exc:
                return self._own_after(str(exc), followed=True)
        follow_join(self, self.card)
        try:
            return self._viewer()
        except ApiError as exc:
            again = str(exc)
            if "火爆" in again or not any(word in again for word in ("关注", "会员")):
                raise
            return {}

    def _assist_call(self) -> Tuple[str, str]:
        opened, note = self._open_from_login()
        if opened == "ok":
            return "ok", ""
        if opened == "fail":
            return "fail", note
        mine = self._own_id()
        if str(mine.get("shareUserId") or "") == self.share_user_id:
            return "self", "不能帮自己助力"
        rank = self._rank_member()
        if member_helped(rank):
            return "ok", ""
        info = rank if rank else self._member()
        if member_helped(info):
            return "ok", ""
        if str(info.get("status")) in ("0",):
            self._follow_shop()
            return self._open_card(self._card_shop(str(info.get("memberUrl") or "")))
        code, gate_shop = self._join_gate()
        if code == "1004":
            followed, note = self._follow_shop()
            if not followed:
                return "fail", note or "关注失败"
            if self._credited():
                return "ok", ""
            return "fail", "关注后没有记上助力"
        if code in ("1002", "1003", "1005", "1006"):
            if code == "1005":
                followed, note = self._follow_shop()
                if not followed:
                    return "fail", note or "关注失败"
            shop = gate_shop if gate_shop.get("shop_id") else self._card_shop(str(info.get("memberUrl") or ""))
            return self._open_card(shop)
        if code == "1001" and str(info.get("status")) not in ("", "0"):
            return "fail", "助力失败"
        if self._credited(info if rank else None):
            return "ok", ""
        return "fail", "没有记上助力"


def member_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的邀新入会。每个号登录后按 shareUserId 入会助力一次。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "邀新入会").strip() or "邀新入会"
    if not code and not link:
        assist_log("通用助力没有助力码")
        return 0
    try:
        target = member_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = MemberClient(profile.cookie, target)
            try:
                client.login()
                status, message = client.assist()
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


def follow_target(link: str, code: str) -> Dict[str, str]:
    """活动链接上的 activityId，助力码是 shareUserId。类型必须是 10068。"""
    raw_link = str(link or "").strip()
    raw_code = str(code or "").strip()
    source = raw_link if raw_link.startswith("http") else raw_code
    parts = urlsplit(source if source.startswith("http") else FOLLOW_LINK)
    query = parse_qs(parts.query)
    activity_id = str((query.get("activityId") or [""])[0]).strip()
    share = str((query.get("shareUserId") or query.get("shareuserid") or [""])[0]).strip()
    if raw_code and not raw_code.startswith("http"):
        share = raw_code
    activity_type = str((query.get("activityType") or [""])[0]).strip()
    if activity_type != FOLLOW_TYPE:
        raise ValueError("不是邀请关注店铺")
    if not activity_id:
        raise ValueError("没有活动编号")
    if not re.fullmatch(r"\d{6,}", share):
        raise ValueError("没有助力码")
    page = raw_link if raw_link.startswith("http") else (
        FUDAI_ORIGIN + "/prod/cc/interactsaas/index?" + urlencode({
            "activityType": FOLLOW_TYPE,
            "activityId": activity_id,
            "shareUserId": share,
        })
    )
    return {"activity_id": activity_id, "share_user_id": share, "page": page}


class FollowShopClient(MemberClient):
    """登录跟福袋豆一样。未关注并且不是会员时先关注再入会。inviteFollowShop/follow 的 flag 为 true 才算助力。"""

    def _own_share(self) -> str:
        try:
            own = self._call("/prod/cc/interactsaas/api/task/share/getUserId", {})
        except ApiError:
            return ""
        mine = own.get("data") if isinstance(own.get("data"), dict) else {}
        return str(mine.get("shareUserId") or "")

    def _join_des(self) -> str:
        join = self.join_info if isinstance(self.join_info, dict) else {}
        info = join.get("joinCodeInfo") if isinstance(join.get("joinCodeInfo"), dict) else {}
        return str(info.get("joinDes") or "")

    def _open_member(self) -> Tuple[str, str]:
        shop = self._card_shop()
        if not shop.get("shop_id") or not str(shop.get("channel") or "").isdigit():
            return "fail", "没有入会地址"
        try:
            joined, note = self._join(shop)
        except (ApiError, H5stError) as exc:
            joined, note = False, str(exc)
        assist_log(f"加入会员 {shop['shop_id']}：{note or '失败'}", flush=True)
        if not joined:
            return "fail", note or "加入会员失败"
        return "ok", note or ""

    def _flag_true(self, data: Any) -> bool:
        if data is True or data in (1, "1", "true"):
            return True
        if isinstance(data, dict):
            return data.get("flag") in (True, 1, "1", "true")
        return False

    def _record_follow(self) -> Tuple[str, str]:
        """页面重新进来会取邀请信息，再由邀请关注接口把这次助力记上。"""
        self._call(
            "/prod/cc/interactsaas/api/task/bargain/guest/myself",
            {"shareUserId": self.share_user_id},
        )
        self._call(
            "/prod/cc/interactsaas/api/task/inviteFollowShop/getInviteInfo",
            {"shareUserId": self.share_user_id},
        )
        followed = None
        try:
            followed = self._call(
                "/prod/cc/interactsaas/api/task/inviteFollowShop/follow",
                {"shareUserId": self.share_user_id},
            )
        except ApiError as exc:
            if "已经助力过" in str(exc):
                return "ok", "您已经助力过该活动"
            return "fail", str(exc)
        if self._flag_true(followed.get("data")):
            return "ok", "您已成功完成助力"
        message = str(followed.get("resp_msg") or "")
        data = followed.get("data")
        if isinstance(data, dict):
            message = str(data.get("msg") or data.get("message") or message)
        if "已经助力过" in message:
            return "ok", "您已经助力过该活动"
        return "fail", message or "没有记上助力"

    def assist(self) -> Tuple[str, str]:
        try:
            if self._own_share() == self.share_user_id:
                return "self", "不能帮自己助力"
            code = self._login_code()
            if code == "1001":
                return self._record_follow()
            if code == "1005":
                followed, note = self._follow_shop()
                if not followed:
                    return "fail", note or "关注失败"
                opened, note = self._open_member()
                if opened != "ok":
                    return "fail", note
            elif code == "1004":
                followed, note = self._follow_shop()
                if not followed:
                    return "fail", note or "关注失败"
            elif code in ("1002", "1003", "1006"):
                opened, note = self._open_member()
                if opened != "ok":
                    return "fail", note
            else:
                return "fail", self._join_des() or "不能参加活动"
            self.login()
            if self._login_code() != "1001":
                return "fail", self._join_des() or "入会后不能参加活动"
            return self._record_follow()
        except ApiError as exc:
            return "fail", str(exc)


def follow_assigned(item: Dict[str, Any]) -> int:
    """服务器下发的邀请关注店铺。未关注并且不是会员时先关注再入会。"""
    from author_tasks import note_assist, note_assist_fail, note_author_assist

    code = str(item.get("code") or "").strip()
    link = str(item.get("link") or "").strip()
    label = str(item.get("name") or "邀请关注店铺").strip() or "邀请关注店铺"
    if not code and not link:
        assist_log("通用助力没有助力码")
        return 0
    try:
        target = follow_target(link, code)
    except ValueError as exc:
        assist_log(f"助力 {label}：{exc}")
        return 0
    try:
        accounts = ready_accounts()
    except NoAccounts:
        assist_log("通用助力没有账号")
        return 0
    skip, need = _assist_limit(item)
    done = 0
    for index, profile in enumerate(accounts, 1):
        if profile.pt_pin in skip:
            continue
        try:
            pool.begin_account()
        except ProxyError as exc:
            assist_log(exc)
            continue
        with account_session(profile):
            signed_in = check_login(profile.cookie, index, profile.pt_pin)
            if signed_in is not True:
                continue
            client = FollowShopClient(profile.cookie, target)
            try:
                client.login()
                status, message = client.assist()
            except (ApiError, H5stError) as exc:
                assist_log(f"助力 {label}：{exc}")
                note_assist_fail(profile.pt_pin, str(exc))
                note_author_assist(label, profile.pt_pin, "fail", str(exc), code=code)
                continue
            finally:
                client.close()
            show_assist(label, status, message)
            note_author_assist(label, profile.pt_pin, "ok" if status == "ok" else status, message or status, code=code)
            if status == "ok":
                note_assist()
                done += 1
                if need and done >= need:
                    break
            else:
                note_assist_fail(profile.pt_pin, message or "失败")
    return done


ACTIVITIES = (
    (HONOR_LINK, honor_assigned),
    (TEAM_LINK, team_assigned),
    (WX_TEAM_LINK, wx_team_assigned),
    (CASH_LINK, cash_assigned),
    (GIFT_LINK, gift_assigned),
    (FUDAI_LINK, fudai_assigned),
    (MEMBER_LINK, member_assigned),
    (FOLLOW_LINK, follow_assigned),
)
