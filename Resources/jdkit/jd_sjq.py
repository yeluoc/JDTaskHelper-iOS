# -*- coding: utf-8 -*-
'''
new Env('手机圈');
0 18 * * * jd_sjq.py
版本：20261115
'''
"""
手机圈。圈子里有未完成的浏览解锁盲盒时，打开页面等 15 秒，再提交完成并领取盲盒，然后去做权益中心掉落的盒子。

新圈子加在 CIRCLES 里，写圈子 id 或完整地址，一行一个。
浏览后如果圈子里有连续签到，先签到再去开盲盒。签到数据和接口来自 小豆任务.har 里的米粉圈。
数据来自 Fiddler 抓包 京东圈子盲盒.har、手机圈.har（2026-10-31）、手机圈2.har（2026-11-05）。
页面 https://pro.m.jd.com/mall/active/34bpxyqcsNkowPnSfyhS1c11qwga/index.html
圈子浏览在 linkTask 上。等够秒数后 actionType=0 才算浏览完成，actionType=100 领取盲盒。
只打开页面不会改变未浏览状态。从圈子开盒进权益中心时，页面先是「还有1个签到盲盒待开」。
点「点击领取」走 signBlindDaily，成功码 1711000，响应 rs 是空的。随后才拉首页，extraTaskNew 里出现浏览盲盒。
这次点开后的第一项是「浏览直播惊喜盲盒」，完成一次是 2 个京豆，奖励名称是「盲盒浏览任务京豆」。

1. 开签到盒 bff_rights_center_index_sign  scene=signBlindDaily                 h5st appId=b63ff
2. 首页       bff_rights_center_index       scene=index                        h5st appId=1ff7a
3. 领取浏览   bff_rightsCenter_interaction  scene=commonDoInteractiveAssignment actionType=1  h5st appId=b63ff
4. 完成浏览   bff_rightsCenter_interaction  scene=commonDoInteractiveAssignment actionType=0  h5st appId=b63ff

5. 查圈子     subject_app_bff_queryCircleMainInfo   h5st appId=ad41d
6. 连续签到   subject_app_bff_getTaskRewardPanel    h5st appId=bb1d9

权益中心表单、倒计时浏览和圈子签到见 utils/task_babel.py。
订阅任务没有完成请求，跳过。盲盒从权益中心页面签名，圈子签到从圈子页面签名。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE、JD_UA、JD_UUID。
"""

import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from proxy_pool import HotSkip, ProxyError, pool
from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_babel import (
    BROWSE_WAIT_SECONDS,
    CIRCLE_H5ST_HOME,
    HEADLESS_403,
    CircleSign,
    RightsCenter,
    bean_count,
    browse_title,
    countdown_finish,
    wait_duration,
)
from task_common import TYPE_BROWSE, as_int, compact, open_venue, plain_eid, print_gain

PAGE_ID = "34bpxyqcsNkowPnSfyhS1c11qwga"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html"

ACTIVITY_CODE = "redPackageTask"
H5ST_INDEX = "1ff7a"
H5ST_ASSIGN = "b63ff"
# 权益中心表单里 loginWQBiz 后面的字段，顺序和抓包一致。
FORM_TAIL = {"scval": "test01", "xAPIClientLanguage": "zh_CN"}

# 浏览 15 秒解锁盲盒的圈子。写圈子 id，或 comment.m.jd.com 的完整地址。新圈子加一行。
CIRCLES = [
    "13543335",
    "13727624",
    "14593576",
    "14713569",
    "14623667",
    "13813400",
]
CIRCLE_HOME = "https://comment.m.jd.com/circle/home?id={}&source=8"

# 抓包里的定位。任务列表不返回这三项，领取和完成都带上。
AREA = "12-978-4459-36521"
GC_LAT = "31.677978"
GC_LNG = "119.927061"

