# -*- coding: utf-8 -*-
'''
new Env('自动评价');
30 9 * * * jd_pingjia.py
版本：20261208
'''
"""
京东自动评价。登录态用网页 Cookie 里的 thor，账号只认 WEBJD_COOKIE。

先取可评价订单，有奖励的排前面。再打开对应商品页，取别人的评价和晒图。
文字优先用超过 40 字的，图片尽量从另一个人的晒图里取，凑两张。没有评价就随机用预设，预设都超过 60 字。
别人的晒单地址去掉尺寸和 .dpg 后按原图下载再上传。评价和图片取商品页的评价接口。有奖励的必须带上上传成功的图，这个接口返回 403 就跳过这条。
每个账号每次最多评价 PINGJIA_NUM 个，不填 5 个，最多 20 个。跳过的不占这个名额。
"""
import json
import os
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from proxy_pool import HotSkip, ProxyError, pool
from account_common import (
    ACCOUNT_ATTEMPTS,
    begin_attempt_earnings,
    notify,
    pause,
    run_entry,
)
from edge_bridge import ApiError, EdgeBridge, H5stError, request_json

PAGE = "https://comment.m.jd.com/pc-static/center"
API = "https://api.m.jd.com/client.action"
APPID = "pc-rate-qa"
SIGN_APP = "01a47"
ITEM_APPID = "item-v3"
ITEM_SIGN = "fb5df"
CLIENT = "pc"
VERSION = "15.8.50"
LIST_VERSION = "1.0.0"
UPLOAD_URL = "https://pic.jd.com/3/8c399d10c3d640919e5e84a5b608c80a"
PC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0"
)
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_IMAGE = 2
PICK_LEN = 40
MIN_CONTENT = 60
LIST_PAGES = 4
COMMENT_GAP = (8, 15)
SKIP_NAME = ("权益包", "请勿", "复购补贴", "品类E卡")
PRESET_COMMENTS = [
    "收到货了，包装很严实，外包装没有磕碰，打开后实物和页面描述一致，做工细致，用料扎实，用起来很顺手，整体体验超出预期，值得推荐给身边的朋友。",
    "物流速度很快，下单第二天就到了，快递小哥态度也很好。商品本身质量不错，细节处理到位，性价比挺高的，日常使用完全够用，后面还会回购。",
    "用了一段时间才来评价，整体表现稳定，没有出现网上说的那些小毛病，安装和使用都不复杂，家里人也觉得挺实用，这个价位算是买对了。",
    "外观挺好看的，比图片上更有质感，拿在手里不觉得廉价，尺寸和重量都合适，放在家里不占地方，做工和细节都能看出用心，很满意的一次购物。",
    "对比了好几家才下单，收到后觉得没选错，用料扎实，边角处理得很干净，功能都能正常用，和描述的完全一致，客服回复也及时，购物体验不错。",
    "东西收到了，包装完好，物流也快。实物比想象中要好，做工精细，没有异味，上手就能用，说明书写得也清楚，家里老人看一遍就会了，很省心。",
    "第二次在这家买了，品质一直很稳定，这次买来送人也拿得出手，包装很有档次，里面的东西摆放整齐，没有任何磕碰，对方收到后也很喜欢。",
    "价格实惠，质量却不含糊，细节处做得很用心，用了几天没有发现问题，功能齐全，操作简单，平时打理起来也方便，属于买了不后悔的那种。",
    "发货很快，包装用了两层，拆开一点破损都没有。商品本身和详情页一致，尺寸标准，颜色也没有色差，材质摸着舒服，整体性价比很高，推荐购买。",
    "一直在京东买东西，这次也没让人失望，商品是正品，包装规整，配件齐全，按照说明安装好就能用，效果和宣传的一致，用着放心，给个好评。",
    "收到就迫不及待试了一下，效果比预期的好，噪音不大，操作也顺手，做工方面挑不出什么毛病，价格也合适，家里人都说这次买得值，会继续用。",
    "外观简约大方，放在家里很搭，材质厚实没有异味，细节上的处理也到位，用起来很稳当，功能都试过了都正常，物流包装都很用心，好评。",
    "这款看评价说好用才买的，实际到手确实不错，做工规整，接口和按键都很顺手，日常使用完全够，用了一周没有任何问题，值得推荐给朋友。",
    "配送速度真的快，隔天就到了，包装完好，商品和描述一致，做工精细，手感不错，功能齐全，说明书也详细，第一次用就上手了，很满意。",
    "整体很满意，商品质量过关，细节处理得很好，没有毛刺也没有异味，功能都能正常使用，价格在这个档次里算划算的，有需要还会再来买。",
    "买了给家里用的，安装简单，用起来很方便，效果也达到了预期，做工看上去很结实，不像便宜货，客服态度也好，有问题回复很及时，好评。",
    "收到货检查了一遍，没有破损也没有少件，做工比想象中细致，材质也不错，用起来很顺手，和详情页介绍的一致，这个价格买到很值，满意。",
    "用下来感觉挺不错的，功能实用不花哨，操作简单容易上手，做工和用料都对得起这个价格，包装也很用心，运输过程中没有磕碰，推荐一下。",
    "东西很实用，家里人都说买得对，做工扎实，细节到位，用起来没有任何问题，物流也快，包装结实，客服回复及时，整体购物体验很好。",
    "看着评价买的，收到后确实没让人失望，外观干净利落，做工细致，材质厚实，功能正常，性价比不错，日常使用完全没问题，会推荐给朋友。",
    "下单后很快就发货了，包装很规整，拆开没有任何磕碰。商品做工不错，细节处理得很干净，功能也都正常，用起来顺手，整体很满意，会再买。",
    "这次购物挺省心的，商品质量不错，和页面描述一致，做工精细，没有异味，上手简单，用了一段时间也没出问题，价格合适，给个五星好评。",
    "包装完整，打开后没有破损，实物和页面介绍一致。用了几天感觉很稳，操作不复杂，家里人也能很快上手，这个价位买到这样的做工，我觉得很划算。",
    "东西收到就试用了，效果和预期差不多，没有异味，边角也处理得很干净。平时放在手边不占地方，清理起来也方便，会继续留着用，满意的一次购物。",
    "对比了几款才下单，到手后没有失望。材质看着扎实，接口和按键都顺手，说明也写得清楚。物流包装都到位，运输过程中没有磕碰，推荐给有需要的人。",
    "用了一周再来评价，日常使用完全够，没有出现松动或者接触不良。做工比同价位的要整齐，细节也能看出来是认真做的，买来自用或者送人都合适。",
    "发货及时，外箱和内包装都完好。商品尺寸和描述一致，颜色没有明显色差，拿在手里不觉得轻飘。功能都试过了，该有的都有，用着省心，给个好评。",
    "第一次买这个，主要看中实用。实际用下来确实不花哨，但每一步都顺，没有多余的麻烦。客服回复也及时，整体购物过程很顺利，有需要还会再来。",
    "收到后检查过配件，没有少件，也没有划痕。安装按照说明很快就完成了，使用时噪音和手感都在能接受的范围，价格也合适，算是买对了。",
    "放在家里用了几天，家人都觉得方便。做工厚实，没有毛刺，擦拭也很简单。和详情页写的基本一致，没有夸大，物流也快，这次购物体验不错。",
    "下单到收货很快，包装用了缓冲，拆开完全没有压痕。商品本身看着干净，功能正常，日常使用没有出现小问题，性价比在这个价位里是站得住的。",
    "看页面参数下的单，到手后核对了一遍，规格没错。用起来比想象中顺手，清理和维护都不费事，放着也不占地方。整体满意，愿意推荐给身边的朋友。",
    "质量对得起价格，没有廉价感。边角圆滑，按键反馈清楚，连续用了几次也很稳定。包装和配送都认真，没有让人操心的地方，这次会给五星。",
    "买来替换旧的，上手没有适应成本。尺寸合适，做工整齐，用料摸着也放心。到现在没有松动或者异响，日常使用完全没问题，会考虑以后继续回购。",
]


