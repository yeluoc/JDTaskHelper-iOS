# -*- coding: utf-8 -*-
'''
new Env('权益中心领豆');
11 15 * * * jd_qyzxld.py
版本：20261207
'''
"""
权益中心领豆：京喜 6 豆、排行榜首页进入领豆，以及试用频道首页进入领豆。

京喜数据来自 惊喜6豆.har（2026-10-30）。
页面 https://pro.m.jd.com/mall/active/2iqSwv1JiDHxAkHAikfU6XAECFmo/index.html
从权益中心（babelChannel=ttt431）打开后退出，生成首页进入任务；
再从首页（babelChannel=ttt2）进入，自动把京豆发下来。
小组件来自 京东校园.har（2026-11-15）。queryActive 里 taskType=22。
先用校园浏览京喜的渠道（babelChannel=ttt129，installed=0）生成任务，
再从小组件入口（babelChannel=ttt484，installed=1）进入，进度满后发京豆。
接口 appid=jx_h5_babel，h5st appId=832f1，请求从京喜页面里的浏览器发出。

排行榜数据来自 权益-排行榜.har（2026-10-30）。
页面 https://pro.m.jd.com/mall/active/2AtWT3nUsYKt9uXycPVMG8XAM9fA/index.html
从权益中心进入才会领到「首页进入」任务，首页进入后还要再领一次奖。
接口 doRankChannelTask，appid=newrank_action，页面里关了加固，不签 h5st。

试用数据来自 试用中心.har（2026-11-09）。
页面 https://pro.m.jd.com/mall/active/G7sQ92vWSBsTHzk4e953qUGWQJ4/index.html
从权益中心（babelChannel=ttt118）进入，完成首页进入任务；
再从首页（babelChannel=ttt63）进入，领取京豆。
接口 qryH5BabelFloors、common_do_task，appid=newtry，h5st appId=35fa0。
任务号从楼层里读，楼层没有返回时用这次抓包的任务号。

青龙需要 node、chromium、xvfb，和京东特价相同。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE、JD_UA。
"""

import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

from proxy_pool import HotSkip, pool
from account_common import apply_device, carried_earnings, pause, run_entry, run_main, save_script_earnings
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, H5stError, page_send, request_json
from task_common import BEAN, as_int, bean_total, compact, sign_str, success_rewards

API = "https://api.m.jd.com/api"
PAGE_ID = "2iqSwv1JiDHxAkHAikfU6XAECFmo"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=ttt2"
)
# 楼层 boardParams：configId、configId2、widgetConfigId。
CONFIG_IDS = "694e9b25e854ff9b013373a3,67ea9a16512557d84cdcca5e,6aaf5036f68e8d75b3ef8ec8"
# 权益中心入口。退出弹窗用这个渠道生成任务。
TTT_BENEFIT = "ttt431"
# 首页入口。领豆必须走这个渠道。
TTT_HOME = "ttt2"
# 小组件。ttt129 是这次从校园浏览京喜、还没装上时的渠道。ttt484 是小组件点进来的渠道。
TTT_WIDGET_FROM = "ttt129"
TTT_WIDGET = "ttt484"
TASK_WIDGET = 22

# 排行榜首页进入。assignment 和 itemId 来自这次抓包的入口任务。
RANK_PAGE = "https://pro.m.jd.com/mall/active/2AtWT3nUsYKt9uXycPVMG8XAM9fA/index.html"
RANK_ASSIGNMENT = "TsL16hk7rvTCAgZVPXMqVoyEZda"
RANK_ITEM = "ttt1"
RANK_JUMP = 'openApp.jdMobile://virtual?params={"category":"jump","des":"HomePage"}'
RANK_API = "https://api.m.jd.com/client.action"
# 首访激励。queryActive 里 taskType=1。
TASK_HOME_CLICK = 1
# 10 已生成，25 已到账。
STATUS_PROGRESS = 10
STATUS_AWARDED = 25

