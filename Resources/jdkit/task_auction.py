# -*- coding: utf-8 -*-
"""拍卖猜价格、浏览任务和邀请助力。京豆拍卖 jd_jdpm.py 在用。

题目是 guessPriceVoList，每题有 auctionId、smallOption、largeOption。
correctOption 是空的。题目都是已结束的拍卖，成交价用 getBiddingRealTimeResult
按 auctionId 查，paimaiStatus=3 时 currentPrice 就是成交价，落在哪个区间就选哪个。
查不到成交价时，只有对应脚本的随便猜开关打开才从选项里猜。
题目接口没有返回时，从活动页面正文里取 guessPriceVoList。

提交猜价是 auction.soa.query.channel.floors，floorCode 为 auctionDoTaskV2。
任务列表 sceneCode 是 task_list_v2。邀请助力是 common_do_task，body 带 inviteCode。
自己的助力码在任务列表 extMap.inviteCode，按 pt_pin 记在 cache/auction_invite.json。

京豆累计 rewardName 正好是京豆、或以京豆结尾的数量。猜价返回的 actualReward 也计入。
京豆频道任务奖励和其他奖品不计入。
签名和请求都从各自活动页面里的浏览器发出。
"""

import json
import os
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlencode

from account_common import pause, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import TYPE_BROWSE, as_int, assignment_of, compact, success_rewards, task_done, titled
from task_farm import assist_limit, assist_priority, load_invite_cache, note_invite_code
from task_interact import (
    ACTION_DO,
    ACTION_RECEIVE,
    BROWSE_EXTRA_SECONDS,
    SUB_COMPLETED,
    SUB_DONE,
    SUB_RECEIVED,
    InteractClient,
    busy_check,
    venue_item,
    venue_wait,
)

API = "https://api.m.jd.com/api"

APPID = "auctionChannel"
H5ST_APP = "d8c25"
CLIENT = "m"
CLIENT_VERSION = "16.1.90"
AREA = "12_978_4459_36521"
BABEL_CHANNEL = "ttt1"
GUESS_CHANNEL = "12"
GUESS_GOODS_GROUP = "24465961"
GUESS_PAGE_SOURCE = "111"
GUESS_SOURCE_PAGE = "17"
AUCTION_ENDED = 3
TASK_CHANNEL = "13"
TASK_SCENE = "task_list_v2"
GUESS_FLOOR = "auctionDoTaskV2"
ACTIVITY = "京豆拍卖"
INVITE_CACHE = os.path.join("cache", "auction_invite.json")
DEFAULT_ASSIST_TIMES = 10

BIZ_BUSY = (-106, -205)
BROWSE_WAIT_SECONDS = 8
MAX_GUESS = 6

ANSWER_KEYS = (
    "correctOptionId",
    "rightOptionId",
    "answerOptionId",
    "answerId",
    "rightId",
    "correctId",
)
ANSWER_FLAGS = ("correctOption", "correct", "isCorrect", "isRight", "isAnswer", "answerFlag", "rightFlag", "hitFlag")
GUESSED_KEYS = ("userOptionId", "myOptionId", "selectedOptionId", "guessOptionId")
OPTION_LIST_KEYS = ("optionList", "options", "optionInfo", "guessOptionList", "priceOptionList")
NAME_KEYS = ("skuName", "auctionName", "productName", "shortTitle", "title", "name")

_assisted: Dict[str, int] = {}