class CommentError(ValueError):
    """可以重试这个账号的错误。"""


class CommentSkip(Exception):
    """这条商品这次不评价，不占本次名额。"""


class LoginError(CommentError):
    """网页 Cookie 失效。"""


def cookie_value(cookie: str, name: str) -> str:
    matched = re.search(rf"(?:^|;)\s*{re.escape(name)}=([^;]*)", cookie)
    return unquote(matched.group(1)).strip() if matched else ""


def account_pin(cookie: str) -> str:
    return cookie_value(cookie, "pin") or cookie_value(cookie, "_pst")


def split_web_cookies(raw: str) -> Tuple[List[str], int]:
    web: List[str] = []
    mobile = 0
    for part in re.split(r"[\r\n]+|&", raw):
        text = part.strip().strip(";")
        if not text:
            continue
        if cookie_value(text, "thor") and account_pin(text):
            web.append(text)
        elif "pt_key=" in text and "pt_pin=" in text:
            mobile += 1
    return web, mobile


def prepare_web_cookie(cookie: str) -> str:
    text = cookie.strip().strip(";")
    pin = account_pin(text)
    if pin and not cookie_value(text, "pin"):
        text += "; pin=" + pin
    return text + ";"


def web_uuid(cookie: str) -> str:
    parts = cookie_value(cookie, "__jda").split(".")
    if len(parts) >= 2 and parts[1].isdigit():
        return parts[1]
    return str(int(time.time() * 1000)) + str(random.randint(100000, 999999))


