# -*- coding: utf-8 -*-
'''
new Env('京东秒杀');
18 5 * * * jd_jdms.py
版本：20261209
'''
"""
京东秒杀频道：首页进入，签到领京豆，再做秒杀天天刮京豆。

数据来自 京东秒杀.har（2026-11-05）、秒杀刮京豆.har（2026-12-09）。
秒杀页 https://pro.m.jd.com/mall/active/Md9FMi1pJXg2q7qc8CmE9FNYDS4/index.html
babelChannel=ttt1，visitScene=msxunbao。
刮京豆页 https://pro.m.jd.com/mall/active/LXrBwmgGwkJs5GpTLn9qh2vhpeC/index.html
babelChannel=ttt1。

1. 首页进入  resources_delivery                 appid=ug_h5_resource   h5st appId=61438
2. 查签到    findBeanSceneNew                   appid=signed_wh5_ihub  h5st appId=ed9a2
3. 签到      bff_rightsCenter_interaction       appid=signed_wh5       h5st appId=90b26
4. 任务列表  bff_rightsCenter_jdInteractTask    appid=plus_business    h5st appId=b63ff
5. 做任务    bff_rightsCenter_interaction       appid=plus_business    h5st appId=b63ff

首页进入带 activeVisit=1。这次日志里访问奖励展示 10 京豆，状态从 3 变成 2，
随后查到的余额没有加上这 10 个。真正到账的是签到和刮豆返回的京豆。
首页进入成功只记已完成。京豆只累计 rewardName 正好是京豆的数量。
秒杀天天刮京豆奖励、京豆频道任务奖励是刮卡次数，不计入。
签到接口见 utils/task_sign.py。刮京豆任务列表和做任务都带 commonScene=secKillChannel。

等待 0 秒的浏览用 actionType=1 就完成，不带 jumpUrl。
要等的浏览先带 jumpUrl 领取，等够秒数再 actionType=0，然后用同一个入口 actionType=100 刮豆。
打开桌面小组件只交 actionType=0，itemId 用任务 ext.itemInfoList。
签到任务在刮京豆列表里也有，签到仍走上面的签到接口。
小程序任务这次抓包没有完成请求，跳过。
完成任务后只刮一次。再刮下一张会固定返回 1712001「稍后再试试哦」，隔一会儿再刮也一样，不再刮。单独这一下太密时仍再刮一次，还是稍后再试就停下，不跳过账号。

签名和请求都从当前页面里的浏览器发出。表单里的设备字段用账号自己的抓包。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

from typing import Any, Dict, List, Optional, Tuple

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError
from task_babel import (
    RightsCenter,
    bean_count,
    browse_title,
    countdown_finish,
    raise_if_failed,
    reward_rows,
    wait_duration,
)
from task_common import TYPE_BROWSE, TYPE_SIGN, TYPE_WIDGET, as_int, compact, print_gain
from task_sign import BeanSceneSign

PAGE_ID = "Md9FMi1pJXg2q7qc8CmE9FNYDS4"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=ttt1&actSecTraffic=1&visitScene=msxunbao"
)
SCRATCH_ACT = "LXrBwmgGwkJs5GpTLn9qh2vhpeC"
SCRATCH_PAGE = (
    "https://pro.m.jd.com/mall/active/" + SCRATCH_ACT + "/index.html?babelChannel=ttt1"
)

H5ST_VISIT = "61438"
APP_VISIT = "ug_h5_resource"
H5ST_SCRATCH = "b63ff"

# 查签到接口没带回任务时，用这次抓包里的签到任务。
SIGN_ASSIGNMENT = "VdbAAQEQ4t6u7ZommctabgaobfW"
AREA = "12_978_4459_36521"
SCENE_BODY = {
    "requestSource": "normal",
    "babelChannel": "ttt1",
    "actSecTraffic": "1",
}
COMMON_SCENE = "secKillChannel"
ACTIVITY_CODE = "newBeanTask"
TASK_TYPE = "beanDailySign_newBeanTask"
# 领取成功码是 1，完成和刮豆是 0，任务列表是 1711000。
OK_CODES = {"0", "1", "1711000", 0, 1, 1711000}
WAIT_FALLBACK = 6
WECHAT_TASK = 100


class SeckillClient(RightsCenter, BeanSceneSign):
    def __init__(self, cookie: str, user_agent: str = "", timeout: float = 15, retries: int = 3):
        super().__init__(
            cookie,
            PAGE,
            SCENE_BODY,
            COMMON_SCENE,
            SIGN_ASSIGNMENT,
            AREA,
            user_agent=user_agent,
            timeout=timeout,
            retries=retries,
        )

    def enter(self) -> None:
        """首页进入。成功只表示访问已上报，这次日志里没有因此到账的京豆。"""
        body = {
            "position": "miaosha_babel",
            "pdyId": "miaosha",
            "style": ["dialog"],
            "activeVisit": "1",
            "ext": {"fullUrl": PAGE},
            "clientType": "app",
            "locationId": AREA,
        }
        form = {
            "appid": APP_VISIT,
            "functionId": "resources_delivery",
            "loginType": "2",
            "loginWQBiz": "tttwxapp",
            "body": "",
            "x-api-eid-token": self.eid_token,
        }
        data = self.call("resources_delivery", body, form, H5ST_VISIT, APP_VISIT)
        code = data.get("resultCode", data.get("code"))
        if str(code) not in {"0", "0.0"}:
            msg = data.get("resultMsg") or data.get("message") or data.get("msg") or code
            raise ApiError(f"首页进入失败: {msg}", code, data)
        print("首页进入领豆：已完成")

    def rights(self, function_id: str, body: Dict[str, Any], scene: str) -> Dict[str, Any]:
        """刮京豆页的权益中心请求。表单顺序跟秒杀刮京豆.har 一致。"""
        self._bridge_or_open()
        tail = {
            "scval": "test01",
            "xAPIClientLanguage": "zh_CN",
            "d_brand": self.profile.d_brand or "iPhone",
        }
        return self.rights_call(function_id, body, scene, H5ST_SCRATCH, tail)

    def open_scratch(self) -> None:
        self._bridge_or_open().goto(SCRATCH_PAGE, SCRATCH_ACT)

    def task_list(self) -> List[Dict[str, Any]]:
        body = {
            "taskType": TASK_TYPE,
            "popFlag": "0",
            "scene": "jdInteractTask",
            "commonScene": COMMON_SCENE,
            "needBeanSignStatus": "1",
            "otherApis": [
                {
                    "api": "bff_exec_func",
                    "businessParam": {
                        "firstDomain": "rightsCenter",
                        "secondDomain": "userInfo",
                        "contentType": "27",
                        "scene": "userInfo",
                    },
                }
            ],
        }
        data = self.rights("bff_rightsCenter_jdInteractTask", body, "jdInteractTask")
        raise_if_failed(data, "获取任务列表", OK_CODES, text_ok=True)
        tasks = ((data.get("rs") or {}).get("beanTask") or {}).get("taskList") or []
        if not isinstance(tasks, list):
            return []
        return [task for task in tasks if isinstance(task, dict)]

    def assign(
        self,
        assignment_id: str,
        item_id: str,
        action: str,
        jump_url: str = "",
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "scene": "commonDoInteractiveAssignment",
            "commonScene": COMMON_SCENE,
            "activityCode": ACTIVITY_CODE,
            "businessScenario": "jingDouCenter",
            "assignmentId": assignment_id,
            "actionType": str(action),
            "itemId": str(item_id),
        }
        if jump_url and str(action) in {"1", "100"}:
            body["ext"] = compact({"jumpUrl": jump_url})
        return self.rights("bff_rightsCenter_interaction", body, "commonDoInteractiveAssignment")

    def report(self, label: str, name: str, data: Dict[str, Any]) -> None:
        beans = bean_count(data)
        self.beans += beans
        print_gain(f"{label} {name}", beans)

    def fail_task(self, name: str, exc: BaseException) -> bool:
        """单个任务失败。403 或火爆才停掉整个账号，并返回 False。"""
        if stops_account(exc):
            print(f"任务失败，跳过该账号: {name} -> {exc}")
            print(f"账号收益：京豆🥔 x{self.beans}")
            return False
        print(f"任务失败，跳过该任务: {name} -> {exc}")
        return True

    def take_tasks(self) -> Optional[List[Dict[str, Any]]]:
        try:
            return self.task_list()
        except (ApiError, H5stError) as exc:
            if not self.fail_task("任务列表", exc):
                return None
            return []

    def lookup(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.task_list():
            if str(task.get("encryptAssignmentId") or "") == assignment_id:
                return task
        return None

    def scratch(self, task: Dict[str, Any], item_id: str, jump_url: str) -> Dict[str, Any]:
        item_id, jump_url = scratch_target(task, item_id, jump_url)
        assignment_id = str(task.get("encryptAssignmentId") or "")
        name = str(task.get("assignmentName") or "刮豆")
        if not assignment_id or not item_id:
            raise ApiError(f"刮豆缺少入口: {name}")
        last: Optional[BaseException] = None
        for attempt in (1, 2):
            try:
                data = self.assign(assignment_id, item_id, "100", jump_url)
                raise_if_failed(data, "刮豆", OK_CODES, text_ok=True)
            except (ApiError, H5stError) as exc:
                last = exc
                if attempt == 1 and busy_later(exc):
                    print(f"刮豆 {name}：稍后再试，再刮一次")
                    pause(8)
                    continue
                raise
            self.report("刮豆", name, data)
            return data
        if last is not None:
            raise last
        raise ApiError(f"刮豆失败: {name}")

    def spend(self, task: Dict[str, Any], item_id: str, jump_url: str, data: Dict[str, Any]) -> bool:
        """这次任务送了刮卡就刮一张。连着刮第二张会固定返回稍后再试。"""
        if card_count(data) <= 0:
            return True
        item_id, jump_url = scratch_target(task, item_id, jump_url)
        name = str(task.get("assignmentName") or "刮豆")
        try:
            self.scratch(task, item_id, jump_url)
        except (ApiError, H5stError) as exc:
            if busy_later(exc):
                print(f"刮豆 {name}：稍后再试，这一轮先停")
                return True
            return self.fail_task(name, exc)
        return True

    def finish_browse(self, task: Dict[str, Any], item_id: str) -> Dict[str, Any]:
        assignment_id = str(task.get("encryptAssignmentId") or "")
        name = str(task.get("assignmentName") or "浏览")
        wait = wait_duration(task, WAIT_FALLBACK)
        if wait > 0:
            data = countdown_finish(
                wait,
                lambda _again: self.assign(assignment_id, item_id, "0"),
                title=browse_title(name, task, step=1),
            )
        else:
            data = self.assign(assignment_id, item_id, "0")
        raise_if_failed(data, "完成任务", OK_CODES, text_ok=True)
        self.report("浏览", browse_title(name, task, data, step=1), data)
        return data

    def do_browse_all(self, assignment_id: str) -> bool:
        """次数没满就继续做。同一个入口提示做过就换下一个。"""
        blocked = set()
        for _ in range(12):
            try:
                task = self.lookup(assignment_id)
            except (ApiError, H5stError) as exc:
                return self.fail_task("浏览", exc)
            if task is None or not is_browse(task) or remain_times(task) <= 0:
                return True
            name = str(task.get("assignmentName") or "浏览")
            chosen = None
            for item_id, jump_url in activity_items(task):
                if item_id not in blocked:
                    chosen = (item_id, jump_url)
                    break
            if chosen is None:
                print(f"浏览 {browse_title(name, task)}：没有更多入口")
                return True
            item_id, jump_url = chosen
            use_jump = jump_url if wait_duration(task, WAIT_FALLBACK) > 0 else ""
            before = as_int(task.get("completionCnt"))
            try:
                started = self.assign(assignment_id, item_id, "1", use_jump)
                raise_if_failed(started, "领取任务", OK_CODES, text_ok=True)
                if str(started.get("code")) == "0":
                    finished = started
                    self.report("浏览", browse_title(name, task, finished, step=1), finished)
                else:
                    finished = self.finish_browse(task, item_id)
                if not self.spend(task, item_id, use_jump, finished):
                    return False
            except (ApiError, H5stError) as exc:
                if isinstance(exc, ApiError) and "做过" in str(exc) and not stops_account(exc):
                    blocked.add(item_id)
                    continue
                return self.fail_task(name, exc)
            info = ((finished.get("rs") or {}).get("assignmentInfo") or {})
            if as_int(info.get("completionCnt"), before + 1) <= before:
                blocked.add(item_id)
        return True

    def do_widget(self, task: Dict[str, Any]) -> bool:
        name = str(task.get("assignmentName") or "打开桌面小组件")
        assignment_id = str(task.get("encryptAssignmentId") or "")
        item_id = entry_item(task)
        if not assignment_id or not item_id:
            print(f"任务 {name}：没有入口")
            return True
        try:
            data = self.assign(assignment_id, item_id, "0")
            raise_if_failed(data, "完成任务", OK_CODES, text_ok=True)
            self.report("任务", name, data)
            return self.spend(task, item_id, "", data)
        except (ApiError, H5stError) as exc:
            return self.fail_task(name, exc)

    def scratch_remaining(self) -> bool:
        """结束前再拉一次任务列表。canReceiveTimes 大于 0 的都刮掉。"""
        try:
            tasks = self.task_list()
        except (ApiError, H5stError) as exc:
            return self.fail_task("刮豆", exc)
        for task in tasks:
            if task.get("assignmentType") == TYPE_SIGN:
                continue
            times = as_int(task.get("canReceiveTimes"))
            if times <= 0:
                continue
            name = str(task.get("assignmentName") or "刮豆")
            item_id, jump_url = scratch_target(task)
            print(f"刮豆 {name}：剩余 {times} 次")
            for index in range(min(times, 8)):
                if index:
                    pause(8)
                try:
                    result = self.scratch(task, item_id, jump_url)
                except (ApiError, H5stError) as exc:
                    if busy_later(exc):
                        print(f"刮豆 {name}：稍后再试，这一轮先停")
                        break
                    if not self.fail_task(name, exc):
                        return False
                    break
                if rest_score(result) <= 0:
                    break
        return True

    def scratch_beans(self) -> bool:
        """打开刮京豆页，做浏览和桌面小组件，并把刮卡刮完。返回 False 表示这个账号要停。"""
        try:
            self.open_scratch()
        except (ApiError, H5stError) as exc:
            if not self.fail_task("刮京豆", exc):
                return False
            return True
        announced = set()
        for _ in range(3):
            tasks = self.take_tasks()
            if tasks is None:
                return False
            acted = False
            browse_ids = []
            for task in tasks:
                if not is_browse(task):
                    continue
                name = str(task.get("assignmentName") or "浏览")
                assignment_id = str(task.get("encryptAssignmentId") or "")
                if needs_wechat(task):
                    if assignment_id not in announced:
                        print(f"任务 {name}：需要打开小程序，跳过")
                    announced.add(assignment_id)
                    continue
                if remain_times(task) <= 0:
                    if assignment_id not in announced:
                        print(f"浏览 {browse_title(name, task)}：已完成")
                    announced.add(assignment_id)
                    continue
                if assignment_id:
                    announced.add(assignment_id)
                    browse_ids.append(assignment_id)
            for assignment_id in browse_ids:
                acted = True
                if not self.do_browse_all(assignment_id):
                    return False
            tasks = self.take_tasks()
            if tasks is None:
                return False
            for task in tasks:
                if task.get("assignmentType") != TYPE_WIDGET:
                    continue
                assignment_id = str(task.get("encryptAssignmentId") or "")
                if remain_times(task) <= 0:
                    if assignment_id not in announced:
                        print(f"任务 {task.get('assignmentName') or '打开桌面小组件'}：已完成")
                    announced.add(assignment_id)
                    continue
                announced.add(assignment_id)
                acted = True
                if not self.do_widget(task):
                    return False
            if not acted:
                break
        return self.scratch_remaining()

    def run(self) -> None:
        try:
            try:
                self.enter()
            except ApiError as exc:
                print(f"首页进入领豆失败: {exc}")
            self.sign()
            if self.scratch_beans():
                print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def remain_times(task: Dict[str, Any]) -> int:
    if task.get("completionFlag"):
        return 0
    return max(as_int(task.get("assignmentTimesLimit"), 1) - as_int(task.get("completionCnt")), 0)


def is_browse(task: Dict[str, Any]) -> bool:
    if task.get("assignmentType") != TYPE_BROWSE:
        return False
    return bool((task.get("ext") or {}).get("shoppingActivity"))


def needs_wechat(task: Dict[str, Any]) -> bool:
    ext = task.get("ext") or {}
    if as_int(ext.get("customTaskType")) == WECHAT_TASK:
        return True
    for _item_id, url in activity_items(task):
        if "gotowxminih5page" in str(url):
            return True
    return False


def activity_items(task: Dict[str, Any]) -> List[Tuple[str, str]]:
    """还没做过的入口排在前面。status 2 是这个入口已经做过。"""
    rows = (task.get("ext") or {}).get("shoppingActivity") or []
    fresh: List[Tuple[str, str]] = []
    used: List[Tuple[str, str]] = []
    if not isinstance(rows, list):
        return fresh
    for row in rows:
        if not isinstance(row, dict):
            continue
        item_id = str(row.get("itemId") or "")
        if not item_id:
            continue
        item = (item_id, str(row.get("url") or ""))
        if str(row.get("status")) == "2":
            used.append(item)
        else:
            fresh.append(item)
    return fresh + used


def entry_item(task: Dict[str, Any]) -> str:
    ext = task.get("ext") or {}
    rows = ext.get("itemInfoList") or []
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and str(row.get("status")) == "1" and row.get("itemId"):
                return str(row.get("itemId"))
        for row in rows:
            if isinstance(row, dict) and row.get("itemId"):
                return str(row.get("itemId"))
    return str(ext.get("materialId") or "")


def scratch_target(task: Dict[str, Any], item_id: str = "", jump_url: str = "") -> Tuple[str, str]:
    """刮卡沿用这个任务的入口。等待 0 秒的不带 jumpUrl。"""
    if not item_id:
        items = activity_items(task)
        if items:
            item_id, jump_url = items[0]
        if not item_id:
            item_id = entry_item(task)
        if not item_id:
            item_id = str(task.get("assignmentFirstItemId") or "")
    if wait_duration(task, WAIT_FALLBACK) <= 0 or not str(jump_url).startswith("http"):
        jump_url = ""
    return item_id, jump_url


def rest_score(data: Dict[str, Any]) -> int:
    info = ((data.get("rs") or {}).get("assignmentInfo") or {})
    if not isinstance(info, dict) or info.get("restScore") is None:
        return 1
    return as_int(info.get("restScore"))


def card_count(data: Dict[str, Any]) -> int:
    """完成任务送的刮卡次数。usable 是这次之后还剩几张。京豆不算刮卡。"""
    usable = None
    quantity = 0
    for row in reward_rows(data):
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if name == "京豆":
            continue
        if row.get("usable") is not None:
            usable = max(as_int(usable), as_int(row.get("usable")))
            continue
        if name:
            quantity += as_int(row.get("quantity"))
    if usable is not None:
        return usable
    return quantity


def busy_later(exc: BaseException) -> bool:
    """1712001「稍后再试试哦」是刮这一下太密。火爆和 403 不算这种。"""
    if not isinstance(exc, ApiError):
        return False
    text = str(exc)
    if "火爆" in text or "HTTP 403" in text or str(exc.code) in {"403", "405", "1714001", "1714002"}:
        return False
    return str(exc.code) == "1712001" or "稍后再试" in text


def stops_account(exc: BaseException) -> bool:
    text = str(exc)
    if "火爆" in text or "HTTP 403" in text:
        return True
    if not isinstance(exc, ApiError):
        return False
    if str(exc.code) in {"403", "405", "1714001", "1714002"}:
        return True
    return any(mark in text for mark in ("太火爆", "队伍有点长"))


def main() -> None:
    run_main(
        lambda cookie: SeckillClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
