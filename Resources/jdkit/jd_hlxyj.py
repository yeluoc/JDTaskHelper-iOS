# -*- coding: utf-8 -*-
'''
new Env('好礼许愿机');
16 12 * * * jd_hlxyj.py
版本：20261127
'''
"""
好礼许愿机做任务、许愿，以及好礼频道连签。

数据来自 Fiddler 抓包 好礼许愿机.har（2026-11-19）和 好礼许愿机修复.har（2026-11-27）。
许愿机页面 https://pro.m.jd.com/mall/active/2RJ7ot8kUkU5iciABi62Ds7TZ1Ks/index.html
babelChannel=ttt17。好礼频道页面
https://pro.m.jd.com/mall/active/fvgEmgFdUtWmm1EwDAobGSX5XME/index.html
babelChannel=ttt3。

1. 好礼频道签到  这次抓包已经签过，没有签到请求。按楼层 ifloors/00042365：
                 interact_pre_executor  channelCode=gift sceneCode=sign_floor
                 interact_executor      sceneCode=sign，assignmentType=5，actionType=0
                 appid=Bigsale，h5st appId=7f3ea。
                 ext.sign1.status=2 或 completionFlag 是今天已签。
2. 任务列表      apTaskList        linkId=-DpYR0ko4R53PdwLHsS_iQ  h5st 固定为 null
3. 会场          apTaskDetail      不签 h5st
4. 领取浏览      apStartTaskTime   h5st appId=acb1e
5. 完成浏览      apDoLimitTimeTask h5st appId=ebecc，只带 linkId
6. 许愿首页      interact_executor channelCode=gift sceneCode=wish_machine_home
                 appid=newtry，h5st appId=35fa0。场次 activityCode 从许愿机页面读取。
                 次数看 leftWishNum。
7. 许愿          interact_executor sceneCode=wish_machine_make
                 targetId 用首页商品的 skuId。已经许过的商品优先。
8. 不计时浏览    BROWSE_CHANNEL、BROWSE_RTB 里 timeLimitSwitch 不是 1 或 2 的。
                 先 apTaskDetail，再 apsDoTask。h5st appId=54ed7。
9. 浏览商品      GENERAL_CUSTOM_TASK。wish_machine_tasks 带 assignmentId，
                 再 wish_machine_task，itemId 用好礼频道页面上的商品 sku，actionType=0。

计时浏览做 timeLimitSwitch 为 1 或 2 的会场。不计时浏览和浏览商品也做。
分享、下单只打印后跳过。
任务发的是许愿次数。许愿当场发奖。只累计 rewardName 正好是京豆的数量。
签到失败继续做任务。单个任务失败继续下一个。

签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import apply_device, carried_earnings, pause, require_wg_token, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send, request_json
from task_ap import CHANNEL, ap_form, ensure_ok, finish_task, page_call, start_task
from task_common import BEAN, as_int, bean_total, compact, print_gain, success_rewards, titled

GIFT_PAGE = (
    "https://pro.m.jd.com/mall/active/fvgEmgFdUtWmm1EwDAobGSX5XME/index.html"
    "?mTabId=3ejBfFZtaQMQ4RYpBxHekmm9vyrs&babelChannel=ttt3"
)
WISH_PAGE = "https://pro.m.jd.com/mall/active/2RJ7ot8kUkU5iciABi62Ds7TZ1Ks/index.html?babelChannel=ttt17"
WISH_MARKER = "2RJ7ot8kUkU5iciABi62Ds7TZ1Ks"
API = "https://api.m.jd.com/"
LINK_ID = "-DpYR0ko4R53PdwLHsS_iQ"
CHANNEL_CODE = "gift"
AREA = "12_978_4459_36521"
TASK_AREA = "12-978-0-0"
APP_WISH = "newtry"
H5_WISH = "35fa0"
APP_SIGN = "Bigsale"
H5_SIGN = "7f3ea"
TYPE_SIGN = 5
SIGN_DONE = 2
BROWSE_TYPES = {"BROWSE_CHANNEL", "BROWSE_RTB"}
BROWSE_WAIT_SECONDS = 5
MAX_TASK_ROUNDS = 60
MAX_WISH = 30
CUSTOM_TASK = "GENERAL_CUSTOM_TASK"
PAGE_SKUS = r'''(() => {
  const html = document.documentElement.innerHTML;
  const seen = Object.create(null);
  const ids = [];
  const re = /product%2F(\d+)|product\/(\d+)|"skuId":"(\d+)"/g;
  let matched;
  while ((matched = re.exec(html))) {
    const id = matched[1] || matched[2] || matched[3];
    if (!id || seen[id]) continue;
    seen[id] = 1;
    ids.push(id);
    if (ids.length >= 20) break;
  }
  return ids.join(",");
})()'''
PAGE_ACTIVITY = r'''(() => {
  const matched = document.documentElement.innerHTML.match(/"activityCode":"(\d+)"/);
  return matched ? matched[1] : "";
})()'''

FORM_APPID = {
    "apTaskList": "activities_platform",
    "apTaskDetail": "activities_platform",
    "apStartTaskTime": "activity_platform_se",
    "apDoLimitTimeTask": "activities_platform",
    "apsDoTask": "activities_platform",
}
H5ST_APPID = {
    "apStartTaskTime": "acb1e",
    "apDoLimitTimeTask": "ebecc",
    "apsDoTask": "54ed7",
}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务").strip()


def task_key(task: Dict[str, Any]) -> str:
    pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
    return str(pipe.get("assignmentId") or task.get("id") or task_name(task))


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("taskLimitTimes"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def timed(task: Dict[str, Any]) -> bool:
    return task.get("timeLimitSwitch") in (1, "1", 2, "2")


def task_mode(task: Dict[str, Any]) -> str:
    kind = str(task.get("taskType") or "")
    if kind == CUSTOM_TASK:
        return "custom"
    if kind not in BROWSE_TYPES:
        return ""
    return "timed" if timed(task) else "plain"


def detail_rewards(assignment: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for row in success_rewards(assignment):
        details = row.get("quantityDetails")
        if isinstance(details, list) and details:
            rows.extend(item for item in details if isinstance(item, dict))
        else:
            rows.append(row)
    return rows


def task_pipe(task: Dict[str, Any]) -> Dict[str, Any]:
    pipe = task.get("pipeExt") if isinstance(task.get("pipeExt"), dict) else {}
    return {
        "taskType": str(pipe.get("taskType") or task.get("taskType") or ""),
        "assignmentId": str(pipe.get("assignmentId") or ""),
    }


def sign_info(task: Dict[str, Any]) -> Dict[str, Any]:
    ext = task.get("ext") if isinstance(task.get("ext"), dict) else {}
    info = ext.get("sign1")
    return info if isinstance(info, dict) else {}


def signed_today(task: Dict[str, Any]) -> bool:
    if task.get("completionFlag"):
        return True
    return as_int(sign_info(task).get("status")) == SIGN_DONE


def result_of(data: Dict[str, Any]) -> Dict[str, Any]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    result = inner.get("result")
    return result if isinstance(result, dict) else {}


def biz_text(data: Dict[str, Any]) -> Tuple[int, str]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    return as_int(inner.get("bizCode"), -1), str(inner.get("bizMsg") or data.get("message") or data.get("msg") or "")


def award_text(data: Dict[str, Any]) -> Tuple[int, str]:
    """完成结果里的京豆，以及许愿次数这类当场发放的名称。"""
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = payload.get("awardInfo") or []
    beans = 0
    text = ""
    if not isinstance(rows, list):
        return 0, ""
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("awardTitle") or row.get("awardId") or "")
        amount = as_int(row.get("factAwardNum"))
        if name == BEAN:
            beans += amount
            continue
        if amount:
            text = f"{name} x{amount}" if name else f"x{amount}"
    return beans, text


def reward_lines(rows: List[Dict[str, Any]]) -> Tuple[int, List[str]]:
    beans = bean_total(rows)
    others = []
    for row in rows:
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if not name or name == BEAN:
            continue
        amount = as_int(row.get("quantity"))
        others.append(f"{name} x{amount}" if amount else name)
    return beans, others


class WishClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.client = "android" if "android" in self.user_agent.lower() else "apple"
        self._used_items = set()
        self._skus: List[str] = []
        self._activity = ""
        self._wish_page = False
        self._bridge = EdgeBridge(self.user_agent, GIFT_PAGE, headless="接口会被判定为 403")

    def close(self) -> None:
        self._bridge.close()

    def open_wish(self) -> None:
        if self._wish_page:
            return
        self._bridge.goto(WISH_PAGE, WISH_MARKER)
        self._wish_page = True

    def page_skus(self) -> List[str]:
        """好礼频道当前页上的商品。浏览商品任务用这些 sku。"""
        raw = ""
        for _ in range(2):
            raw = str(self._bridge.eval_js(PAGE_SKUS) or "")
            if raw.strip():
                break
            pause(1)
        ids: List[str] = []
        for part in raw.split(","):
            part = part.strip()
            if part and part not in ids:
                ids.append(part)
        return ids

    def activity_code(self) -> str:
        if self._activity:
            return self._activity
        self.open_wish()
        code = ""
        for _ in range(3):
            code = str(self._bridge.eval_js(PAGE_ACTIVITY) or "").strip()
            if code:
                break
            pause(1)
        if not code:
            raise ApiError("页面上没有活动场次")
        self._activity = code
        return code

    def interact(
        self,
        function_id: str,
        scene: str,
        body: Dict[str, Any],
        appid: str,
        h5_app: str,
    ) -> Dict[str, Any]:
        body_text = compact(body)

        def send(_attempt: int):
            stamp = str(int(time.time() * 1000))
            version = self.profile.client_version
            query = {
                "area": AREA,
                "clientVersion": version,
                "client": self.client,
                "loginType": "2",
                "t": stamp,
                "appid": appid,
                "xAPIClientLanguage": "zh_CN",
                "functionId": function_id,
                "channelCode": CHANNEL_CODE,
                "sceneCode": scene,
            }
            form = {
                "body": body_text,
                "h5st": self._bridge.sign(
                    function_id, body_text, h5_app, appid, self.client, version, stamp
                ),
                "x-api-eid-token": self.eid_token,
            }
            return page_send(self._bridge, API + "?" + urlencode(query), form, self.cookie)

        return request_json(function_id, send, self.retries)

    def _ap_form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        stamp = str(int(time.time() * 1000))
        appid = FORM_APPID[function_id]
        if function_id in H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                stamp,
            )
        else:
            h5st = "null"
        form = ap_form(self, function_id, body, stamp, appid, h5st, WISH_PAGE)
        if function_id != "apTaskList":
            return form
        ordered = dict(form)
        tail = ordered.pop("cthr", None)
        ordered["imei"] = ""
        ordered["aid"] = ""
        ordered["openudid"] = self.openudid or self.uuid
        ordered["adid"] = ""
        if tail is not None:
            ordered["cthr"] = tail
        return ordered

    def ap(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"https://api.m.jd.com/api?functionId={function_id}",
            lambda: self._ap_form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
        )

    def sign_tasks(self) -> Optional[List[Dict[str, Any]]]:
        data = self.interact("interact_pre_executor", "sign_floor", {}, APP_SIGN, H5_SIGN)
        code, message = biz_text(data)
        if str(data.get("code")) != "0" or code != 0:
            print(f"签到查询：{message or data.get('code') or '失败'}")
            return None
        rows = (result_of(data).get("taskInfo") or {}).get("taskList") or []
        if not isinstance(rows, list):
            print("签到查询：没有任务")
            return None
        return [row for row in rows if isinstance(row, dict)]

    def sign_task(self, rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for row in rows:
            if sign_info(row):
                return row
        for row in rows:
            if as_int(row.get("assignmentType")) == TYPE_SIGN:
                return row
        return None

    def do_sign(self) -> None:
        try:
            rows = self.sign_tasks()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"签到查询：{exc}")
            return
        if rows is None:
            return
        task = self.sign_task(rows)
        if task is None:
            print("签到：没有签到任务")
            return
        name = str(task.get("assignmentName") or "连签")
        if signed_today(task):
            print("签到：今天已签到")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if not assignment_id:
            print(f"签到 {name}：缺少任务参数")
            return
        item_id = str(sign_info(task).get("itemId") or "1")
        try:
            data = self.interact(
                "interact_executor",
                "sign",
                {"assignmentId": assignment_id, "itemId": item_id, "actionType": 0},
                APP_SIGN,
                H5_SIGN,
            )
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"签到：{exc}")
            return
        code, message = biz_text(data)
        if str(data.get("code")) != "0" or code != 0:
            print(f"签到：{message or data.get('code') or '失败'}")
            return
        assignment = result_of(data).get("assignmentResult")
        if not isinstance(assignment, dict):
            print("签到：已完成")
            return
        beans, others = reward_lines(success_rewards(assignment))
        self.beans += beans
        if beans:
            print_gain("签到", beans)
        for text in others:
            print(f"签到：{text}")
        if not beans and not others:
            print("签到：已完成")

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.ap(
            "apTaskList",
            {"linkId": LINK_ID, "queryType": 0, "channel": CHANNEL, "area": TASK_AREA},
        )
        ensure_ok(data, "获取任务列表")
        rows = data.get("data") or []
        if not isinstance(rows, list):
            raise ApiError(f"任务列表格式异常: {rows!r}")
        return [row for row in rows if isinstance(row, dict)]

    def task_item(self, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self.ap(
            "apTaskDetail",
            {
                "taskType": task.get("taskType"),
                "taskId": task.get("id"),
                "channel": CHANNEL,
                "checkVersion": True,
                "linkId": LINK_ID,
                "pipeExt": task_pipe(task),
            },
        )
        ensure_ok(data, "获取会场")
        items = (data.get("data") or {}).get("taskItemList") or []
        if not isinstance(items, list):
            return None
        fallback = None
        for item in items:
            if not isinstance(item, dict) or item.get("itemFinished"):
                continue
            item_id = str(item.get("itemId") or "").strip()
            if not item_id:
                continue
            if fallback is None:
                fallback = item
            if item_id not in self._used_items:
                self._used_items.add(item_id)
                return item
        return fallback

    def start_body(self, task: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
        pipe = task_pipe(task)
        item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
        if item_pipe.get("itemId"):
            pipe["itemId"] = str(item_pipe["itemId"])
        body: Dict[str, Any] = {
            "linkId": LINK_ID,
            "taskId": task.get("id"),
            "itemId": str(item.get("itemId") or ""),
            "pipeExt": pipe,
            "channel": CHANNEL,
        }
        if str(task.get("taskType") or "") == "BROWSE_RTB":
            body["itemType"] = str(item.get("itemType") or "1")
        else:
            body["taskInsert"] = bool(item.get("taskInsert"))
        return body

    def do_one(self, task: Dict[str, Any]) -> str:
        item = self.task_item(task)
        if item is None:
            print(f"跳过 {task_name(task)}")
            return "skip"
        before = as_int(task.get("taskDoTimes"))
        if timed(task):
            start_task(self.ap, self.start_body(task, item))
            wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS)
            data = finish_task(self.ap, LINK_ID, wait, BROWSE_WAIT_SECONDS)
        else:
            body = self.start_body(task, item)
            body["taskType"] = str(task.get("taskType") or "")
            body["checkVersion"] = True
            data = self.ap("apsDoTask", body)
            ensure_ok(data, "完成浏览")
        done = as_int((data.get("data") or {}).get("userFinishedTimes"), before + 1)
        if done <= before:
            print(f"跳过 {task_name(task)}")
            return "skip"
        beans, text = award_text(data)
        self.beans += beans
        title = titled("浏览", task_name(task))
        if task_limit(task) > 1:
            title = f"{title}({done}/{task_limit(task)})"
        if beans:
            print_gain(title, beans)
        else:
            print(f"{title}：{text or '已完成'}")
        return "done"

    def do_custom(self, task: Dict[str, Any]) -> str:
        name = task_name(task)
        assignment_id = task_pipe(task)["assignmentId"]
        if not assignment_id or not self._skus:
            print(f"跳过 {name}")
            return "skip"
        code = self.activity_code()
        self.interact(
            "interact_executor",
            "wish_machine_tasks",
            {"activityCode": code, "assignmentId": assignment_id},
            APP_WISH,
            H5_WISH,
        )
        limit = task_limit(task)
        done = as_int(task.get("taskDoTimes"))
        progressed = False
        for sku in self._skus:
            if done >= limit:
                break
            if sku in self._used_items:
                continue
            self._used_items.add(sku)
            data = self.interact(
                "interact_executor",
                "wish_machine_task",
                {
                    "activityCode": code,
                    "assignmentId": assignment_id,
                    "itemId": sku,
                    "actionType": "0",
                },
                APP_WISH,
                H5_WISH,
            )
            biz, message = biz_text(data)
            if str(data.get("code")) != "0" or biz != 0:
                print(f"浏览 {name}：{message or data.get('code') or '失败'}")
                break
            result = result_of(data)
            assignment = result.get("assignmentResult") if isinstance(result.get("assignmentResult"), dict) else {}
            sub = str(assignment.get("subCode") or "")
            if sub and sub != "0":
                print(f"浏览 {name}：{assignment.get('msg') or sub}")
                break
            info = assignment.get("assignmentInfo") if isinstance(assignment.get("assignmentInfo"), dict) else {}
            now = as_int(info.get("completionCnt"), done)
            if now <= done:
                print(f"跳过 {name}")
                break
            done = now
            progressed = True
            beans, others = reward_lines(detail_rewards(assignment))
            self.beans += beans
            title = f"{titled('浏览', name)}({done}/{limit})"
            if beans:
                print_gain(title, beans)
            elif others:
                print(f"{title}：{'，'.join(others)}")
            else:
                print(f"{title}：已完成")
            pause(1)
        return "done" if progressed else "skip"

    def do_tasks(self) -> None:
        require_wg_token(self.profile)
        self._skus = self.page_skus()
        self.open_wish()
        noted = set()
        stalled = set()
        for _ in range(MAX_TASK_ROUNDS):
            chosen = None
            for task in self.task_list():
                key = task_key(task)
                name = task_name(task)
                mode = task_mode(task)
                if not mode:
                    if key not in noted and not task_done(task):
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
                title = titled("浏览", name)
                if task_done(task):
                    if key not in noted:
                        print(f"{title}：已完成")
                        noted.add(key)
                    continue
                if key in stalled:
                    continue
                chosen = task
                break
            if chosen is None:
                return
            key = task_key(chosen)
            try:
                outcome = self.do_custom(chosen) if task_mode(chosen) == "custom" else self.do_one(chosen)
                if outcome == "skip":
                    stalled.add(key)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，继续下一个: {task_name(chosen)} -> {exc}")
                stalled.add(key)

    def home(self) -> Dict[str, Any]:
        data = self.interact(
            "interact_executor",
            "wish_machine_home",
            {"activityCode": self.activity_code(), "linkageId": ""},
            APP_WISH,
            H5_WISH,
        )
        code, message = biz_text(data)
        if str(data.get("code")) != "0" or code != 0:
            raise ApiError(f"查询许愿失败: {message or data.get('code')}", data.get("code"), data)
        return result_of(data)

    def wish_target(self, home: Dict[str, Any]) -> Tuple[str, str]:
        best_id = ""
        best_name = ""
        best_times = -1
        for row in home.get("targetList") or []:
            if not isinstance(row, dict):
                continue
            wished = as_int((row.get("extension") or {}).get("userWishNum"))
            if str(row.get("targetType")) == "2":
                info = row.get("advertInfo") if isinstance(row.get("advertInfo"), dict) else {}
                target_id = str(info.get("advertId") or "")
                name = str(info.get("name") or "广告")
            else:
                product = row.get("productInfo") if isinstance(row.get("productInfo"), dict) else {}
                base = product.get("productBaseInfo") if isinstance(product.get("productBaseInfo"), dict) else {}
                target_id = str(base.get("skuId") or "")
                name = str(base.get("name") or "商品")
            if target_id and wished > best_times:
                best_id = target_id
                best_name = name
                best_times = wished
        return best_id, best_name

    def wish_once(self, target_id: str) -> Dict[str, Any]:
        return self.interact(
            "interact_executor",
            "wish_machine_make",
            {
                "activityCode": self.activity_code(),
                "targetId": target_id,
                "fissionGroupId": "",
                "fissionActivityId": "",
            },
            APP_WISH,
            H5_WISH,
        )

    def do_wish(self) -> None:
        self.open_wish()
        try:
            home = self.home()
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"许愿：{exc}")
            return
        left = as_int(home.get("leftWishNum"))
        print(f"许愿次数：{left}")
        if left <= 0:
            return
        target_id, target_name = self.wish_target(home)
        if not target_id:
            print("许愿：没有可许愿的商品")
            return
        for _ in range(MAX_WISH):
            if left <= 0:
                return
            try:
                data = self.wish_once(target_id)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"许愿：{exc}")
                return
            code, message = biz_text(data)
            result = result_of(data)
            if str(data.get("code")) != "0" or code != 0:
                print(f"许愿：{message or data.get('code') or '失败'}")
                return
            if result.get("riskStatus"):
                print(f"许愿 {target_name}：风控")
                return
            assignment = result.get("assignmentResult") if isinstance(result.get("assignmentResult"), dict) else {}
            sub = str(assignment.get("subCode") or "")
            if sub and sub != "0":
                print(f"许愿：{assignment.get('msg') or sub}")
                return
            beans, others = reward_lines(success_rewards(assignment))
            self.beans += beans
            if beans:
                print_gain("许愿", beans)
            for text in others:
                print(f"许愿：{text}")
            if not beans and not others:
                print("许愿：已完成")
            info = assignment.get("assignmentInfo") if isinstance(assignment.get("assignmentInfo"), dict) else {}
            now = as_int(info.get("restScore"), left - 1)
            if now >= left:
                print("许愿：次数没有减少")
                return
            left = now
            pause(1)

    def run(self) -> None:
        try:
            try:
                self.do_sign()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"签到：{exc}")
            try:
                self.do_tasks()
            except ValueError as exc:
                print(exc)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，跳过该账号: {exc}")
            try:
                self.do_wish()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"许愿：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: WishClient(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