def comment_limit() -> int:
    raw = (os.environ.get("PINGJIA_NUM") or "").strip()
    if not raw:
        return DEFAULT_LIMIT
    try:
        value = int(raw)
    except ValueError:
        print(f"PINGJIA_NUM 不是数字，按 {DEFAULT_LIMIT} 个处理：{raw}")
        return DEFAULT_LIMIT
    return max(1, min(value, MAX_LIMIT))


def base_body() -> Dict[str, str]:
    return {
        "requestSource": "pc",
        "clientSource": "pc",
        "realVersion": VERSION,
        "clientTag": "pc",
    }


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def short_name(name: str) -> str:
    text = re.sub(r"\s+", " ", name or "").strip()
    return text[:28] or "商品"


def is_bonus(item: Dict[str, Any]) -> bool:
    if item.get("hasCommentReward"):
        return True
    if as_int(item.get("estJingBean")) > 0:
        return True
    text = str(item.get("voucherStatusName") or "") + str(item.get("jingBeanAndDeadDay") or "")
    return any(word in text for word in ("有礼", "京豆", "奖励", "有奖"))


def is_product(item: Dict[str, Any]) -> bool:
    if str(item.get("commentJumpType") or "") != "1":
        return False
    name = str(item.get("wname") or "")
    return not any(word in name for word in SKIP_NAME)


def jfs_path(raw: str) -> str:
    text = original_url(raw)
    matched = re.search(r"(jfs/.+?\.jpe?g)", text, re.I)
    return matched.group(1) if matched else ""


def original_url(raw: str) -> str:
    """缩略图改后缀。s300x300_ 和末尾 .dpg 去掉，剩下的就是原图 jpg。"""
    text = (raw or "").split("?")[0].strip()
    if text.startswith("//"):
        text = "https:" + text
    text = re.sub(r"\.dpg$", "", text, flags=re.I)
    return re.sub(r"/s\d+x\d+_", "/", text)


def is_jpeg(content: bytes) -> bool:
    return content.startswith(b"\xff\xd8\xff") and 1000 <= len(content) <= 2 * 1024 * 1024