# 试用首页进入。楼层和渠道来自试用中心.har。
TRIAL_ACTIVITY = "G7sQ92vWSBsTHzk4e953qUGWQJ4"
TRIAL_PAGE = "https://pro.m.jd.com/mall/active/" + TRIAL_ACTIVITY + "/index.html"
TRIAL_BENEFIT_PAGE = TRIAL_PAGE + "?babelChannel=ttt118"
TRIAL_HOME_PAGE = TRIAL_PAGE + "?babelChannel=ttt63"
TRIAL_FLOOR = "122572153"
TRIAL_PAGE_ID = "5366891"
TRIAL_CHANNEL = "20"
TRIAL_ITEM = "1"
# 权益中心进试用。只完成，弹出首页进入领豆。
TRIAL_BENEFIT = "ttt118"
# 首页进试用。这次才发京豆。
TRIAL_HOME = "ttt63"
TRIAL_FORM_APPID = "newtry"
TRIAL_H5ST_APPID = "35fa0"
TRIAL_API = "https://api.m.jd.com/"
TRIAL_AREA = "12_978_4459_36521"
# 楼层没读到任务时，用这次抓包里的首页进入任务。
TRIAL_ASSIGNMENT = "3VrmK6eu5naGAES6xNjg1zEA4xjU"
# 0 领任务，1 完成后领，2 等首页进入，3 首页已进入可领，4 已领。
TRIAL_STATUS_TAKE = "0"
TRIAL_STATUS_UNQUALIFIED = "1"
TRIAL_STATUS_WAIT_HOME = "2"
TRIAL_STATUS_QUALIFIED = "3"
TRIAL_STATUS_DONE = "4"

FORM_APPID = "jx_h5_babel"
H5ST_APPID = "832f1"
CLIENT = "jxh5"
CLIENT_VERSION = "1.2.5"
APP_CODE = "ms1888ebbf"
SIGN_KEY = "xtl_sqg_mall-^&*-damai_(789)_@#$"

# 当前没有可发放的任务。退出弹窗之前，或者今天已经领过，都会是这个。
CODE_NO_TASK = "1102"
# 页面里会重试一次的发放失败。
CODE_DRAW_FAILED = "1103"
CODE_SYSTEM = "-6"

