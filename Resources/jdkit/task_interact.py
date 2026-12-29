# -*- coding: utf-8 -*-
"""babel 频道互动任务：interact_pre_executor 查任务，interact_executor / common_do_task 做任务。导入名是 task_interact。

任务卡片的字段是一套：encryptAssignmentId、assignmentType、assignmentTimesLimit、completionCnt、
completionFlag、ext.shoppingActivity（要浏览的会场，status=1 还没浏览）、ext.waitDuration、ext.outerTaskType。
做任务返回 assignmentResult：subCode 0 完成、1/2 已领取、103 已完成，奖励在 rewardsInfo.successRewards。

- 多会场浏览（ShoppingBrowse）：waitDuration 大于 0 或 outerTaskType 是 7、8、9 时先 actionType=1 领取，
  等够秒数再 actionType=0 完成，其余直接完成。交早了是 110「浏览时间不足」，重新领取再等一轮。
  做完一轮重新拉列表换下一批会场。领券中心 jd_lqzx.py、9.9包邮砸金蛋 jd_zjd.py、外卖抢金券 jd_wmjq.py 在用。
- 单会场浏览：取一条会场（venue_item），领取后等 venue_wait 秒再完成、领奖。京豆拍卖 jd_jdpm.py、京东特价 jd_jdtj.py 在用。

入口访问（10234）、桌面组件（10338）这类提交一次的任务各频道请求不同，留在各自脚本里。
签名和请求都从活动页面里的浏览器发出，浏览器第一次请求时才打开。
"""

from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from account_common import apply_device, carried_earnings, pause
from edge_bridge import EdgeBridge
from task_common import as_int, assignment_of, biz_of, money_text, shopping_items, task_done, titled

ACTION_DO = 0
ACTION_RECEIVE = 1

# assignmentResult.subCode：完成 0，领取成功 1，已领取 2，已完成 103。
SUB_DONE = "0"
SUB_RECEIVED = ("1", "2")
SUB_COMPLETED = "103"
BIZ_SHORT = 110
# 这几种 outerTaskType 即使没给 waitDuration 也要先领取再完成。
COUNTDOWN_OUTER = (7, 8, 9)
# 点商品、浏览广告页面，每次列表只给一个商品。
SUB_PRODUCT = 112
# 抓包里 10 秒的任务等 9.7 秒交被打回，等 10.5 秒才过。
BROWSE_EXTRA_SECONDS = 2

View = Tuple[int, str, Dict[str, Any]]


def busy_check(
    codes: Iterable[int],
    retries: int,
    read: Callable[[Dict[str, Any]], Tuple[int, str]] = biz_of,
) -> Callable[[Dict[str, Any], int], Optional[str]]:
    """给 request_json 的 check：bizCode 在 codes 里就重试，最后一次照常返回。"""
    busy = tuple(codes)

    def check(data: Dict[str, Any], attempt: int) -> Optional[str]:
        code, message = read(data)
        if code in busy and attempt < retries:
            return str(message or code)
        return None

    return check


def report_gain(title: str, beans: int, cash: float = 0.0) -> None:
    """京豆和红包各打一行，都没有打印已完成。"""
    if beans:
        print(f"{title}：京豆🥔 x{beans}")
    if cash:
        print(f"{title}：红包🧧 x{money_text(cash)}")
    if not beans and not cash:
        print(f"{title}：已完成")


def executor_view(data: Dict[str, Any]) -> View:
    """interact_executor 的整包返回：bizCode、出错时打印的文字、assignmentResult。"""
    code, message = biz_of(data)
    return code, message or str(code), assignment_of(data)


def flat_view(result: Dict[str, Any]) -> View:
    """返回本身就是 assignmentResult 的接口，没有 bizCode。"""
    return 0, str(result.get("subCode") or ""), result


def done_count(result: Dict[str, Any], fallback: int) -> int:
    info = result.get("assignmentInfo")
    return as_int(info.get("completionCnt"), fallback) if isinstance(info, dict) else fallback


def find_task(tasks: Iterable[Dict[str, Any]], assignment_id: str) -> Optional[Dict[str, Any]]:
    for task in tasks:
        if str(task.get("encryptAssignmentId") or "") == assignment_id:
            return task
    return None


def unvisited(row: Dict[str, Any]) -> bool:
    return as_int(row.get("status"), 1) == 1


def venue_item(
    task: Dict[str, Any],
    pending: Callable[[Dict[str, Any]], bool] = unvisited,
) -> Optional[Dict[str, Any]]:
    """单会场浏览要交的那条会场：先找还没浏览的，没有就用第一条。"""
    rows = (task.get("ext") or {}).get("shoppingActivity") or []
    if not isinstance(rows, list):
        return None
    fallback = None
    for row in rows:
        if not isinstance(row, dict) or not row.get("itemId"):
            continue
        if pending(row):
            return row
        fallback = fallback or row
    return fallback


def venue_wait(task: Dict[str, Any], default: int, extra: int = 0) -> int:
    """waitDuration 没给或不大于 0 时用 default，再加 extra 秒。"""
    seconds = as_int((task.get("ext") or {}).get("waitDuration"), default)
    if seconds <= 0:
        seconds = default
    return seconds + extra