# 查询成功是 1711000。领取成功是 1。完成成功是 0。110 是浏览时长不够。
CODE_INDEX_OK = "1711000"
CODE_STARTED = "1"
CODE_DONE = "0"
# waitDuration 读不出时按 0 秒算，再和倒计时、15 秒取大。
WAIT_FALLBACK = 0


def device_pair(token: str) -> Tuple[str, str]:
    """设备令牌拆成抓包里的 eid 和 jsToken。jsToken 是完整值，eid 去掉前缀和尾段。"""
    token = (token or "").strip()
    eid = plain_eid(token)
    if "AAAA" in eid:
        eid = eid.split("AAAA", 1)[0]
    return eid, token

class BlindBoxClient(RightsCenter, CircleSign):
    def __init__(self, cookie: str, user_agent: str = "", timeout: float = 15, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self.circle_meta: Dict[str, Tuple[str, str]] = {}
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def call(self, function_id: str, body: Dict[str, Any], scene: str, app_id: str) -> Dict[str, Any]:
        return self.rights_call(function_id, body, scene, app_id, FORM_TAIL, network_retry=False)

    def run(self) -> None:
        try:
            self.sign_circles()
            self._bridge = EdgeBridge(self.user_agent, PAGE, headless=HEADLESS_403)
            self.browse_circles()
            self.open_sign_box()
            tasks = self.task_list()
            if not tasks:
                print("惊喜盲盒：今天没有可浏览的盒子")
            for task in tasks:
                self.do_one(task)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def browse_circles(self) -> None:
        seen = set()
        for raw in CIRCLES:
            url, circle_id = circle_target(raw)
            if not url or circle_id in seen:
                continue
            seen.add(circle_id or url)
            title, channel = self.circle_meta.get(circle_id, ("", ""))
            if circle_id and not channel:
                brief_title, channel = self.circle_brief(circle_id)
                title = title or brief_title
            name = title or circle_id or url
            task = self.unlock_task(channel) if channel else None
            if not task:
                print(f"浏览 圈子 {name}：没有解锁盲盒")
                continue
            if not task.get("completionFlag"):
                self.open_page(url, "https://comment.m.jd.com/")
                finished = countdown_finish(
                    browse_seconds(task),
                    lambda _again: self.link_assign(task, "0"),
                    title=f"圈子 {name}",
                )
                code = str(finished.get("code"))
                if code != CODE_DONE:
                    msg = finished.get("msg") or finished.get("displayMsg") or code
                    if "未登录" in str(msg):
                        raise ApiError(f"未登录: {msg}", finished.get("code"), finished)
                    print(f"浏览 圈子 {name}：{msg}")
                    continue
                self.report(f"圈子 {name}", finished)
            else:
                print(f"浏览 圈子 {name}：已完成")
            opened = self.link_assign(task, "100")
            self.report_link_open(name, opened)

    def sign_circles(self) -> None:
        ids: List[str] = []
        seen = set()
        for raw in CIRCLES:
            _, circle_id = circle_target(raw)
            if not circle_id or circle_id in seen:
                continue
            seen.add(circle_id)
            ids.append(circle_id)
        if not ids:
            return
        bridge = EdgeBridge(self.user_agent, CIRCLE_HOME.format(ids[0]), headless=HEADLESS_403)
        try:
            for circle_id in ids:
                self.sign_circle(bridge, circle_id)
        finally:
            bridge.close()

    def sign_circle(self, bridge: EdgeBridge, circle_id: str) -> None:
        info = self.circle_home(
            bridge,
            circle_id,
            {
                "circleId": circle_id,
                "needCrossCircle": 0,
            },
        )
        if info is None:
            return
        title = str(info.get("title") or circle_id)
        channel = str(info.get("channelCode") or "")
        if not channel:
            title, channel = self.load_channel(bridge, circle_id, title)
        self.circle_meta[circle_id] = (title, channel)
        self.sign_circle_jobs(bridge, circle_id, title, info, text_ids=False)

    def load_channel(self, bridge: EdgeBridge, circle_id: str, title: str) -> Tuple[str, str]:
        """签到查询没带出频道时，再按圈子首页的参数要一次 channelCode。"""
        home = self.circle_call(
            bridge,
            "subject_app_bff_queryCircleMainInfo",
            {
                "circleId": circle_id,
                "source": "8",
                "needCrossCircle": 1,
                "encAssignId": "",
                "latitude": "",
                "longitude": "",
            },
            CIRCLE_H5ST_HOME,
        )
        info = ((home.get("data") or {}).get("circleBasicInfo") or {}) if isinstance(home, dict) else {}
        found = str(info.get("title") or title)
        return found, str(info.get("channelCode") or "")

    def unlock_task(self, channel: str) -> Optional[Dict[str, Any]]:
        """圈子频道里的浏览解锁盲盒。未完成的优先。"""
        data = self.call(
            "bff_rightsCenter_jdInteractTask",
            {
                "scene": "jdInteractTask",
                "commonScene": "linkTask",
                "taskType": "newBeanTask",
                "channelCode": channel,
            },
            "jdInteractTask",
            H5ST_ASSIGN,
        )
        code = str(data.get("code"))
        if code != CODE_INDEX_OK:
            msg = str(data.get("msg") or data.get("displayMsg") or code)
            if "未登录" in msg or code in {"3", "13"}:
                raise ApiError(f"未登录: {msg}", code, data)
            print(f"解锁盲盒：{msg}")
            return None
        rows = ((data.get("rs") or {}).get("beanTask") or {}).get("taskList") or []
        if not isinstance(rows, list):
            return None
        done: Optional[Dict[str, Any]] = None
        for task in rows:
            if not isinstance(task, dict) or not is_circle_box(task):
                continue
            if not task.get("completionFlag"):
                return task
            done = done or task
        return done

    def link_assign(self, task: Dict[str, Any], action_type: str) -> Dict[str, Any]:
        """圈子浏览完成是 actionType=0，领取盲盒是 actionType=100。"""
        config = ((task.get("ext") or {}).get("linkTaskConfig") or {})
        return self.call(
            "bff_rightsCenter_interaction",
            {
                "scene": "commonDoInteractiveAssignment",
                "activityCode": "newBeanTask",
                "businessScenario": "linkTask",
                "assignmentId": str(task.get("encryptAssignmentId") or ""),
                "actionType": action_type,
                "itemId": "",
                "pid": str(config.get("pid") or ""),
                "tid": str(config.get("tid") or ""),
            },
            "commonDoInteractiveAssignment",
            H5ST_ASSIGN,
        )

    def report_link_open(self, name: str, data: Dict[str, Any]) -> None:
        code = str(data.get("code"))
        msg = str(data.get("msg") or data.get("displayMsg") or "")
        if "未登录" in msg or code in {"3", "13"}:
            raise ApiError(f"未登录: {msg}", data.get("code"), data)
        if code == CODE_DONE:
            self.report(name, data, "开盲盒")
            return
        if any(mark in msg for mark in ("已领", "已完成", "没有")):
            print(f"开盲盒 {name}：已完成")
            return
        print(f"开盲盒 {name}：{msg or code}")

    def circle_brief(self, circle_id: str) -> Tuple[str, str]:
        body = compact(
            {
                "circleId": circle_id,
                "source": "8",
                "needCrossCircle": 1,
                "encAssignId": "",
                "latitude": "",
                "longitude": "",
            }
        )
        form = {
            "functionId": "subject_app_bff_queryCircleMainInfo",
            "appid": "circle-topic-m",
            "loginType": "2",
            "client": "apple",
            "clientVersion": self.profile.client_version,
            "body": body,
        }
        try:
            resp = pool.post(
                "https://api.m.jd.com/queryCircleMainInfoPreload",
                data=form,
                headers={
                    "User-Agent": self.user_agent,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Cookie": self.cookie,
                    "Referer": CIRCLE_HOME.format(circle_id),
                    "Origin": "https://comment.m.jd.com",
                },
                timeout=self.timeout,
            )
            data = resp.json()
        except (HotSkip, ProxyError):
            raise
        except (requests.RequestException, ValueError, TypeError):
            return "", ""
        info = ((data.get("data") or {}).get("circleBasicInfo") or {}) if isinstance(data, dict) else {}
        return str(info.get("title") or ""), str(info.get("channelCode") or "")

    def open_sign_box(self) -> None:
        """「还有1个签到盲盒待开」。不点这一下，首页不会带出后面的浏览盲盒。"""
        data = self.call(
            "bff_rights_center_index_sign",
            {
                "baseVersion": "2.0.0",
                "scene": "signBlindDaily",
                "area": AREA.replace("-", "_"),
                "gcLat": GC_LAT,
                "gcLng": GC_LNG,
            },
            "signBlindDaily",
            H5ST_ASSIGN,
        )
        code = str(data.get("code"))
        msg = str(data.get("msg") or data.get("displayMsg") or "")
        if "未登录" in msg or code in {"3", "13"}:
            raise ApiError(f"未登录: {msg}", data.get("code"), data)
        if code == CODE_INDEX_OK:
            print("签到盲盒：已完成")
            return
        print(f"签到盲盒：{msg or code}")

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(
            "bff_rights_center_index",
            {
                "baseVersion": "2.0.0",
                "modelVersion": "2.0.0",
                "queryTypes": "SIGN_DAILY",
                "scene": "index",
                "dayReceiveChannelId": "11642",
                "dayReceiveFloorId": "12461",
                "signResourceId": "",
                "areaCode": "0",
                "otherApis": [
                    {
                        "api": "bff_exec_func",
                        "businessParam": {
                            "duccKeys": "rights.center.blindBox",
                            "multilingual": True,
                            "scene": "duccResourceConfig",
                            "secondDomain": "center",
                            "firstDomain": "rights",
                        },
                    }
                ],
            },
            "index",
            H5ST_INDEX,
        )
        code = str(data.get("code"))
        if code != CODE_INDEX_OK:
            msg = data.get("msg") or data.get("displayMsg") or code
            if "未登录" in str(msg) or code in {"3", "13"}:
                raise ApiError(f"未登录: {msg}", code, data)
            print(f"惊喜盲盒：{msg}")
            return []
        rows = ((((data.get("rs") or {}).get("SIGN") or {}).get("extInfo") or {}).get("extraTaskNew") or [])
        if not isinstance(rows, list):
            print("惊喜盲盒：任务格式异常")
            return []
        return [row for row in rows if isinstance(row, dict)]

    def do_one(self, task: Dict[str, Any]) -> None:
        name = str(task.get("assignmentName") or "惊喜盲盒")
        if as_int(task.get("assignmentType")) != TYPE_BROWSE:
            print(f"{name}：不是浏览开盒，跳过")
            return
        title = browse_title(name, task, step=1)
        if task.get("completionFlag"):
            print(f"浏览 {title}：已完成")
            return
        ext = task.get("ext") or {}
        if ext.get("customTaskType") not in (0, "0", None) or not ext.get("shoppingActivity"):
            print(f"浏览 {title}：没有可直接完成的会场，跳过")
            return
        assignment_id, item_id, jump_url = task_ids(task)
        if not assignment_id or not item_id:
            print(f"浏览 {title}：缺少任务参数")
            return
        started = self.assign(assignment_id, item_id, "1", jump_url)
        code = str(started.get("code"))
        if code == CODE_DONE:
            self.report(title, started)
            return
        if code != CODE_STARTED:
            print(f"浏览 {title}：{started.get('msg') or started.get('displayMsg') or code}")
            return
        wait = max(wait_duration(task, WAIT_FALLBACK), countdown_seconds(started), BROWSE_WAIT_SECONDS)
        self.open_page(jump_url)
        finished = countdown_finish(wait, lambda _again: self.assign(assignment_id, item_id, "0"), title=title)
        if str(finished.get("code")) != CODE_DONE:
            print(f"浏览 {title}：{finished.get('msg') or finished.get('displayMsg') or finished.get('code')}")
            return
        self.report(browse_title(name, task, finished, step=1), finished)

    def assign(self, assignment_id: str, item_id: str, action_type: str, jump_url: str = "") -> Dict[str, Any]:
        eid, token = device_pair(self.eid_token)
        ext: Dict[str, str] = {"deviceInfo": compact({"eid": eid, "jsToken": token})}
        if jump_url and action_type == "1":
            ext["jumpUrl"] = jump_url
        return self.call(
            "bff_rightsCenter_interaction",
            {
                "scene": "commonDoInteractiveAssignment",
                "activityCode": ACTIVITY_CODE,
                "actionType": action_type,
                "assignmentId": assignment_id,
                "itemId": item_id,
                "area": AREA,
                "gcLat": GC_LAT,
                "gcLng": GC_LNG,
                "ext": ext,
            },
            "commonDoInteractiveAssignment",
            H5ST_ASSIGN,
        )

    def open_page(self, url: str, referer: str = "") -> None:
        open_venue(url, self.user_agent, self.cookie, referer or PAGE, self.timeout)

    def report(self, title: str, data: Dict[str, Any], label: str = "浏览") -> None:
        beans = bean_count(data, details=False, loose=True)
        self.beans += beans
        print_gain(f"{label} {title}", beans)

def circle_target(raw: str) -> Tuple[str, str]:
    """圈子 id 或完整地址都收成可打开的链接。返回 (地址, id)。"""
    text = str(raw or "").strip()
    if not text:
        return "", ""
    matched = re.search(r"[?&]id=(\d+)", text)
    if text.startswith("http"):
        return text, matched.group(1) if matched else ""
    circle_id = matched.group(1) if matched else text
    if not circle_id.isdigit():
        return "", ""
    return CIRCLE_HOME.format(circle_id), circle_id

def task_ids(task: Dict[str, Any]) -> Tuple[str, str, str]:
    assignment_id = str(task.get("encryptAssignmentId") or "")
    activities = (task.get("ext") or {}).get("shoppingActivity") or []
    item_id = ""
    jump_url = ""
    if isinstance(activities, list):
        for row in activities:
            if not isinstance(row, dict):
                continue
            if as_int(row.get("status"), 1) != 1 and row.get("status") not in (None, ""):
                continue
            item_id = str(row.get("itemId") or row.get("advId") or "")
            jump_url = str(row.get("url") or "")
            if item_id:
                break
    if not item_id:
        item_id = str(task.get("assignmentFirstItemId") or "")
    return assignment_id, item_id, jump_url

def is_circle_box(task: Dict[str, Any]) -> bool:
    """文案里可能是「解锁盲盒」，也可能是「解锁惊喜盲盒」。两种都认。"""
    config = ((task.get("ext") or {}).get("linkTaskConfig") or {})
    if not config.get("pid") or not config.get("tid"):
        return False
    return "盲盒" in compact(task)

def browse_seconds(task: Dict[str, Any]) -> int:
    desc = str(task.get("assignmentDesc") or "")
    matched = re.search(r"Countdown\{(\d+)\}", desc) or re.search(r"(\d+)\s*秒", desc)
    seconds = as_int(matched.group(1)) if matched else 0
    return max(seconds, BROWSE_WAIT_SECONDS)

def countdown_seconds(data: Dict[str, Any]) -> int:
    url = str((((data.get("rs") or {}).get("assignmentInfo") or {}).get("toUrl")) or "")
    matched = re.search(r'"second"\s*:\s*(\d+)', url)
    if not matched:
        return 0
    return as_int(matched.group(1))

def main() -> None:
    run_main(
        lambda cookie: BlindBoxClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