def times_limit() -> int:
    return assist_limit("AUCTION_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def auction_assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def direct_codes() -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 inviteCode。"""
    raw = os.environ.get("AUCTION_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"inviteCode=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and not re.search(r"inviteCode=", text, re.I):
            add(text)
    return codes


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力好友，后面的号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = cache.get(pin, "")

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        if not code or code in seen or (own and code == own) or auction_assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("好友", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, cache.get(first_pin, ""))
    for priority in assist_priority("AUCTION_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


def env_on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def flag_true(value: Any) -> bool:
    if value is True or value == 1:
        return True
    return str(value).strip().lower() in {"1", "true", "y", "yes"}


def first_text(node: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        text = str(node.get(key) or "").strip()
        if text and text not in {"null", "None"}:
            return text
    return ""


def parse_maybe(text: str) -> Any:
    raw = (text or "").strip()
    if not raw or raw[0] not in "{[":
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


class AuctionClient(InteractClient):
    """猜价格，可选再做频道里的浏览任务。页面、成交价 appType 和随便猜开关由入口脚本覆盖。"""

    page = ""
    area = AREA
    uemps = "0-2-0"
    price_app_type = 2
    random_env = "AUCTION_GUESS_RANDOM"
    home_ext = True
    submit_ext = True
    do_browse = True
    guess_pages: Tuple[Tuple[str, str], ...] = ()

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.streak = 1
        self.missed = False
        self.guessed: set = set()
        self.invite_code = ""

    def call(
        self,
        function_id: str,
        body: Dict[str, Any],
        extra: Optional[Dict[str, str]] = None,
        form_appid: str = APPID,
        h5st_app: str = H5ST_APP,
        client: str = CLIENT,
        client_version: str = CLIENT_VERSION,
        with_ext: bool = False,
        watch_hot: bool = True,
    ) -> Dict[str, Any]:
        body_text = compact(body)

        def send(_attempt: int):
            bridge = self.bridge()
            stamp = str(int(time.time() * 1000))
            params = {
                "appid": form_appid,
                "client": client,
                "clientVersion": client_version,
                "area": self.area,
                "gps_area": self.area,
                "t": stamp,
                "uemps": self.uemps,
                "loginType": "2",
                "loginWQBiz": "",
                "functionId": function_id,
            }
            if with_ext:
                params["ext"] = compact({"prstate": "0"})
            if extra:
                params.update(extra)
            url = API + "?" + urlencode(params)
            form = {"body": body_text, "x-api-eid-token": self.eid_token}
            form["h5st"] = bridge.sign(function_id, body_text, h5st_app, form_appid, client, client_version, stamp)
            return page_send(bridge, url, form, self.cookie, watch_hot=watch_hot)

        return request_json(function_id, send, self.retries, check=busy_check(BIZ_BUSY, self.retries, biz_of))

    def located(self, body: Dict[str, Any]) -> Dict[str, Any]:
        profile = getattr(self, "profile", None)
        area = str(getattr(profile, "area", "") or self.area)
        merged = dict(body)
        merged.setdefault("gps_area", area)
        merged.setdefault("geoLng", str(getattr(profile, "longitude", "") or ""))
        merged.setdefault("geoLat", str(getattr(profile, "latitude", "") or ""))
        return merged

    def page_text(self, url: str = "") -> str:
        _status, text, _wl = page_send(self.bridge(), url or self.page, {}, self.cookie, "GET")
        return text

    def load_questions(self, url: str = "") -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """题目在各页面正文的 guessPriceVoList。旧首页接口剩余 0 时不再挡住页面上还能猜的题。"""
        questions: List[Dict[str, Any]] = []
        remain: Optional[int] = None
        home_error = ""
        try:
            questions, remain = questions_from_page(self.page_text(url))
        except (ApiError, H5stError) as exc:
            home_error = str(exc)
        if not questions:
            try:
                data = self.call(
                    "auction.soa.interactive.home",
                    {
                        "goodsGroupIds": [GUESS_GOODS_GROUP],
                        "pageSource": GUESS_PAGE_SOURCE,
                        "channelId": GUESS_CHANNEL,
                        "queryReceiveTimes": 1,
                        "sourcePage": GUESS_SOURCE_PAGE,
                    },
                    with_ext=self.home_ext,
                )
                ensure_ok(data, "查询猜价格")
                questions, remain = collect_questions(data)
            except (ApiError, H5stError) as exc:
                if not home_error:
                    home_error = str(exc)
        if not questions and home_error:
            print(f"查询猜价格：{home_error}")
        self.fill_answers(questions)
        return questions, remain

    def fill_answers(self, questions: List[Dict[str, Any]]) -> None:
        """题目是已结束的拍卖，按成交价落在哪个区间定答案。"""
        need = [item for item in questions if not item.get("answer") and not item.get("done")]
        need = [item for item in need if item["id"] not in self.guessed and item["id"].isdigit()]
        if not need:
            return
        try:
            data = self.call(
                "getBiddingRealTimeResult",
                {
                    "ids": [int(item["id"]) for item in need],
                    "appType": self.price_app_type,
                    "idType": 1,
                    "clientInfo": {"businessId": "channel-front"},
                    "uniformBizInfo": {"tenantId": "1024", "buId": "301", "channelId": "", "ua": "APP"},
                },
            )
        except (ApiError, H5stError) as exc:
            print(f"查询成交价：{exc}")
            return
        rows = data.get("data") if isinstance(data.get("data"), dict) else {}
        for item in need:
            row = rows.get(item["id"])
            if not isinstance(row, dict) or as_int(row.get("paimaiStatus")) != AUCTION_ENDED:
                continue
            try:
                price = float(row.get("currentPrice"))
            except (TypeError, ValueError):
                continue
            hits = [
                option["id"]
                for option in item["options"]
                if option.get("low") is not None and option["low"] <= price <= option["high"]
            ]
            if len(hits) == 1:
                item["answer"] = hits[0]

    def submit_guess(self, question: Dict[str, Any], option_id: str) -> Dict[str, Any]:
        auction_id = question["id"]
        try:
            auction_value: Any = int(auction_id)
        except (TypeError, ValueError):
            auction_value = auction_id
        data = self.call(
            "auction.soa.query.channel.floors",
            self.located(
                {
                    "floorCode": GUESS_FLOOR,
                    "guessAuctionId": auction_value,
                    "optionId": str(option_id),
                    "useCard": "0",
                }
            ),
            with_ext=self.submit_ext,
        )
        return unwrap_guess(data)

    def guess_all(self, label: str = "", url: str = "") -> None:
        title = f"{label} 猜价格" if label else "猜价格"
        if label and url:
            print(f"{label}：{url.split('?')[0]}")
        answered = False
        for _ in range(MAX_GUESS + 12):
            try:
                questions, remain = self.load_questions(url)
            except (ApiError, H5stError) as exc:
                print(f"{title}：{exc}")
                return
            pending = [item for item in questions if not item.get("done") and item["id"] not in self.guessed]
            if remain == 0:
                print(f"{title}：今天已经猜完")
                return
            if not pending:
                if not answered:
                    print(f"{title}：没有可猜的题目")
                return
            question = pending[0]
            option, how = choose_option(question, env_on(self.random_env))
            if option is None:
                name = question.get("name") or question["id"]
                print(f"{title} {name}：没查到成交价，跳过。要随便猜就把 {self.random_env} 设为 1")
                return
            times = as_int(question.get("times"), self.streak) or self.streak
            name = str(question.get("name") or question["id"])
            option_name = option.get("name") or option["id"]
            print(f"{title} {name}：{how} {option_name}")
            try:
                data = self.submit_guess(question, option["id"])
                ensure_ok(data, title)
            except (ApiError, H5stError) as exc:
                text = str(exc)
                self.guessed.add(question["id"])
                print(f"{title} {name}：{text}")
                if any(word in text for word in ("明天0点", "历史战况", "明天再来", "机会已用完")):
                    continue
                return
            answered = True
            self.guessed.add(question["id"])
            hit, left = self.report_guess(f"{label} {name}".strip(), data)
            if left == 0:
                return
            # 页面猜错一次后，当天后面的题都按第 1 次连胜提交
            self.missed = self.missed or not hit
            self.streak = 1 if self.missed else times + 1
        if not answered:
            print(f"{title}：没有可猜的题目")

    def report_guess(self, name: str, data: Dict[str, Any]) -> Tuple[bool, Optional[int]]:
        result = inner_result(data)
        message = str(result.get("popMessage") or "").strip()
        sub = str(result.get("popSubMessage") or "").strip()
        text = message if not sub else f"{message} {sub}".strip()
        state = result.get("guessState")
        hit = str(state) in {"1", "true"} or "猜中" in text
        beans = bean_gain(data) or as_int(result.get("actualReward"))
        self.beans += beans
        title = f"猜价格 {name}"
        if text:
            print(f"{title}：{text}")
        if beans:
            print(f"{title}：京豆🥔 x{beans}")
        elif not text:
            print(f"{title}：已完成")
        left = result.get("remainGuessNum")
        return hit, as_int(left, -1) if left is not None else None

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "interact_pre_executor",
            self.located(
                {
                    "channelId": TASK_CHANNEL,
                    "channel": 0,
                    "babelChannel": BABEL_CHANNEL,
                    "queryReceiveTimes": 1,
                }
            ),
            {"channelCode": "auction", "sceneCode": TASK_SCENE},
        )
        ensure_ok(data, "查询任务")
        result = inner_result(data)
        ext = result.get("extMap") if isinstance(result.get("extMap"), dict) else {}
        code = str(ext.get("inviteCode") or "").strip()
        if code:
            self.invite_code = code
        rows = ((result.get("taskInfo") or {}).get("taskList")) or []
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, dict)]

    def do_task(self, body: Dict[str, Any]) -> Dict[str, Any]:
        data = self.call("common_do_task", self.located(body))
        ensure_ok(data, "做任务")
        return data

    def browse_all(self) -> None:
        try:
            tasks = self.task_list()
        except (ApiError, H5stError) as exc:
            print(f"查询任务：{exc}")
            return
        if not tasks:
            print("任务列表是空的")
            return
        for task in tasks:
            if as_int(task.get("assignmentType")) != TYPE_BROWSE:
                self.skip_other(task)
                continue
            self.browse(task)

    def skip_other(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "").strip()
        if "小组件" not in name:
            return
        if task.get("completionFlag"):
            print(f"{name}：已完成")
            return
        print(f"{name}：需要从桌面打开，跳过")

    def browse(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "浏览").strip()
        title = titled("浏览", name)
        if task_done(task):
            print(f"{title}：已完成")
            return
        if as_int(task.get("canReceiveTimes")) > 0:
            self.claim(task, title)
            return
        item = venue_item(task)
        if not item:
            print(f"{title}：没有可浏览的入口")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        item_id = str(item.get("itemId") or "")
        jump = str(item.get("url") or item.get("jumpUrl") or "")
        body = task_body(assignment_id, item_id, ACTION_RECEIVE, jump, False)
        try:
            started = self.do_task(body)
        except ApiError as exc:
            print(f"{title}：{exc}")
            return
        sub = assignment_sub(started)
        if sub == SUB_COMPLETED or "已完成" in assignment_msg(started):
            print(f"{title}：已完成")
            return
        if sub == SUB_DONE and bean_gain(started):
            self.report_task(title, started)
            return
        if sub not in SUB_RECEIVED and sub != SUB_DONE:
            print(f"{title}：{assignment_msg(started) or sub}")
            return
        seconds = venue_wait(task, BROWSE_WAIT_SECONDS, BROWSE_EXTRA_SECONDS)
        print(f"{title}：等待 {seconds} 秒")
        pause(seconds)
        try:
            finished = self.do_task(task_body(assignment_id, item_id, ACTION_DO, jump, False))
        except ApiError as exc:
            print(f"{title}：{exc}")
            return
        info = assignment_info(finished)
        need_claim = as_int(info.get("canAddReceiveTimes")) > 0 or (
            assignment_sub(finished) == SUB_DONE and bean_gain(finished) == 0
        )
        if need_claim:
            self.claim(task, title, item_id, jump)
            return
        self.report_task(title, finished)

    def claim(
        self,
        task: Dict[str, Any],
        title: str,
        item_id: str = "",
        jump: str = "",
    ) -> None:
        if not item_id:
            item = venue_item(task)
            item_id = str((item or {}).get("itemId") or "1")
            jump = jump or str((item or {}).get("url") or (item or {}).get("jumpUrl") or "")
        assignment_id = str(task.get("encryptAssignmentId") or "")
        try:
            data = self.do_task(task_body(assignment_id, item_id, ACTION_DO, jump, True))
        except ApiError as exc:
            print(f"{title}：{exc}")
            return
        self.report_task(title, data)

    def report_task(self, title: str, data: Dict[str, Any]) -> None:
        self.gain(title, bean_gain(data))

    def remember_invite(self) -> None:
        pin = str(getattr(self.profile, "pt_pin", "") or "")
        try:
            self.task_list()
        except (ApiError, H5stError) as exc:
            print(f"查询助力码：{exc}")
        if not self.invite_code:
            try:
                self.invite_code = invite_from_page(self.page_text())
            except (ApiError, H5stError) as exc:
                print(f"查询助力码：{exc}")
        if pin:
            note_invite_code(INVITE_CACHE, pin, self.invite_code)

    def assist_one(self, code: str) -> Tuple[str, str, int]:
        data = self.call(
            "common_do_task",
            self.located(
                {
                    "channelId": TASK_CHANNEL,
                    "inviteCode": code,
                    "actionType": ACTION_DO,
                    "ext": {"channel": 0},
                }
            ),
            watch_hot=False,
        )
        top = str(data.get("code"))
        code_no, message = biz_of(data)
        text = message or str(data.get("message") or data.get("msg") or "")
        if "未登录" in text or top in {"3", "13", "302"}:
            raise ApiError(f"未登录: {text}", data.get("code"), data)
        result = inner_result(data)
        done = result.get("assignmentResult") if isinstance(result.get("assignmentResult"), dict) else {}
        sub = str(done.get("subCode") or "")
        beans = bean_gain(data)
        if top in {"0", "200"} and code_no == 0 and sub in {"", "0"} and not any(
            word in text for word in ("失败", "不能", "无法")
        ):
            return "ok", text or "已完成", beans
        if any(word in text for word in ("足够", "上限", "已满")):
            return "full", text or "助力次数用完啦", 0
        if any(word in text for word in ("自己",)):
            return "self", text or "不能给自己助力", 0
        if any(word in text for word in ("已经", "已助力", "助力过")):
            return "done", text or "已帮好友助力过了", 0
        return "fail", text or str(code_no or "助力没有记上"), 0

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "好友":
            return
        from author_tasks import note_author_assist

        note_author_assist(ACTIVITY, self.profile.pt_pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if auction_assist_full(code):
                continue
            if self.invite_code and code == self.invite_code:
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                status, message, beans = self.assist_one(code)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                title = f"助力 {label}"
                if beans:
                    self.gain(title, beans)
                else:
                    print(f"{title}：已完成")
                self._note_author(label, "ok", "已完成")
                return
            if status == "full":
                note_assist_full(code)
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)

    def run(self, pairs: Optional[List[Tuple[str, str]]] = None) -> None:
        try:
            self.remember_invite()
            self.assist_many(pairs or [])
            pages = self.guess_pages or (("", self.page),)
            for label, url in pages:
                self.guess_all(label, url)
            if self.do_browse:
                self.browse_all()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def unwrap_guess(data: Dict[str, Any]) -> Dict[str, Any]:
    """猜价楼层包在 auctionDoTaskV2 里，摊平成和其他接口一样的 data。"""
    block = data.get(GUESS_FLOOR)
    if not isinstance(block, dict):
        return data
    inner = block.get("data") if isinstance(block.get("data"), dict) else {}
    code = block.get("code")
    if code is None:
        code = data.get("code")
    return {"code": code, "message": block.get("msg") or data.get("msg") or "", "data": inner}


def questions_from_page(text: str) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """一页里可能有多组题目，都收进来。剩余次数取各组里最大的。"""
    marker = '"guessPriceVoList":'
    found: List[Dict[str, Any]] = []
    remain: Optional[int] = None
    pos = 0
    while True:
        pos = text.find(marker, pos)
        if pos < 0:
            break
        try:
            rows, end = json.JSONDecoder().raw_decode(text, pos + len(marker))
        except json.JSONDecodeError:
            pos += len(marker)
            continue
        if not isinstance(rows, list):
            pos = end
            continue
        window = text[pos:pos + 50000]
        matched = re.search(r'"remainGuessNum"\s*:\s*(-?\d+)', window)
        payload: Dict[str, Any] = {"guessPriceVoList": rows}
        if matched:
            number = int(matched.group(1))
            payload["remainGuessNum"] = number
            remain = number if remain is None else max(remain, number)
        part, part_remain = collect_questions(payload)
        found.extend(part)
        if part_remain is not None:
            remain = part_remain if remain is None else max(remain, part_remain)
        pos = end
    return dedupe_questions(found), remain


def invite_from_page(text: str) -> str:
    matched = re.search(r'"inviteCode"\s*:\s*"([^"]+)"', text)
    return matched.group(1).strip() if matched else ""


def biz_of(data: Dict[str, Any]) -> Tuple[int, str]:
    """没有 bizCode 的返回（猜价格）当成功。"""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    message = str(inner.get("bizMsg") or data.get("message") or data.get("msg") or "")
    return as_int(inner.get("bizCode"), 0 if "bizCode" not in inner else -1), message


def ensure_ok(data: Dict[str, Any], label: str) -> None:
    code = str(data.get("code"))
    message = str(data.get("message") or data.get("msg") or "")
    biz, biz_msg = biz_of(data)
    text = message + biz_msg
    if "未登录" in text or "登录态" in text or code in {"3", "13", "302"}:
        raise ApiError(f"未登录: {text or code}", data.get("code"), data)
    if code not in {"0", "200"}:
        raise ApiError(f"{label}失败: {message or code}", data.get("code"), data)
    if biz not in (0,):
        raise ApiError(f"{label}失败: {biz_msg or biz}", biz, data)


def inner_result(data: Dict[str, Any]) -> Dict[str, Any]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    result = inner.get("result") if isinstance(inner.get("result"), dict) else {}
    return result


def assignment_info(data: Dict[str, Any]) -> Dict[str, Any]:
    info = assignment_of(data).get("assignmentInfo")
    return info if isinstance(info, dict) else {}


def assignment_sub(data: Dict[str, Any]) -> str:
    return str(assignment_of(data).get("subCode") or "")


def assignment_msg(data: Dict[str, Any]) -> str:
    return str(assignment_of(data).get("msg") or "")


def bean_gain(data: Dict[str, Any]) -> int:
    result = inner_result(data)
    total = 0
    blocks = [result.get("assignmentResult"), result.get("signAssignmentResult")]
    if not blocks[0] and not blocks[1]:
        blocks = [result]
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for row in success_rewards(block):
            name = str(row.get("rewardName") or row.get("prizeName") or "")
            if name == "京豆" or name.endswith("京豆"):
                total += as_int(row.get("quantity") if row.get("quantity") is not None else row.get("rewardValue"))
    return total


def task_body(
    assignment_id: str,
    item_id: str,
    action: int,
    jump: str,
    claim: bool,
) -> Dict[str, Any]:
    ext: Dict[str, Any] = {"channel": 0}
    if jump:
        ext["jumpUrl"] = jump
    if claim:
        ext["doReceiveRewards"] = 1
    return {
        "channelId": TASK_CHANNEL,
        "actionType": action,
        "itemId": item_id,
        "assignmentId": assignment_id,
        "ext": ext,
    }


def collect_questions(payload: Any) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    found: List[Dict[str, Any]] = []
    remain: Optional[int] = None

    def walk(node: Any, depth: int) -> None:
        nonlocal remain
        if depth > 14:
            return
        if isinstance(node, str):
            parsed = parse_maybe(node)
            if parsed is not None:
                walk(parsed, depth + 1)
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if "remainGuessNum" in node:
            remain = as_int(node.get("remainGuessNum"), 0)
        question = as_question(node)
        if question:
            found.append(question)
        for value in node.values():
            walk(value, depth + 1)

    walk(payload, 0)
    return dedupe_questions(found), remain


def as_question(node: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    auction_id = node.get("guessAuctionId")
    if auction_id in (None, "") and option_pair(node):
        auction_id = node.get("auctionId")
    if auction_id in (None, ""):
        return None
    auction_id = str(auction_id)
    options = options_of(node, auction_id)
    if not options:
        options = [
            {"id": auction_id + "0", "name": "选项一"},
            {"id": auction_id + "1", "name": "选项二"},
        ]
    answer = answer_of(node, options)
    done = already_guessed(node, options)
    times = node.get("consecutiveTimes")
    return {
        "id": auction_id,
        "name": first_text(node, NAME_KEYS),
        "options": options,
        "answer": answer,
        "done": done,
        "times": times,
    }


def option_pair(node: Dict[str, Any]) -> List[Dict[str, Any]]:
    """interactive.home 的题目：smallOption 和 largeOption 两个价格区间。"""
    pair = [node.get("smallOption"), node.get("largeOption")]
    if all(isinstance(item, dict) for item in pair):
        return pair
    return []


def options_of(node: Dict[str, Any], auction_id: str) -> List[Dict[str, Any]]:
    rows: List[Any] = option_pair(node)
    for key in () if rows else OPTION_LIST_KEYS:
        value = node.get(key)
        if isinstance(value, list):
            rows = value
            break
    options = []
    for row in rows:
        if isinstance(row, str):
            options.append({"id": row, "name": row})
            continue
        if not isinstance(row, dict):
            continue
        option_id = str(row.get("optionId") or row.get("id") or "")
        if option_id.isdigit() and len(option_id) <= 2:
            option_id = auction_id + option_id
        if not option_id:
            continue
        name = first_text(row, ("optionTitle", "optionName", "name", "desc", "text", "priceRange", "range", "title"))
        if not name:
            low = row.get("lowerBound", row.get("lowPrice", row.get("minPrice")))
            high = row.get("upperBound", row.get("highPrice", row.get("maxPrice")))
            if low is not None and high is not None:
                name = f"{low}～{high}"
        if answer_flag(row):
            row["_answer"] = True
        option = {"id": option_id, "name": name or option_id, "_answer": bool(row.get("_answer"))}
        try:
            option["low"], option["high"] = float(row["lowerBound"]), float(row["upperBound"])
        except (KeyError, TypeError, ValueError):
            pass
        options.append(option)
    if options:
        return options
    return []


def answer_flag(row: Dict[str, Any]) -> bool:
    for key in ANSWER_FLAGS:
        if key in row and flag_true(row.get(key)):
            return True
    return False


def answer_of(node: Dict[str, Any], options: List[Dict[str, Any]]) -> str:
    ids = {item["id"] for item in options}
    for key in ANSWER_KEYS:
        value = str(node.get(key) or "")
        if value and value in ids:
            return value
    marked = [item["id"] for item in options if item.get("_answer")]
    if len(marked) == 1:
        return marked[0]
    return ""


def already_guessed(node: Dict[str, Any], options: List[Dict[str, Any]]) -> bool:
    if flag_true(node.get("hasGuess")) or flag_true(node.get("guessed")) or flag_true(node.get("haveGuess")):
        return True
    state = node.get("guessState")
    if option_pair(node) and isinstance(state, (int, float)) and not isinstance(state, bool):
        return True
    ids = {item["id"] for item in options}
    for key in GUESSED_KEYS:
        value = str(node.get(key) or "")
        if value and value in ids:
            return True
    return False


def dedupe_questions(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered: List[Dict[str, Any]] = []
    index: Dict[str, int] = {}
    for row in rows:
        key = row["id"]
        if key not in index:
            index[key] = len(ordered)
            ordered.append(row)
            continue
        current = ordered[index[key]]
        if row.get("answer") and not current.get("answer"):
            current["answer"] = row["answer"]
        if row.get("name") and not current.get("name"):
            current["name"] = row["name"]
        if len(row.get("options") or []) > len(current.get("options") or []):
            current["options"] = row["options"]
        current["done"] = bool(current.get("done") or row.get("done"))
        if row.get("times") not in (None, "") and current.get("times") in (None, ""):
            current["times"] = row["times"]
    return ordered


def choose_option(question: Dict[str, Any], random_ok: bool = False) -> Tuple[Optional[Dict[str, str]], str]:
    options = question.get("options") or []
    answer = str(question.get("answer") or "")
    for option in options:
        if option.get("id") == answer:
            return {"id": option["id"], "name": option.get("name") or option["id"]}, "答案"
    if random_ok and options:
        picked = random.choice(options)
        return {"id": picked["id"], "name": picked.get("name") or picked["id"]}, "随便猜"
    return None, ""