class InteractClient:
    """一个账号一个客户端：校验 Cookie、写入设备信息、累计收益，浏览器第一次请求时才打开。"""

    page = ""
    headless: Optional[str] = "接口会被判定为 405"
    extra_env: Optional[Dict[str, str]] = None

    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.retries = max(1, retries)
        self.client = "android" if "android" in self.user_agent.lower() else "apple"
        self.beans, self.red_packets, _, _ = carried_earnings()
        self._bridge: Optional[EdgeBridge] = None

    def bridge(self) -> EdgeBridge:
        if self._bridge is None:
            self._bridge = EdgeBridge(self.user_agent, self.page, extra_env=self.extra_env, headless=self.headless)
        return self._bridge

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def gain(self, title: str, beans: int, cash: float = 0.0) -> None:
        self.beans += beans
        self.red_packets += cash
        report_gain(title, beans, cash)


class ShoppingBrowse:
    """多会场浏览。和 InteractClient 一起继承。

    子类提供 browse_do（交一次领取或完成）、report（打印并累计奖励）、refetch（重新拉列表找这个任务）。
    各频道的差异用类属性表达：
    min_wait               领取后至少等几秒（再加 2 秒），外卖抢金券是 1
    refetch_product_only   只做一次的任务只有点商品（subTaskType=112）才重新拉列表
    refetch_flag_only      重新拉到的任务只看 completionFlag 判断做完
    short_needs_countdown  只有先领取过的任务才处理「浏览时间不足」
    """

    min_wait = 0
    refetch_product_only = False
    refetch_flag_only = False
    short_needs_countdown = True

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        raise NotImplementedError

    def report(self, title: str, result: Dict[str, Any]) -> None:
        raise NotImplementedError

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def browse_view(self, data: Dict[str, Any]) -> View:
        return executor_view(data)

    def browse_blocked(self, task: Dict[str, Any]) -> str:
        """返回不能做的原因，能做返回空。"""
        if task.get("canParticipation") is False or as_int(task.get("timeStatus"), 1) != 1:
            return "现在不能做"
        return ""

    def browse_short(self, code: int, result: Dict[str, Any]) -> bool:
        return code == BIZ_SHORT or "浏览时间不足" in str(result.get("msg") or "")

    def finish(self, title: str, data: Dict[str, Any]) -> bool:
        code, text, result = self.browse_view(data)
        sub = str(result.get("subCode") or "")
        if code == 0 and sub == SUB_DONE:
            self.report(title, result)
            return True
        if sub == SUB_COMPLETED:
            print(f"{title}：已完成")
            return True
        print(f"{title}：{result.get('msg') or text}")
        return False

    def browse(self, task: Dict[str, Any]) -> None:
        title = titled("浏览", str(task.get("assignmentName") or ""))
        limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
        done = as_int(task.get("completionCnt"))
        if task_done(task):
            print(f"{title}：已完成")
            return
        reason = self.browse_blocked(task)
        if reason:
            print(f"{title}：{reason}")
            return
        assignment_id = str(task.get("encryptAssignmentId") or "")
        start = done
        current = task
        for _ in range(limit + 3):
            items = shopping_items(current)
            if not items:
                if done == start:
                    print(f"{title}：没有可浏览的会场")
                return
            ext = current.get("ext") or {}
            wait = max(as_int(ext.get("waitDuration")), 0)
            outer = as_int(ext.get("outerTaskType"))
            for item in items:
                label = f"{title}({done + 1}/{limit})" if limit > 1 else title
                ok, count = self.browse_item(label, assignment_id, item, wait, outer, done)
                if not ok:
                    return
                done = max(count, done + 1)
                if done >= limit:
                    return
            if self.refetch_product_only and as_int(ext.get("subTaskType")) != SUB_PRODUCT and limit <= 1:
                return
            refreshed = self.refetch(assignment_id)
            if refreshed is None:
                return
            if refreshed.get("completionFlag") if self.refetch_flag_only else task_done(refreshed):
                return
            current = refreshed
            done = max(done, as_int(current.get("completionCnt")))
            if done >= limit:
                return

    def browse_item(
        self,
        label: str,
        assignment_id: str,
        item: Dict[str, Any],
        wait: int,
        outer: int,
        done: int,
    ) -> Tuple[bool, int]:
        """返回是否完成和完成后的次数。"""
        countdown = wait > 0 or outer in COUNTDOWN_OUTER
        for attempt in range(2):
            if countdown:
                started = self.browse_do(assignment_id, item, ACTION_RECEIVE, outer)
                code, text, result = self.browse_view(started)
                sub = str(result.get("subCode") or "")
                if code == 0 and sub == SUB_DONE:
                    self.report(label, result)
                    return True, done_count(result, done + 1)
                if code != 0 or sub not in SUB_RECEIVED:
                    print(f"{label}：{result.get('msg') or text}")
                    return False, done
                seconds = max(wait, self.min_wait) + BROWSE_EXTRA_SECONDS
                print(f"{label}：等待 {seconds} 秒")
                pause(seconds)
            finished = self.browse_do(assignment_id, item, ACTION_DO, outer)
            code, _text, result = self.browse_view(finished)
            if self.browse_short(code, result) and (countdown or not self.short_needs_countdown) and attempt == 0:
                print(f"{label}：浏览时间不足，重新领取")
                continue
            ok = self.finish(label, finished)
            return ok, done_count(result, done + 1)
        return False, done