def comment_infos(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    direct = data.get("commentInfoList")
    if isinstance(direct, list):
        rows = [item for item in direct if isinstance(item, dict)]
        if rows:
            return rows
    rows = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            info = node.get("commentInfo")
            if isinstance(info, dict) and info.get("commentData"):
                rows.append(info)
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk((data.get("result") or {}).get("floors") or [])
    return rows


def survey_answers(raw: Any) -> Tuple[str, Dict[str, str]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return "", {}
    if not isinstance(raw, dict):
        return "", {}
    gson = raw.get("gson")
    if isinstance(gson, str):
        try:
            gson = json.loads(gson)
        except ValueError:
            return "", {}
    if not isinstance(gson, dict):
        return "", {}
    survey_id = str(gson.get("id") or "")
    answers: Dict[str, str] = {}

    def walk(nodes: Any, group_id: str) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            options = node.get("listGroup") or []
            option_ids = [
                str(item.get("id") or "")
                for item in options
                if isinstance(item, dict) and str(item.get("id") or "").startswith("A")
            ]
            if option_ids and str(node.get("qType") or "") == "L":
                picked = "A1" if "A1" in option_ids else option_ids[0]
                answers[f"{survey_id}X{group_id}X{node.get('id')}"] = picked
            else:
                walk(options, str(node.get("id") or group_id))

    walk(gson.get("listGroup") or [], "")
    return survey_id, answers


class CommentClient:
    def __init__(self, cookie: str, pin: str):
        self.cookie = cookie
        self.pin = pin
        self.uuid = web_uuid(cookie)
        self.bridge = EdgeBridge(
            None,
            PAGE,
            cookie,
            headless="评价接口会被判定为失败",
        )

    def close(self) -> None:
        self.bridge.close()

    def form(self, function_id: str, body: Dict[str, Any], client_version: str) -> Dict[str, str]:
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        stamp = str(int(time.time() * 1000))
        h5st = self.bridge.sign(function_id, text, SIGN_APP, APPID, CLIENT, client_version, stamp)
        return {
            "appid": APPID,
            "body": text,
            "client": CLIENT,
            "clientVersion": client_version,
            "functionId": function_id,
            "h5st": h5st,
            "lang": "zh_CN",
            "loginType": "3",
            "osVersion": "",
            "t": stamp,
            "uuid": self.uuid,
            "x-api-eid-token": "",
            "xAPIClientLanguage": "zh_CN",
            "xAPIRegion": "CN",
        }

    def api(
        self,
        function_id: str,
        body: Dict[str, Any],
        client_version: str = VERSION,
        page: str = PAGE,
    ) -> Dict[str, Any]:
        def send(_attempt: int) -> Tuple[int, str]:
            # 签名浏览器的页面请求会加 request-from: native，网关就按手机登录认，网页 thor 会被判成未登录。
            origin = page.split("/", 3)
            site = origin[0] + "//" + origin[2] if len(origin) >= 3 else "https://comment.m.jd.com"
            response = pool.post(
                API,
                data=self.form(function_id, body, client_version),
                headers={
                    "cookie": self.cookie,
                    "origin": site,
                    "referer": site + "/",
                    "user-agent": PC_UA,
                    "accept": "application/json, text/plain, */*",
                    "x-referer-page": page,
                },
                timeout=20,
                plain=True,
                watch_hot=False,
            )
            return response.status_code, response.text

        data = request_json(function_id, send, 2)
        self.ensure_login(data)
        return data

    def ensure_login(self, data: Dict[str, Any]) -> None:
        code = str(data.get("code") if data.get("code") is not None else "")
        message = str(data.get("message") or data.get("echo") or data.get("msg") or "")
        if code in ("3", "13") or "未登录" in message or "not login" in message.lower():
            detail = message or code
            raise LoginError(f"评价接口要求登录，WEBJD_COOKIE 里的 thor 失效了：{detail}")

    def pending(self) -> Tuple[List[Dict[str, Any]], int, int]:
        """返回可评价商品、待评价总数、有奖励的数量。有奖励的排在前面。"""
        found: List[Dict[str, Any]] = []
        seen = set()
        reward = 0
        total: Optional[int] = None
        ext: Optional[Dict[str, Any]] = None
        page = 1
        max_page = LIST_PAGES
        while page <= max_page:
            body = base_body()
            body.update({"status": "1", "page": str(page), "pageSize": "30", "tabType": "1", "version": "1"})
            if ext:
                body["pageExtParam"] = ext
            data = self.api("getUserAggregateCommentList", body)
            result = data.get("result") or {}
            info = result.get("userCommentListInfo") or {}
            groups = info.get("userCommentList") or []
            if page == 1:
                for tab in result.get("tabList") or []:
                    if str(tab.get("tabType") or "") == "1" and str(tab.get("count") or "").isdigit():
                        total = int(tab["count"])
                count_info = info.get("commentCountInfo") or {}
                if str(count_info.get("maxPage") or "").isdigit():
                    max_page = max(1, int(count_info["maxPage"]))
            if not groups:
                break
            for group in groups:
                for item in group.get("userAggregateCommentList") or []:
                    key = (str(item.get("orderId") or ""), str(item.get("wareId") or ""))
                    if not key[0] or not key[1] or key in seen:
                        continue
                    seen.add(key)
                    if is_bonus(item):
                        reward += 1
                    if is_product(item):
                        found.append(item)
            ext = result.get("pageExtInfo") if isinstance(result.get("pageExtInfo"), dict) else None
            count_info = info.get("commentCountInfo") or {}
            if str(count_info.get("hasNextPage") or "").lower() != "true":
                break
            page += 1
        if total is None:
            total = len(seen)
        found.sort(key=lambda item: 0 if is_bonus(item) else 1)
        return found, total, reward

    def edit_info(self, order_id: str, sku: str) -> Dict[str, Any]:
        body = base_body()
        body.update({"orderId": order_id, "sku": sku, "business": "1", "commentType": "1"})
        return self.api("commentEditInfo", body)

    def others(self, sku: str, shop_type: str) -> List[Dict[str, Any]]:
        # 商品页取的是 getLegoWareDetailComment。评价中心的 getCommentListPage 对一部分商品直接 403。
        body = {
            "shopType": shop_type or "0",
            "sku": int(sku) if sku.isdigit() else sku,
            "commentNum": 10,
            "source": "pc",
        }
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        page = f"https://item.jd.com/{sku}.html"

        def send(_attempt: int) -> Tuple[int, str]:
            stamp = str(int(time.time() * 1000))
            h5st = self.bridge.sign("getLegoWareDetailComment", text, ITEM_SIGN, ITEM_APPID, CLIENT, LIST_VERSION, stamp)
            response = pool.get(
                "https://api.m.jd.com/",
                params={
                    "functionId": "getLegoWareDetailComment",
                    "appid": ITEM_APPID,
                    "body": text,
                    "client": CLIENT,
                    "clientVersion": LIST_VERSION,
                    "h5st": h5st,
                    "loginType": "3",
                    "t": stamp,
                    "uuid": self.uuid,
                    "build": "100000",
                },
                headers={
                    "cookie": self.cookie,
                    "origin": "https://item.jd.com",
                    "referer": "https://item.jd.com/",
                    "user-agent": PC_UA,
                    "accept": "application/json, text/plain, */*",
                    "x-referer-page": page,
                },
                timeout=20,
                plain=True,
                watch_hot=False,
            )
            return response.status_code, response.text

        try:
            data = request_json("getLegoWareDetailComment", send, 2)
            self.ensure_login(data)
        except ApiError as exc:
            if exc.code == 403 or "HTTP 403" in str(exc):
                raise CommentSkip("评价列表 403，跳过") from exc
            print(f"  评价列表读取失败：{exc}")
            return []
        except (H5stError, CommentError) as exc:
            print(f"  评价列表读取失败：{exc}")
            return []
        return comment_infos(data)

    def upload(self, content: bytes) -> str:
        response = pool.post(
            UPLOAD_URL,
            files={"file": ("file.jpg", content, "image/jpeg")},
            headers={
                "cookie": self.cookie,
                "origin": "https://comment.m.jd.com",
                "referer": "https://comment.m.jd.com/",
                "user-agent": PC_UA,
            },
            timeout=30,
            plain=True,
            watch_hot=False,
        )
        try:
            data = response.json()
        except ValueError:
            return ""
        if str(data.get("id") or "") != "1":
            return ""
        msg = str(data.get("msg") or "")
        return msg if msg.startswith("jfs/") else ""

    def download(self, url: str, sku: str) -> bytes:
        try:
            response = pool.get(
                url,
                headers={"user-agent": PC_UA, "referer": f"https://item.jd.com/{sku}.html"},
                timeout=20,
                plain=True,
                watch_hot=False,
            )
        except (ProxyError, OSError):
            return b""
        if response.status_code != 200:
            return b""
        body = response.content or b""
        return body if is_jpeg(body) else b""


def floor_node(data: Dict[str, Any], kind: str) -> Dict[str, Any]:
    for floor in data.get("commentFloorList") or []:
        if floor.get("type") == kind and isinstance(floor.get(kind), dict):
            return floor[kind]
    return {}


def edit_fields(data: Dict[str, Any]) -> Dict[str, Any]:
    media = floor_node(data, "mediaEditFloor")
    score = floor_node(data, "productScoreFloor")
    source = media or score
    tags = ((source.get("commentTagInfo") or {}).get("commentTagList") or [])
    product = source.get("productAndScoreInfo") or {}
    shop = product.get("shopInfo") or {}
    return {
        "tags": [item for item in tags if item.get("id") and item.get("tagName")],
        "category": str(source.get("category") or ""),
        "comment_type": str(source.get("commentType") or "productTag"),
        "shop_id": str(shop.get("shopId") or ""),
        "shop_type": str(shop.get("shopType") or "0"),
        "order_type": as_int(source.get("orderType")),
        "survey": floor_node(data, "tradeCommentFloor").get("resultValue"),
    }


def pick_review(rows: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    comments = []
    for index, row in enumerate(rows):
        text = re.sub(r"\s+", " ", str(row.get("commentData") or "")).strip()
        images = []
        for image in row.get("pictureInfoList") or []:
            url = str(image.get("largePicURL") or image.get("picURL") or "")
            if jfs_path(url) and url not in images:
                images.append(url)
        nick = str(row.get("userNickName") or "").strip() or f"#{index}"
        if text or images:
            comments.append({"nick": nick, "content": text, "images": images})
    texts = [item for item in comments if len(item["content"]) > PICK_LEN]
    if not texts:
        texts = [item for item in comments if item["content"]]
    chosen = random.choice(texts) if texts else None
    images: List[str] = []
    pool = [item for item in comments if chosen is None or (item is not chosen and item["nick"] != chosen["nick"])]
    random.shuffle(pool)
    for item in pool:
        for url in item["images"]:
            if url not in images:
                images.append(url)
            if len(images) >= MAX_IMAGE:
                return (chosen or {}).get("content", ""), images
    return (chosen or {}).get("content", ""), images[:MAX_IMAGE]


def build_content(title: str, borrowed: str) -> str:
    text = (borrowed or "").strip()
    if not text:
        text = random.choice(PRESET_COMMENTS)
        name = re.sub(r"\s+", "", title)[:12]
        if name and random.random() < 0.5:
            text = f"这款{name}" + text.replace("收到货了", "收到了", 1)
    extra = "整体来说做工和用料都不错，用起来很顺手，值得推荐，下次还会再来。"
    while len(text) < MIN_CONTENT:
        text = (text + "，" + extra).strip("，")
    return text[:500]


def publish(client: CommentClient, item: Dict[str, Any], fields: Dict[str, Any], content: str, pictures: List[str]) -> Tuple[str, str]:
    body = base_body()
    body.update(
        {
            "orderId": str(item.get("orderId") or ""),
            "productId": str(item.get("wareId") or ""),
            "commentScore": "5",
            "commentData": content,
            "pictureInfoList": [{"picUrl": path} for path in pictures],
            "videoInfoList": [],
            "anonymousFlag": "1",
            "addPictureFlag": "0",
            "isCommentTagContent": "1" if fields["tags"] else "0",
            "commentTags": [],
            "verticalTagList": [{"tagId": tag["id"], "tagName": tag["tagName"]} for tag in fields["tags"]],
            "shopId": fields["shop_id"] or str(item.get("shopId") or ""),
            "shopType": fields["shop_type"] or str(item.get("shopType") or "0"),
            "commentType": fields["comment_type"] or "productTag",
        }
    )
    data = client.api("pubComment", body)
    message = str(data.get("message") or "")
    if "已评价" in message or "重复" in message:
        return "done", message
    ok = str(data.get("code") or "") == "0" and (
        str(data.get("result") or "") == "0" or str(data.get("resultCode") or "") == "1" or "成功" in message
    )
    if not ok:
        return "fail", message or str(data.get("code") or "提交失败")
    return "ok", message


def trade_comment(client: CommentClient, item: Dict[str, Any], fields: Dict[str, Any]) -> None:
    survey_id, answers = survey_answers(fields.get("survey"))
    if not survey_id or not answers:
        return
    survey = {"id": survey_id, "listAnswer": json.dumps(answers, ensure_ascii=False, separators=(",", ":"))}
    body = base_body()
    body.update(
        {
            "shopId": fields["shop_id"] or str(item.get("shopId") or ""),
            "shopType": fields["shop_type"] or str(item.get("shopType") or "0"),
            "orderId": str(item.get("orderId") or ""),
            "surveyJson": json.dumps(survey, ensure_ascii=False, separators=(",", ":")),
            "tags": "",
            "content": "",
            "bizType": "1",
            "orderType": fields["order_type"],
            "shipmentType": 70,
        }
    )
    try:
        data = client.api("tradeComment", body)
    except (ApiError, H5stError, CommentError, ProxyError) as exc:
        print(f"  店铺评价失败：{exc}")
        return
    result = str(data.get("resultValue") or "")
    if str(data.get("code") or "") == "0" and "true" in result:
        print("评价 店铺服务：已完成")
        return
    print(f"  店铺评价失败：{result[:80] or data.get('code')}")


def finish_line(name: str) -> None:
    print(f"评价 {name}：已完成")


def comment_account(cookie: str, pin: str, limit: int) -> int:
    client = CommentClient(cookie, pin)
    try:
        items, total, reward = client.pending()
        print(f"待评价 {total} 个，有奖励 {reward} 个")
        if not items:
            print("没有可评价的商品")
            return 0
        done = 0
        for item in items:
            if done >= limit:
                break
            name = short_name(str(item.get("wname") or ""))
            sku = str(item.get("wareId") or "")
            bonus = is_bonus(item)
            mark = "，带奖励" if bonus else ""
            print(f"\n订单 {item.get('orderId')} {name}{mark}")
            try:
                fields = edit_fields(client.edit_info(str(item.get("orderId") or ""), sku))
                borrowed, images = pick_review(client.others(sku, fields["shop_type"]))
                content = build_content(name, borrowed)
                pictures = []
                for raw in images:
                    image = client.download(original_url(raw), sku)
                    uploaded = client.upload(image) if image else ""
                    if uploaded:
                        pictures.append(uploaded)
                if bonus and not pictures:
                    print(f"评价 {name}：有奖励需要带图，跳过")
                    continue
                result, message = publish(client, item, fields, content, pictures)
            except CommentSkip as exc:
                print(f"评价 {name}：{exc}")
                continue
            except (LoginError, HotSkip):
                raise
            except (ApiError, H5stError, CommentError, ProxyError) as exc:
                print(f"评价 {name}：{exc}")
                continue
            if result == "ok":
                done += 1
                finish_line(name)
                trade_comment(client, item, fields)
            elif result == "done":
                print(f"评价 {name}：已经评价过")
            else:
                done += 1
                print(f"评价 {name}：{message or '失败'}")
            pause(random.randint(*COMMENT_GAP), "评价间隔")
        print(f"本号评价完成 {done} 个商品")
        return done
    finally:
        client.close()


def main() -> None:
    notify(
        "环境变量 WEBJD_COOKIE：www.jd.com 登录后的 Cookie，里面要有 thor。多账号用 & 或换行，账号名取 pin，没有就用 _pst。",
        "环境变量 PINGJIA_NUM：每个账号每次最多评价几个商品，不填 5 个，最多 20 个。",
    )
    raw = (os.environ.get("WEBJD_COOKIE") or "").strip()
    if not raw:
        print("没有 WEBJD_COOKIE，自动评价要网页登录的 thor，手机端 JD_COOKIE 用不了")
        return
    accounts, mobile = split_web_cookies(raw)
    if mobile:
        print(f"跳过 {mobile} 段手机端 Cookie：WEBJD_COOKIE 要填网页登录的 thor")
    if not accounts:
        print("WEBJD_COOKIE 里没有可用账号。请贴 www.jd.com 登录后的 Cookie，里面要有 thor")
        return
    limit = comment_limit()
    print(f"网页账号 {len(accounts)} 个，每个最多评价 {limit} 个商品")
    failed = 0
    total = len(accounts)
    for index, cookie in enumerate(accounts, 1):
        name = account_pin(cookie) or "unknown"
        print(f"\n======== 账号{index}/{total}：{name} ========")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        begin_attempt_earnings()
        ok = False
        for attempt in range(1, ACCOUNT_ATTEMPTS + 1):
            try:
                comment_account(prepare_web_cookie(cookie), name, limit)
                ok = True
                break
            except LoginError as exc:
                print(f"账号 {name} 网页 Cookie 已失效: {exc}")
                break
            except HotSkip as exc:
                print(exc)
                ok = True
                break
            except (ProxyError, H5stError, ApiError, ValueError) as exc:
                if attempt >= ACCOUNT_ATTEMPTS:
                    print(f"账号 {name} 连续{ACCOUNT_ATTEMPTS}次失败，跳过: {exc}")
                    break
                print(f"账号 {name} 第{attempt}次失败: {exc}")
                try:
                    pool.on_retry()
                except ProxyError as proxy_exc:
                    print(proxy_exc)
                    break
                pause(5)
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ValueError(f"{failed}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError,))