class JingxiBeanClient:
    def __init__(self, cookie: str, user_agent: str = "", timeout: float = 15, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge = EdgeBridge(self.user_agent, PAGE)

    def close(self) -> None:
        self._bridge.close()

    def call(self, function_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            t = str(int(time.time() * 1000))
            body = dict(fields)
            body["sceneval"] = 2
            body["buid"] = 325
            body["appCode"] = APP_CODE
            body["time"] = int(t)
            body["signStr"] = sign_str(body, SIGN_KEY)
            body_text = compact(body)
            h5st = self._bridge.sign(function_id, body_text, H5ST_APPID, FORM_APPID, CLIENT, CLIENT_VERSION, t)
            form = {
                "functionId": function_id,
                "appid": FORM_APPID,
                "t": t,
                "channel": CLIENT,
                "clientVersion": CLIENT_VERSION,
                "client": CLIENT,
                "uuid": self.uuid,
                "cthr": "1",
                "xAPIRegion": "CN",
                "xAPIClientLanguage": "zh_CN",
                "xAPIClientMode": "0",
                "xAPITz": "Asia/Shanghai",
                "xAPICurrency": "CNY",
                "loginType": "2",
                "x-api-eid-token": self.eid_token,
                "body": body_text,
                "h5st": h5st,
            }
            return page_send(self._bridge, f"{API}?functionId={function_id}", form, self.cookie)

        return request_json(function_id, send, self.retries, network_retry=False)

    def run(self) -> None:
        try:
            try:
                self._bridge.goto(self._page(TTT_BENEFIT), PAGE_ID)
                config_id = self.benefit_task_id()
                if config_id:
                    self.open_exit_task(config_id)
                else:
                    print("京喜 权益中心没有待触发的首访激励，直接从首页入口领")
                self._bridge.goto(self._page(TTT_HOME), PAGE_ID)
                self.draw_home()
                self.do_widget()
            finally:
                self.close()
            self.do_trial()
            self.do_rank()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)

    def _page(self, ttt_id: str) -> str:
        return (
            "https://pro.m.jd.com/mall/active/"
            + PAGE_ID
            + "/index.html?babelChannel="
            + ttt_id
        )

    def benefit_task_id(self) -> str:
        data = self.call(
            "jxzy_active_queryActive",
            {
                "activeVersion": 2,
                "configIds": CONFIG_IDS,
                "pageId": PAGE_ID,
                "tttId": TTT_BENEFIT,
                "edit": 0,
                "benefitEdit": 0,
                "canInstall": 1,
                "installed": 0,
            },
        )
        code = str(data.get("code"))
        if code == "13":
            raise ApiError("未登录", code, data)
        if code != "0":
            print(f"京喜 查询首访激励：{data.get('msg') or code}")
            return ""
        rows = ((data.get("data") or {}).get("popWindowConfigList") or [])
        if not isinstance(rows, list):
            return ""
        for row in rows:
            if not isinstance(row, dict):
                continue
            if as_int(row.get("taskType")) != TASK_HOME_CLICK:
                continue
            config_id = str(row.get("configId") or "")
            name = row.get("taskName") or "首访激励"
            if config_id:
                print(f"京喜 权益中心：{name}")
                return config_id
        return ""

    def open_exit_task(self, config_id: str) -> None:
        data = self.call(
            "jxzy_active_getPopWindowInfo",
            {
                "activeVersion": 2,
                "configId": config_id,
                "pageId": PAGE_ID,
                "tttId": TTT_BENEFIT,
                "edit": 0,
                "benefitEdit": 0,
                "callType": 0,
                "taskNext": 0,
                "canInstall": 0,
                "installed": 0,
            },
        )
        code = str(data.get("code"))
        if code != "0":
            print(f"京喜 退出弹窗：{data.get('msg') or code}")
            return
        info = ((data.get("data") or {}).get("taskInfo") or {})
        if not isinstance(info, dict):
            print("京喜 退出弹窗：没有任务")
            return
        status = as_int(info.get("taskStatus"))
        beans = as_int(info.get("awardBeanNum"))
        if status == STATUS_AWARDED:
            print("京喜 退出弹窗：今天已经领过")
            return
        if status == STATUS_PROGRESS and beans > 0:
            print(f"京喜 退出弹窗：已生成首页进入领豆，京豆🥔 x{beans}")
            return
        print(f"京喜 退出弹窗：任务状态 {status}")

    def draw_home(self) -> None:
        data = self.call(
            "jxzy_active_drawBeanPopWindow",
            {
                "pageId": PAGE_ID,
                "configId": "",
                "configIds": CONFIG_IDS,
                "tttId": TTT_HOME,
                "taskId": "",
                "canInstall": 1,
                "installed": 0,
            },
        )
        code = str(data.get("code"))
        if code in (CODE_DRAW_FAILED, CODE_SYSTEM):
            print(f"京喜 首页进入发放失败，再试一次：{data.get('msg') or code}")
            pause(2)
            data = self.call(
                "jxzy_active_drawBeanPopWindow",
                {
                    "pageId": PAGE_ID,
                    "configId": "",
                    "configIds": CONFIG_IDS,
                    "tttId": TTT_HOME,
                    "taskId": "",
                    "canInstall": 1,
                    "installed": 0,
                },
            )
            code = str(data.get("code"))
        if code == CODE_NO_TASK:
            print("京喜 首页进入：当前没有可领的豆")
            return
        if code != "0":
            print(f"京喜 首页进入：{data.get('msg') or code}")
            return
        info = ((data.get("data") or {}).get("taskInfo") or {})
        if not isinstance(info, dict):
            print("京喜 首页进入：没有奖励")
            return
        status = as_int(info.get("taskStatus"))
        beans = as_int(info.get("awardBeanNum"))
        if status == STATUS_AWARDED and beans > 0:
            self.beans += beans
            print(f"京喜 首页进入：京豆🥔 x{beans}")
            return
        if status == STATUS_PROGRESS:
            print("京喜 首页进入：任务已生成，这次没有发到账")
            return
        print(f"京喜 首页进入：任务状态 {status}")

    def do_widget(self) -> None:
        """校园浏览京喜时生成小组件任务，再按小组件入口把京豆领下来。"""
        config_id = self._pop_config(TTT_WIDGET_FROM, 0, TASK_WIDGET, "小组件")
        if not config_id:
            print("京喜 没有小组件任务")
            return
        if not self._open_widget(config_id):
            return
        self._draw_channel(TTT_WIDGET, "京喜 小组件进入")

    def _pop_config(self, ttt_id: str, installed: int, task_type: int, title: str) -> str:
        data = self.call(
            "jxzy_active_queryActive",
            {
                "activeVersion": 2,
                "configIds": CONFIG_IDS,
                "pageId": PAGE_ID,
                "tttId": ttt_id,
                "edit": 0,
                "benefitEdit": 0,
                "canInstall": 1,
                "installed": installed,
            },
        )
        code = str(data.get("code"))
        if code == "13":
            raise ApiError("未登录", code, data)
        if code != "0":
            print(f"京喜 查询{title}：{data.get('msg') or code}")
            return ""
        rows = ((data.get("data") or {}).get("popWindowConfigList") or [])
        if not isinstance(rows, list):
            return ""
        for row in rows:
            if not isinstance(row, dict) or as_int(row.get("taskType")) != task_type:
                continue
            config_id = str(row.get("configId") or "")
            if config_id:
                name = row.get("taskName") or title
                print(f"京喜 {title}：{name}")
                return config_id
        return ""

    def _open_widget(self, config_id: str) -> bool:
        data = self.call(
            "jxzy_active_getPopWindowInfo",
            {
                "activeVersion": 2,
                "configId": config_id,
                "pageId": PAGE_ID,
                "tttId": TTT_WIDGET_FROM,
                "edit": 0,
                "benefitEdit": 0,
                "callType": 0,
                "taskNext": 0,
                "canInstall": 1,
                "installed": 0,
            },
        )
        code = str(data.get("code"))
        if code != "0":
            print(f"京喜 小组件：{data.get('msg') or code}")
            return False
        info = ((data.get("data") or {}).get("taskInfo") or {})
        if not isinstance(info, dict):
            print("京喜 小组件：没有任务")
            return False
        status = as_int(info.get("taskStatus"))
        if status == STATUS_AWARDED:
            print("京喜 小组件：今天已经领过")
            return False
        if status == STATUS_PROGRESS:
            current = as_int(info.get("currentProgress"))
            total = as_int(info.get("totalProgress"))
            print(f"京喜 小组件：已生成({current}/{total})")
            return True
        print(f"京喜 小组件：任务状态 {status}")
        return False

    def _draw_channel(self, ttt_id: str, title: str) -> None:
        fields = {
            "pageId": PAGE_ID,
            "configId": "",
            "configIds": CONFIG_IDS,
            "tttId": ttt_id,
            "taskId": "",
            "canInstall": 1,
            "installed": 1,
        }
        data = self.call("jxzy_active_drawBeanPopWindow", fields)
        code = str(data.get("code"))
        if code in (CODE_DRAW_FAILED, CODE_SYSTEM):
            print(f"{title}发放失败，再试一次：{data.get('msg') or code}")
            pause(2)
            data = self.call("jxzy_active_drawBeanPopWindow", fields)
            code = str(data.get("code"))
        if code == CODE_NO_TASK:
            print(f"{title}：当前没有可领的豆")
            return
        if code != "0":
            print(f"{title}：{data.get('msg') or code}")
            return
        info = ((data.get("data") or {}).get("taskInfo") or {})
        if not isinstance(info, dict):
            print(f"{title}：没有奖励")
            return
        status = as_int(info.get("taskStatus"))
        beans = as_int(info.get("awardBeanNum"))
        if status == STATUS_AWARDED and beans > 0:
            self.beans += beans
            print(f"{title}：京豆🥔 x{beans}")
            return
        if status == STATUS_PROGRESS:
            print(f"{title}：任务已生成，这次没有发到账")
            return
        print(f"{title}：任务状态 {status}")

    def do_trial(self) -> None:
        """权益中心进试用生成首页进入，首页进入后再领京豆。"""
        bridge = None
        try:
            bridge = EdgeBridge(self.user_agent, TRIAL_BENEFIT_PAGE)
            status, assignment_id, from_floor = self._trial_task(bridge, TRIAL_BENEFIT)
            if status == TRIAL_STATUS_DONE:
                print("试用 首页进入：今天已经领过")
                return
            if not assignment_id:
                print("试用 权益中心：当前没有首页进入领豆")
                return
            if not from_floor:
                print("试用 楼层没有返回任务，用抓包里的首页进入任务")
            if status in (TRIAL_STATUS_TAKE, TRIAL_STATUS_UNQUALIFIED, ""):
                self._trial_finish(bridge, assignment_id)
            elif status == TRIAL_STATUS_WAIT_HOME:
                print("试用 权益中心：已生成首页进入领豆")
            try:
                bridge.goto(TRIAL_HOME_PAGE, TRIAL_ACTIVITY)
            except H5stError as exc:
                print(f"试用 打开首页入口：{exc}")
            self._trial_claim(bridge, assignment_id)
        except HotSkip:
            raise
        except (ApiError, H5stError) as exc:
            print(f"试用：{exc}")
        finally:
            if bridge is not None:
                bridge.close()

    def _trial_task(self, bridge: EdgeBridge, channel: str) -> Tuple[str, str, bool]:
        data = self._trial_call(
            bridge,
            "qryH5BabelFloors",
            {
                "activityId": TRIAL_ACTIVITY,
                "pageId": TRIAL_PAGE_ID,
                "siteClient": "m",
                "siteClientVersion": "",
                "queryFloorsParam": {
                    "floorParams": {TRIAL_FLOOR: {"babelChannel": channel}},
                    "type": "2",
                },
            },
        )
        if data is None:
            return "", TRIAL_ASSIGNMENT, False
        code = str(data.get("code"))
        if code not in ("0", "200"):
            print(f"试用 查询任务：{data.get('msg') or data.get('message') or code}")
            return "", TRIAL_ASSIGNMENT, False
        result = _trial_floor_result(data)
        if not result:
            return "", TRIAL_ASSIGNMENT, False
        ext = result.get("extMap") or {}
        if not isinstance(ext, dict):
            ext = {}
        status = str(ext.get("buttonStatus") if ext.get("buttonStatus") is not None else "")
        guide = str(ext.get("guideTaskId") or "")
        tasks = ((result.get("taskInfo") or {}).get("taskList") or [])
        assignment_id = ""
        if isinstance(tasks, list):
            assignment_id = _trial_assignment_id(tasks, guide)
        if not assignment_id:
            return status, "", True
        return status, assignment_id, True

    def _trial_finish(self, bridge: EdgeBridge, assignment_id: str) -> None:
        data = self._trial_call(bridge, "common_do_task", _trial_body(assignment_id, TRIAL_BENEFIT, False))
        if data is None:
            return
        if not _trial_ok(data, "试用 权益中心"):
            return
        beans, assignment = _trial_gain(data)
        if beans > 0:
            self.beans += beans
            print(f"试用 权益中心：京豆🥔 x{beans}")
            return
        info = assignment.get("assignmentInfo") or {}
        if not isinstance(info, dict):
            info = {}
        if as_int(info.get("canAddReceiveTimes")) > 0 or as_int(info.get("completionCnt")) > 0:
            print("试用 权益中心：已生成首页进入领豆")
            return
        print("试用 权益中心：已完成")

    def _trial_claim(self, bridge: EdgeBridge, assignment_id: str) -> None:
        data = self._trial_call(bridge, "common_do_task", _trial_body(assignment_id, TRIAL_HOME, True))
        if data is None:
            return
        if not _trial_ok(data, "试用 首页进入"):
            return
        beans, _assignment = _trial_gain(data)
        if beans > 0:
            self.beans += beans
            print(f"试用 首页进入：京豆🥔 x{beans}")
            return
        print("试用 首页进入：当前没有可领的豆")

    def _trial_call(
        self,
        bridge: EdgeBridge,
        function_id: str,
        body: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        version = (self.profile.client_version or "16.1.50").strip() or "16.1.50"

        def send(_attempt: int):
            t = str(int(time.time() * 1000))
            body_text = compact(body)
            h5st = bridge.sign(function_id, body_text, TRIAL_H5ST_APPID, TRIAL_FORM_APPID, "apple", version, t)
            form = {
                "body": body_text,
                "h5st": h5st,
                "x-api-eid-token": self.eid_token,
            }
            query = urlencode(
                {
                    "area": TRIAL_AREA,
                    "clientVersion": version,
                    "client": "apple",
                    "loginType": "2",
                    "t": t,
                    "appid": TRIAL_FORM_APPID,
                    "xAPIClientLanguage": "zh_CN",
                    "functionId": function_id,
                }
            )
            return page_send(bridge, TRIAL_API + "?" + query, form, self.cookie)

        exhausted = f"{function_id} 重试 {self.retries} 次后仍失败: "
        try:
            return request_json(function_id, send, self.retries, network_retry=False)
        except ApiError as exc:
            # 重试用完只打印，试用之后的排行榜照常做。
            if exc.code is None and str(exc).startswith(exhausted):
                print(f"试用 {exc}")
                return None
            raise

    def do_rank(self) -> None:
        """权益中心领任务，首页进入完成，再手动领奖。"""
        base = {
            "encryptAssignmentId": RANK_ASSIGNMENT,
            "itemId": RANK_ITEM,
        }
        benefit = RANK_PAGE + "?queryType=1"
        home = RANK_PAGE + "?babelChannel=ttt1&queryType=1"
        received = self._rank_call(
            {
                **base,
                "jumpUrl": RANK_JUMP,
                "actionType": "1",
                "rewardType": "1",
            },
            benefit,
        )
        code = str((received or {}).get("code") or "")
        if code == "1":
            print("排行榜 权益中心：已生成首页进入领豆")
        elif code == "107":
            print("排行榜 权益中心：未领取任务")
        elif received is None:
            return
        else:
            print(f"排行榜 权益中心：{(received or {}).get('msg') or code or '没有返回'}")
        pause(REQUEST_GAP_SECONDS)
        finished = self._rank_call(
            {
                **base,
                "actionType": "0",
                "jumpUrl": RANK_JUMP,
                "rewardType": "1",
            },
            home,
        )
        finish_code = str((finished or {}).get("code") or "")
        if finish_code == "0":
            print("排行榜 首页进入：已完成")
        elif finish_code == "107":
            print("排行榜 首页进入：任务还没领到")
        elif finished is not None:
            print(f"排行榜 首页进入：{(finished or {}).get('msg') or finish_code or '没有返回'}")
        pause(REQUEST_GAP_SECONDS)
        claimed = self._rank_call(
            {
                **base,
                "canReceiveTimes": 1,
                "rewardType": "1",
            },
            home,
        )
        if not isinstance(claimed, dict):
            return
        info = claimed.get("doTaskInfo") or {}
        beans = as_int(info.get("rewardValue") if isinstance(info, dict) else 0)
        if str(claimed.get("code")) == "0" and beans > 0:
            self.beans += beans
            print(f"排行榜 领取奖励：京豆🥔 x{beans}")
            return
        print(f"排行榜 领取奖励：{claimed.get('msg') or '没有可领的豆'}")

    def _rank_call(self, body: Dict[str, Any], referer: str) -> Optional[Dict[str, Any]]:
        try:
            resp = pool.post(
                RANK_API,
                data={
                    "appid": "newrank_action",
                    "functionId": "doRankChannelTask",
                    "body": compact(body),
                },
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "*/*",
                    "Origin": "https://pro.m.jd.com",
                    "Referer": referer,
                    "User-Agent": self.user_agent,
                    "Cookie": self.cookie,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            print(f"排行榜 请求失败：{exc}")
            return None
        if resp.status_code != 200:
            print(f"排行榜 HTTP {resp.status_code}")
            return None
        try:
            data = resp.json()
        except ValueError:
            print("排行榜 响应不是 JSON")
            return None
        if not isinstance(data, dict):
            print("排行榜 响应格式异常")
            return None
        if str(data.get("code")) not in ("0", "200"):
            print(f"排行榜：{data.get('message') or data.get('msg') or data.get('code')}")
            return None
        result = data.get("result")
        if not isinstance(result, dict):
            print("排行榜：没有结果")
            return None
        return result

def _trial_body(assignment_id: str, channel: str, receive: bool) -> Dict[str, Any]:
    ext: Dict[str, Any] = {"queryReceiveTimes": 1}
    if receive:
        ext["doReceiveRewards"] = 1
    return {
        "channelId": TRIAL_CHANNEL,
        "itemId": TRIAL_ITEM,
        "assignmentId": assignment_id,
        "actionType": "0",
        "ext": ext,
        "extMap": {"sceneType": 1, "babelChannel": channel},
    }

def _trial_floor_result(data: Dict[str, Any]) -> Dict[str, Any]:
    floors = data.get("floorResponse") or {}
    if not isinstance(floors, dict):
        return {}
    floor = floors.get(TRIAL_FLOOR) or {}
    if not isinstance(floor, dict):
        return {}
    provider = floor.get("providerData") or {}
    if not isinstance(provider, dict):
        return {}
    payload = provider.get("data") or {}
    if not isinstance(payload, dict):
        return {}
    reward = payload.get("taskReward") or {}
    if not isinstance(reward, dict):
        return {}
    inner = reward.get("data") or {}
    if not isinstance(inner, dict):
        return {}
    result = inner.get("result")
    if not isinstance(result, dict):
        return {}
    return result

def _trial_assignment_id(tasks: List[Any], guide: str) -> str:
    """首页进入任务是楼层里除引导任务以外、奖励名为京豆的那条。"""
    fallback = ""
    for task in tasks:
        if not isinstance(task, dict):
            continue
        assignment_id = str(task.get("encryptAssignmentId") or "")
        if not assignment_id or assignment_id == guide:
            continue
        rewards = task.get("rewards") or []
        named = False
        if isinstance(rewards, list):
            named = any(
                isinstance(row, dict) and row.get("rewardName") == BEAN
                for row in rewards
            )
        if named:
            return assignment_id
        fallback = fallback or assignment_id
    return fallback

def _trial_ok(data: Dict[str, Any], label: str) -> bool:
    code = str(data.get("code"))
    if code not in ("0", "200"):
        print(f"{label}：{data.get('msg') or data.get('message') or code}")
        return False
    inner = data.get("data")
    if not isinstance(inner, dict):
        return True
    biz = inner.get("bizCode")
    if biz not in (0, "0", None):
        print(f"{label}：{inner.get('bizMsg') or inner.get('message') or biz}")
        return False
    result = inner.get("result")
    if not isinstance(result, dict):
        return True
    assignment = result.get("assignmentResult")
    if not isinstance(assignment, dict):
        return True
    sub = assignment.get("subCode")
    if sub is not None and str(sub) not in ("0", "1"):
        print(f"{label}：{assignment.get('msg') or sub}")
        return False
    return True

def _trial_gain(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    result = ((data.get("data") or {}).get("result") or {})
    if not isinstance(result, dict):
        return 0, {}
    assignment = result.get("assignmentResult") or {}
    if not isinstance(assignment, dict):
        return 0, {}
    return bean_total(success_rewards(assignment)), assignment

def main() -> None:
    run_main(
        lambda cookie: JingxiBeanClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice="京喜从权益中心退出后，再从首页进入领豆。排行榜和试用从权益中心进入后，再从首页进入领豆。",
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
