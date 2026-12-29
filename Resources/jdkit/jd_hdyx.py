# -*- coding: utf-8 -*-
'''
new Env('互动游戏');
28 2 * * * jd_hdyx.py
版本：20261115
'''
"""
互动游戏：签到，做任务攒经验，经验够了就领档位京豆。

数据来自 Fiddler 抓包 互动游戏.har、互动游戏领豆.har（2026-11-15）。业务请求都在 api.m.jd.com。

1. 首页进入   apReportTaskPreInfo          appid=activities_platform  h5st 固定为 null
2. 签到       weGameHome / weGameLottery   appid=wegame-hub           见 utils/task_wegame.py
   currentStatus=1 才签。签到请求带首页返回的 markStr。这次是 2 个京豆。
3. 经验       interact_act_invoke          actFlowCode=actLoad        h5st appId=a2b4f
   cycleScore 是当天经验，actTotalScore 是当天上限。这次上限是 700。
4. 任务       apTaskList、apTaskDetail、apStartTaskTime、apDoLimitTimeTask
   见 utils/task_ap.py。列表要带 platform=lingxiao 和 actFlowCode。
   这几个接口的表单带 xAPIScval2=lx。
   会场地址在 apTaskDetail 里。先领再等 timeLimitPeriod 秒，完成请求带 actFlowCode。
5. 领档位     interact_act_invoke          actFlowCode=recevieAward   接口拼写就是这样
   progressList.status：0 经验不够，1 可领，2 已领。stage 用列表里的原值。
   这次是 100、300、500、700 四档，领到的京豆在 amount，prizeType=3。

会场浏览、外部浏览和精选活动推荐都做。精选活动的商品 id 不是网址，按 itemType 领取。
跳外部 App、外部游戏只打印后跳过。
经验到达上限后，奖励只有经验的任务不再做，京豆和红包继续做。
奖励当场发在完成结果的 awardInfo 里。只累计京豆。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple

from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_common import as_int, compact, titled
from task_plus import message_of
from task_wegame import SIGN_PENDING, wegame_call
import task_ap

PAGE = "https://pro.m.jd.com/mall/active/3fcyrvLZALNPWCEDRvaZJVrzek8v/index.html"
PAGE_URL = PAGE + "?babelChannel=ttt106"
CHANNEL = "ttt106"
# 签到和攒经验不是同一个 linkId。
SIGN_LINK = "MWC_-5cWq-JH1wrPPteH4w"
TASK_LINK = "6ylwhxlv346dqlaytc911"
# 经验读不到上限时用这次抓包的档位。
SCORE_CAP = 700
BROWSE_WAIT_SECONDS = 6
MAX_TASK_ROUNDS = 40
TASK_BROWSE = "BROWSE_CHANNEL"
TASK_EXTERNAL = "EXTERNAL_BROWSE"
TASK_RTB = "BROWSE_RTB"
AUTO_TYPES = {TASK_BROWSE, TASK_EXTERNAL, TASK_RTB}
AWARD_BEAN = "BEAN"
AWARD_EXP = "INTEGRAL"
# 档位奖励。抓包里的 actFlowCode 就是 recevieAward。
FLOW_CLAIM = "recevieAward"
STAGE_READY = 1
STAGE_DONE = 2
PRIZE_BEAN = 3

# 攒经验这几个接口的表单在 h5st 前面带 xAPIScval2。不带时任务列表回 code=12，data does not exist。
LINGXIAO_SCVAL = "lx"
LINGXIAO_FUNCTIONS = {
    "apTaskList",
    "apTaskDetail",
    "apStartTaskTime",
    "apDoLimitTimeTask",
    "interact_act_invoke",
}

FORM_APPID = {
    "apReportTaskPreInfo": "activities_platform",
    "interact_act_invoke": "activities_platform",
    **task_ap.FORM_APPID,
}
H5ST_APPID = {
    "interact_act_invoke": "a2b4f",
    **task_ap.H5ST_APPID,
}


def task_name(task: Dict[str, Any]) -> str:
    return str(task.get("taskShowTitle") or task.get("taskTitle") or task.get("taskType") or "任务")


def task_key(task: Dict[str, Any]) -> str:
    pipe = task.get("pipeExt") or {}
    return str(pipe.get("assignmentId") or task.get("id") or task_name(task))


def task_limit(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("taskLimitTimes"), 1), 1)


def task_done(task: Dict[str, Any]) -> bool:
    if task.get("taskFinished"):
        return True
    return as_int(task.get("taskDoTimes")) >= task_limit(task)


def timed(task: Dict[str, Any]) -> bool:
    return task.get("timeLimitSwitch") in (1, "1", 2, "2")


def outer_task(task: Dict[str, Any]) -> bool:
    jump = str(task.get("appJumpType") or "")
    if jump in ("toOuterApp", "toOuterGame"):
        return True
    return str(task.get("taskType") or "") == "JOIN_OTHER_ACT"


def exp_only(task: Dict[str, Any]) -> bool:
    """奖励每一项都是经验才算。没有奖励配置的不按经验跳过。"""
    rows = task.get("configBaseList") or []
    if not isinstance(rows, list) or not rows:
        return False
    for row in rows:
        if not isinstance(row, dict):
            return False
        code = str(row.get("awardName") or "")
        name = str(row.get("interactiveAwardName") or "")
        if code == AWARD_EXP or name == "经验":
            continue
        return False
    return True


def browse_title(task: Dict[str, Any], times: Optional[int] = None) -> str:
    name = task_name(task)
    limit = task_limit(task)
    current = as_int(task.get("taskDoTimes")) if times is None else times
    if limit > 1:
        return f"浏览 {name}({current}/{limit})"
    return titled("浏览", name)


def http_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for item in task.get("taskItemList") or []:
        if isinstance(item, dict) and str(item.get("itemId") or "").startswith("http"):
            return item
    return None


def sku_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for item in task.get("taskItemList") or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("itemId") or "")
        if item_id and not item_id.startswith("http"):
            return item
    return None


def pipe_ext(task: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
    pipe = task.get("pipeExt") or {}
    item_pipe = item.get("pipeExt") if isinstance(item.get("pipeExt"), dict) else {}
    ext = {
        "taskType": str(task.get("taskType") or ""),
        "assignmentId": str(pipe.get("assignmentId") or ""),
        "itemId": str(item_pipe.get("itemId") or ""),
    }
    project = pipe.get("encryptProjectId")
    if project:
        ext["encryptProjectId"] = str(project)
    return ext


def award_text(data: Dict[str, Any]) -> Tuple[int, int, str]:
    """完成结果里的奖励。返回京豆、经验和打印文字。"""
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = inner.get("awardInfo") or []
    if not isinstance(rows, list):
        return 0, 0, ""
    beans = 0
    exp = 0
    parts: List[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("awardId") or "")
        title = str(row.get("awardTitle") or "")
        amount = str(row.get("factAwardNum") or row.get("configAwardNum") or "").strip()
        if code == AWARD_BEAN or title == "京豆":
            got = as_int(amount)
            beans += got
            parts.append(f"京豆🥔 x{got}" if got else "京豆")
            continue
        if code == AWARD_EXP or title == "经验":
            got = as_int(amount)
            exp += got
            parts.append(f"经验 x{got}" if got else "经验")
            continue
        label = title or code or "奖励"
        parts.append(f"{label} x{amount}" if amount else label)
    return beans, exp, "、".join(parts)


class GameClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans = carried_earnings()[0]
        self.score = 0
        self.cap = SCORE_CAP
        self.score_full = False
        self.score_ready = False
        self.progress: List[Dict[str, Any]] = []
        self._bridge: Optional[EdgeBridge] = EdgeBridge(
            self.user_agent, PAGE_URL, headless="接口会被判定为 403"
        )

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def _form(self, function_id: str, body: Dict[str, Any]) -> Dict[str, str]:
        t = str(int(time.time() * 1000))
        appid = FORM_APPID[function_id]
        if function_id in H5ST_APPID:
            h5st = self._bridge.sign(
                function_id,
                compact(body),
                H5ST_APPID[function_id],
                appid,
                "ios",
                self.profile.client_version,
                t,
            )
        else:
            h5st = "null"
        form = task_ap.ap_form(self, function_id, body, t, appid, h5st, PAGE)
        if function_id not in LINGXIAO_FUNCTIONS:
            return form
        ordered: Dict[str, str] = {}
        for key, value in form.items():
            if key == "h5st":
                ordered["xAPIScval2"] = LINGXIAO_SCVAL
            ordered[key] = value
        if "xAPIScval2" not in ordered:
            ordered["xAPIScval2"] = LINGXIAO_SCVAL
        if function_id in ("apTaskList", "apTaskDetail"):
            # 列表和明细的抓包在 cthr 前面多带这四项。imei、aid、adid 是空的。
            tail = ordered.pop("cthr", None)
            ordered["imei"] = ""
            ordered["aid"] = ""
            ordered["openudid"] = self.openudid or self.uuid
            ordered["adid"] = ""
            if tail is not None:
                ordered["cthr"] = tail
        return ordered

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """活动组件的结果包在 data 里，带自己的 code。拆出来再交给任务库判断。"""
        data = task_ap.page_call(
            self._bridge,
            self.cookie,
            function_id,
            f"https://api.m.jd.com/api?functionId={function_id}",
            lambda: self._form(function_id, body),
            self.retries,
            http_prefix=f"{function_id} ",
        )
        inner = data.get("data")
        if isinstance(inner, dict) and "code" in inner:
            return inner
        return data

    def enter(self) -> None:
        data = self.call(
            "apReportTaskPreInfo",
            {"envType": 1, "linkId": SIGN_LINK, "babelChannel": CHANNEL},
        )
        if data.get("code") not in task_ap.OK_CODES:
            print(f"首页进入：{message_of(data) or data.get('code') or '失败'}")

    def sign(self) -> None:
        self._bridge.goto(PAGE_URL, "3fcyrvLZALNPWCEDRvaZJVrzek8v")
        self.enter()
        body = {"envType": 1, "linkId": SIGN_LINK, "babelChannel": CHANNEL}
        home = wegame_call(self._bridge, self, self.retries, PAGE, "weGameHome", body)
        if home.get("code") not in task_ap.OK_CODES:
            raise ApiError(f"签到失败: {message_of(home) or home.get('code')}", home.get("code"), home)
        sign = (home.get("data") or {}).get("signMainVo") or {}
        if not isinstance(sign, dict) or as_int(sign.get("currentStatus"), -1) != SIGN_PENDING:
            print("签到 互动游戏：已完成")
            return
        data = wegame_call(
            self._bridge,
            self,
            self.retries,
            PAGE,
            "weGameLottery",
            {"envType": 1, "linkId": SIGN_LINK, "status": 1, "markStr": str(sign.get("markStr") or "")},
        )
        if not data.get("success") or data.get("code") not in task_ap.OK_CODES:
            print(f"签到 互动游戏：{message_of(data) or '失败'}")
            return
        award = (data.get("data") or {}).get("awardVo") or {}
        if str(award.get("awardName") or "") != AWARD_BEAN:
            print(f"签到 互动游戏：{award.get('awardTitle') or '已完成'}")
            return
        beans = as_int(award.get("awardGivenNumber"))
        self.beans += beans
        print(f"签到 互动游戏：京豆🥔 x{beans}" if beans else "签到 互动游戏：已完成")

    def load_score(self, show: bool = True) -> None:
        data = self.call(
            "interact_act_invoke",
            {"envType": 1, "linkId": TASK_LINK, "actFlowCode": "actLoad"},
        )
        task_ap.ensure_ok(data, "查询经验")
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        self.score = as_int(info.get("cycleScore"))
        rows = info.get("progressList") or []
        self.progress = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        cap = as_int(info.get("actTotalScore"))
        if cap <= 0 and self.progress:
            cap = as_int(self.progress[-1].get("score"))
        self.cap = cap or SCORE_CAP
        self.score_ready = True
        self.score_full = bool(info.get("finished")) or self.score >= self.cap
        if show:
            print(f"经验：{self.score}/{self.cap}")

    def claim_awards(self) -> None:
        """经验够了的档位逐个领。status=1 才请求，2 是已领。"""
        self.load_score(show=False)
        for row in self.progress:
            score = as_int(row.get("score"))
            title = f"领取 {score}经验"
            status = as_int(row.get("status"), -1)
            if status == STAGE_DONE:
                print(f"{title}：已完成")
                continue
            if status != STAGE_READY or row.get("stage") in (None, ""):
                print(f"{title}：未达到")
                continue
            try:
                data = self.call(
                    "interact_act_invoke",
                    {
                        "envType": 1,
                        "linkId": TASK_LINK,
                        "actFlowCode": FLOW_CLAIM,
                        "stage": row.get("stage"),
                    },
                )
                task_ap.ensure_ok(data, "领取奖励")
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"{title}：{exc}")
                continue
            prize = data.get("data") if isinstance(data.get("data"), dict) else {}
            if prize.get("sendResult") is False:
                print(f"{title}：{prize.get('prizeDesc') or message_of(data) or '失败'}")
                continue
            amount = str(prize.get("amount") or "").strip()
            name = str(prize.get("prizeConfigName") or "")
            if as_int(prize.get("prizeType")) == PRIZE_BEAN or name == "京豆":
                beans = as_int(amount)
                self.beans += beans
                print(f"{title}：京豆🥔 x{beans}" if beans else f"{title}：已完成")
                continue
            label = name or str(prize.get("prizeDesc") or "奖励")
            print(f"{title}：{label} x{amount}" if amount else f"{title}：{label}")

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "apTaskList",
            {
                "linkId": TASK_LINK,
                "queryType": 0,
                "channel": task_ap.CHANNEL,
                "area": task_ap.AREA,
                "platform": "lingxiao",
                "actFlowCode": "apTaskList",
            },
        )
        task_ap.ensure_ok(data, "获取任务列表")
        rows = data.get("data")
        if isinstance(rows, dict):
            rows = rows.get("data")
        if not isinstance(rows, list):
            raise ApiError(f"任务列表格式异常: {rows!r}")
        return [row for row in rows if isinstance(row, dict)]

    def task_detail(self, task: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(task.get("taskType") or "")
        pipe = task.get("pipeExt") or {}
        ext = {"taskType": kind, "assignmentId": str(pipe.get("assignmentId") or "")}
        if pipe.get("encryptProjectId"):
            ext["encryptProjectId"] = str(pipe.get("encryptProjectId"))
        data = self.call(
            "apTaskDetail",
            {
                "taskType": kind,
                "taskId": task.get("id"),
                "channel": task_ap.CHANNEL,
                "checkVersion": True,
                "linkId": TASK_LINK,
                "pipeExt": ext,
                "actFlowCode": "apTaskDetail",
            },
        )
        task_ap.ensure_ok(data, "任务明细")
        inner = data.get("data")
        return inner if isinstance(inner, dict) else {}

    def start_body(self, task: Dict[str, Any], item: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(task.get("taskType") or "")
        body: Dict[str, Any] = {
            "linkId": TASK_LINK,
            "taskId": task.get("id"),
            "itemId": str(item.get("itemId") or ""),
            "pipeExt": pipe_ext(task, item),
            "channel": task_ap.CHANNEL,
            "actFlowCode": "apStartTaskTime",
        }
        if kind == TASK_RTB:
            body["itemType"] = str(item.get("itemType") or "1")
        return body

    def do_one(self, task: Dict[str, Any]) -> str:
        """做一条。返回 skip 表示这条做不了，done 表示已经交过。"""
        kind = str(task.get("taskType") or "")
        source = task
        if kind == TASK_RTB:
            item = sku_item(task)
        elif kind == TASK_EXTERNAL:
            url = str(task.get("taskSourceUrl") or "")
            item = {"itemId": url, "pipeExt": {}} if url.startswith("http") else None
        else:
            item = http_item(task)
        if item is None and kind != TASK_EXTERNAL:
            source = self.task_detail(task)
            item = sku_item(source) if kind == TASK_RTB else http_item(source)
        if item is None:
            print(f"跳过 {task_name(task)}")
            return "skip"
        task_ap.start_task(self.call, self.start_body(task, item))
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS) + 1
        data = task_ap.finish_task(
            self.call,
            TASK_LINK,
            wait,
            BROWSE_WAIT_SECONDS,
            flow_code=True,
            no_timing=True,
        )
        beans, exp, text = award_text(data)
        self.beans += beans
        self.score += exp
        if self.score >= self.cap:
            self.score_full = True
        title = browse_title(task, as_int(task.get("taskDoTimes")) + 1)
        print(f"{title}：{text or '已完成'}")
        return "done"

    def do_tasks(self) -> None:
        self.load_score()
        tried: Dict[str, int] = {}
        noted = set()
        for _ in range(MAX_TASK_ROUNDS):
            chosen: Optional[Dict[str, Any]] = None
            for task in self.task_list():
                key = task_key(task)
                if key in noted:
                    continue
                name = task_name(task)
                if task_done(task):
                    if str(task.get("taskType") or "") in AUTO_TYPES:
                        print(f"{browse_title(task)}：已完成")
                    else:
                        print(f"{name}：已完成")
                    noted.add(key)
                    continue
                if exp_only(task) and self.score_full:
                    if key not in noted:
                        print(f"跳过 {name}：经验已到{self.cap}")
                        noted.add(key)
                    continue
                if outer_task(task) or str(task.get("taskType") or "") not in AUTO_TYPES or not timed(task):
                    if key not in noted:
                        print(f"跳过 {name}")
                        noted.add(key)
                    continue
                if tried.get(key, 0) >= task_limit(task):
                    print(f"跳过 {name}")
                    noted.add(key)
                    continue
                chosen = task
                break
            if chosen is None:
                return
            key = task_key(chosen)
            tried[key] = tried.get(key, 0) + 1
            if self.do_one(chosen) == "skip":
                noted.add(key)

    def run(self) -> None:
        try:
            try:
                self.sign()
                self.do_tasks()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"任务失败，跳过该账号: {exc}")
            try:
                self.claim_awards()
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"领取失败: {exc}")
        finally:
            if self.score_ready:
                print(f"经验：{self.score}/{self.cap}")
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: GameClient(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
