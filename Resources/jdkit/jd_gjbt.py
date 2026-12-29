# -*- coding: utf-8 -*-
'''
new Env('国家补贴');
27 7 * * * jd_gjbt.py
版本：20261203
'''
"""
国家补贴频道。

数据来自 Fiddler 抓包 抓包/国家补贴.har。
页面 https://pro.m.jd.com/mall/active/DvFPmKRas9GYjDPZjT9NT14BAv6/index.html
任务 appid=SecKill2020，h5st appId=2e500。助力 appid=Bigsale，h5st appId=7f3ea。

1. 任务列表  common_task_list    channelId=7
2. 做任务    common_do_task
3. 签到      billion_sign_info、billion_do_sign
             channelId=6。项目和任务编号在页面的 signEncryptProjectId、signEncryptAssignmentId。
             todaySign=1 是今天已签。
4. 助力      common_do_task，body 只有 channelId 和 inviteCode。
             邀请码在任务列表 extMap 里，按助力任务编号取。第一个号问服务器还要不要助力好友。

只做奖励里带京豆的任务。红包、优惠券和分享跳过。
倒计时浏览先 actionType=1 领取，等 waitDuration 再 actionType=0 完成，能领再领奖。
不等的任务直接完成再领奖。交早了是浏览时间不足，再等一轮。
奖励名称正好是京豆才计入。单个任务失败继续下一个。助力没成功也继续签到和做任务。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import as_int, assignment_of, compact, success_rewards
from task_interact import InteractClient, venue_item, venue_wait

API_HOST = "https://api.m.jd.com/"
PAGE = "https://pro.m.jd.com/mall/active/DvFPmKRas9GYjDPZjT9NT14BAv6/index.html"
ACTIVE_LINK = PAGE + "?babelChannel=ttt12"

CHANNEL_ID = "7"
SIGN_CHANNEL = "6"
SIGN_PROJECT = "3iFuS7TyJpKixsa4tZj9EBMr1jxJ"
SIGN_ASSIGNMENT = "bWLRWiLiFiyMtVuzcwn5zWCAfcz"
FORM_APPID = "SecKill2020"
H5ST_APPID = "2e500"
ASSIST_APPID = "Bigsale"
ASSIST_H5ST = "7f3ea"
ACTIVITY = "国家补贴"

AREA = "12_978_4459_36521"
LNG = "119.937362"
LAT = "31.731216"
GEO_LNG = "119.927112"
GEO_LAT = "31.677937"
BROWSE_EXTRA_SECONDS = 2
MAX_ROUNDS = 12

PAGE_SIGN = r'''(() => {
  const html = document.documentElement ? document.documentElement.innerHTML : "";
  const project = html.match(/signEncryptProjectId[^A-Za-z0-9]*([A-Za-z0-9]+)/);
  const assignment = html.match(/signEncryptAssignmentId[^A-Za-z0-9]*([A-Za-z0-9]+)/);
  return (project ? project[1] : "") + "," + (assignment ? assignment[1] : "");
})()'''


class SubsidyClient(InteractClient):
    page = PAGE
    headless = "任务列表会被判定为 405"

    def __init__(self, cookie: str, assist_author: bool = False, user_agent: str = "", retries: int = 3):
        super().__init__(cookie, user_agent, retries)
        self.assist_author = assist_author
        self.bridge()
        self.tasks: List[Dict[str, Any]] = []
        self.ext_map: Dict[str, Any] = {}

    def _query(self, function_id: str, appid: str, t: str) -> Dict[str, str]:
        return {
            "area": AREA,
            "clientVersion": self.profile.client_version,
            "client": "apple",
            "loginType": "2",
            "t": t,
            "appid": appid,
            "xAPIClientLanguage": "zh_CN",
            "functionId": function_id,
            "uuid": self.uuid,
            "d_model": self.profile.d_model,
            "d_brand": self.profile.d_brand,
            "model": self.profile.d_model,
            "osVersion": self.profile.os_version,
        }

    def call(
        self,
        function_id: str,
        body: Dict[str, Any],
        appid: str = FORM_APPID,
        h5st_appid: str = H5ST_APPID,
    ) -> Dict[str, Any]:
        def send(_attempt: int):
            bridge = self.bridge()
            t = str(int(time.time() * 1000))
            body_text = compact(body)
            h5st = bridge.sign(function_id, body_text, h5st_appid, appid, "apple", self.profile.client_version, t)
            form = {
                "body": body_text,
                "h5st": h5st,
                "x-api-eid-token": self.eid_token,
            }
            url = API_HOST + "?" + urlencode(self._query(function_id, appid, t))
            return page_send(bridge, url, form, self.cookie)

        return request_json(function_id, send, self.retries, zero_retry=False)

    def refresh(self) -> None:
        data = self.call(
            "common_task_list",
            {
                "channelId": CHANNEL_ID,
                "babelChannel": "ttt12",
                "activityId": "01425483",
                "ext": {"channel": 0, "queryReceiveTimes": 1},
            },
        )
        self._raise_if_failed(data, "获取任务列表")
        result = ((data.get("data") or {}).get("result") or {})
        info = result.get("taskInfo") or {}
        tasks = info.get("taskList") or []
        if not isinstance(tasks, list):
            raise ApiError("任务列表格式异常", payload=data)
        ext_map = result.get("extMap") or {}
        self.tasks = [row for row in tasks if isinstance(row, dict)]
        self.ext_map = ext_map if isinstance(ext_map, dict) else {}

    def find(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        for task in self.tasks:
            if task.get("encryptAssignmentId") == assignment_id:
                return task
        return None

    def do_task(self, body: Dict[str, Any], action: str) -> Dict[str, Any]:
        data = self.call("common_do_task", body)
        self._raise_if_failed(data, action)
        return data

    def place(self, body: Dict[str, Any]) -> Dict[str, Any]:
        body.update(
            {
                "mainChannel": "1",
                "gps_area": AREA,
                "geoLng": GEO_LNG,
                "geoLat": GEO_LAT,
                "lng": LNG,
                "lat": LAT,
                "activeLink": ACTIVE_LINK,
            }
        )
        return body

    def run(self) -> None:
        try:
            self.refresh()
            self.assist()
            self.do_sign()
            self.do_beans()
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def assist(self) -> None:
        if not self.assist_author:
            return
        from author_tasks import author_code, author_open, note_author_assist

        pin = self.profile.pt_pin
        if not author_open(ACTIVITY, True):
            return
        code = author_code()

        def report(status: str, reason: str) -> None:
            note_author_assist(ACTIVITY, pin, status, reason)

        try:
            data = self.call(
                "common_do_task",
                {"channelId": CHANNEL_ID, "inviteCode": code},
                ASSIST_APPID,
                ASSIST_H5ST,
            )
        except (ApiError, H5stError) as exc:
            print(f"助力 好友：{exc}")
            report("fail", str(exc))
            return
        result = assignment_of(data)
        message = str(result.get("msg") or ((data.get("data") or {}).get("bizMsg") or ""))
        sub = str(result.get("subCode") or "")
        if sub == "0":
            print("助力 好友：已完成")
            report("ok", "已完成")
            return
        status = "fail"
        if any(word in message for word in ("足够", "上限")):
            status = "full"
        elif any(word in message for word in ("已经", "已助力", "助力过")):
            status = "done"
        print(f"助力 好友：{message or '没有记上'}")
        report(status, message or "没有记上")

    def sign_ids(self) -> Tuple[str, str]:
        raw = str(self.bridge().eval_js(PAGE_SIGN) or "")
        project, _, assignment = raw.partition(",")
        project = project.strip() or SIGN_PROJECT
        assignment = assignment.strip() or SIGN_ASSIGNMENT
        return project, assignment

    def do_sign(self) -> None:
        project, assignment = self.sign_ids()
        body = self.place(
            {
                "channelId": SIGN_CHANNEL,
                "encryptProjectId": project,
                "encryptAssignmentId": assignment,
                "todayAward": "1",
            }
        )
        try:
            data = self.call("billion_sign_info", body)
            self._raise_if_failed(data, "签到查询")
        except (ApiError, H5stError) as exc:
            print(f"签到 失败：{exc}")
            return
        info = (((data.get("data") or {}).get("result") or {}).get("signInfo") or {})
        if str(info.get("todaySign") or "") == "1":
            return
        try:
            signed = self.call("billion_do_sign", body)
            self._raise_if_failed(signed, "签到")
        except (ApiError, H5stError) as exc:
            print(f"签到 失败：{exc}")
            return
        rewards = (((signed.get("data") or {}).get("result") or {}).get("rewards") or [])
        beans = 0
        if isinstance(rewards, list):
            for row in rewards:
                if isinstance(row, dict) and str(row.get("rewardName") or "") == "京豆":
                    beans += as_int(row.get("quantity"))
        self.gain("签到", beans)

    def do_beans(self) -> None:
        ids = [
            str(task.get("encryptAssignmentId") or "")
            for task in self.tasks
            if bean_task(task) and task.get("encryptAssignmentId")
        ]
        for assignment_id in ids:
            self.do_one(assignment_id)

    def do_one(self, assignment_id: str) -> None:
        for _ in range(MAX_ROUNDS):
            task = self.find(assignment_id)
            if not task:
                return
            name = str(task.get("assignmentName") or assignment_id)
            title = progress_title(name, task)
            if can_receive(task):
                self.claim(task, title)
                continue
            if task.get("completionFlag") or remain_times(task) <= 0:
                return
            item = venue_item(task)
            if not item:
                print(f"浏览 {title}：没有可浏览的入口")
                return
            before = as_int(task.get("completionCnt"))
            try:
                data = self.finish_task(task, assignment_id, item)
            except (ApiError, H5stError) as exc:
                print(f"浏览 {title} 失败：{exc}")
                return
            self.refresh()
            fresh = self.find(assignment_id)
            if fresh and can_receive(fresh):
                self.claim(fresh, progress_title(name, fresh))
                continue
            self.note(title, data)
            shown = fresh or task
            if as_int(shown.get("completionCnt")) <= before:
                return

    def finish_task(self, task: Dict[str, Any], assignment_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "")
        ext = task.get("ext") or {}
        wait = as_int(ext.get("waitDuration"))
        outer = as_int(ext.get("outerTaskType"), -1)
        if wait > 0 or outer in (7, 8, 9):
            self.do_task(self.action_body(assignment_id, item_id, 1, {"jumpUrl": item.get("url") or ""}), "领取浏览")
            pause(venue_wait(task, 1, BROWSE_EXTRA_SECONDS))
            finish = self.action_body(assignment_id, item_id, 0, {"doReceiveRewards": None})
            try:
                return self.do_task(finish, "完成浏览")
            except ApiError as exc:
                if "浏览时间不足" not in str(exc):
                    raise
                pause(BROWSE_EXTRA_SECONDS)
                return self.do_task(finish, "完成浏览")
        return self.do_task(self.action_body(assignment_id, item_id, 0, {"doReceiveRewards": None}), "完成浏览")

    def claim(self, task: Dict[str, Any], title: str) -> None:
        item = venue_item(task)
        item_id = str((item or {}).get("itemId") or "1")
        assignment_id = str(task.get("encryptAssignmentId") or "")
        try:
            data = self.do_task(
                self.action_body(assignment_id, item_id, 0, {"doReceiveRewards": 1}),
                "浏览领奖",
            )
        except (ApiError, H5stError) as exc:
            print(f"浏览 {title} 失败：{exc}")
            return
        self.refresh()
        self.note(title, data)

    def action_body(self, assignment_id: str, item_id: str, action: int, ext: Dict[str, Any]) -> Dict[str, Any]:
        return self.place(
            {
                "channelId": CHANNEL_ID,
                "itemId": item_id,
                "assignmentId": assignment_id,
                "ext": ext,
                "actionType": action,
            }
        )

    def note(self, title: str, data: Dict[str, Any]) -> None:
        self.gain(f"浏览 {title}", bean_count(data))

    @staticmethod
    def _raise_if_failed(data: Dict[str, Any], action: str) -> None:
        code = data.get("code")
        if str(code) not in ("0", "200"):
            message = data.get("msg") or data.get("message") or "未知错误"
            raise ApiError(f"{action}失败: code={code} msg={message}", code, data)
        inner = data.get("data")
        if not isinstance(inner, dict):
            return
        biz = inner.get("bizCode")
        if biz not in (0, "0", None):
            message = inner.get("bizMsg") or inner.get("message") or "未知错误"
            raise ApiError(f"{action}失败: bizCode={biz} msg={message}", biz, data)
        result = inner.get("result")
        if not isinstance(result, dict):
            return
        assignment = result.get("assignmentResult")
        if not isinstance(assignment, dict):
            return
        sub = assignment.get("subCode")
        if sub is None or str(sub) in ("0", "1", "2", "103"):
            return
        message = assignment.get("msg") or "未知错误"
        raise ApiError(f"{action}失败: subCode={sub} msg={message}", sub, data)


def bean_task(task: Dict[str, Any]) -> bool:
    """助力任务单独走邀请码。其余只做奖励、名称或说明里带京豆的。"""
    if as_int(task.get("assignmentType")) == 2:
        return False
    text = " ".join(
        [
            str(task.get("assignmentName") or ""),
            str(task.get("assignmentDesc") or ""),
            compact(task.get("rewards") or []),
        ]
    )
    return "京豆" in text


def bean_count(data: Dict[str, Any]) -> int:
    total = 0
    for row in success_rewards(assignment_of(data)):
        if str(row.get("rewardName") or "") == "京豆":
            total += as_int(row.get("quantity"))
    return total


def can_receive(task: Dict[str, Any]) -> bool:
    return as_int(task.get("canReceiveTimes")) > 0


def remain_times(task: Dict[str, Any]) -> int:
    return max(as_int(task.get("assignmentTimesLimit"), 1) - as_int(task.get("completionCnt")), 0)


def progress_title(name: str, task: Dict[str, Any]) -> str:
    limit = as_int(task.get("assignmentTimesLimit"), 1)
    if limit <= 1:
        return name
    current = as_int(task.get("completionCnt"))
    if current <= 0:
        current = 1
    if current > limit:
        current = limit
    return f"{name}({current}/{limit})"


def main() -> None:
    state = {"index": 0}

    def start(cookie: str) -> None:
        state["index"] += 1
        SubsidyClient(cookie, assist_author=state["index"] == 1).run()

    run_main(
        start,
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
