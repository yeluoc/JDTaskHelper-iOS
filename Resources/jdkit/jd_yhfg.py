# -*- coding: utf-8 -*-
'''
new Env('月黑风高');
8 21 * * * jd_yhfg.py
版本：20261120
'''
"""
月黑风高：签到、做浏览任务，再用抽奖次数开月光宝盒。

数据来自 Fiddler 抓包 月黑风高.har、月黑风高小组件.har（2026-11-20）。
页面 https://pro.m.jd.com/mall/active/3MwGoRXcgfa3yFYKujMC2AsjmB3h/index.html
babelChannel=ttt1。接口发到 api.m.jd.com/client.action，appid=SecKillChannel，
channelCode=moonless，h5st appId=8b3f7。

1. 任务列表  interact_executor  sceneCode=moonlight_box_task_list
2. 首页      interact_executor  sceneCode=moonlight_box_home
   连签在首页，lotteryChances 是抽奖次数。
3. 做任务    interact_executor  sceneCode=moonlight_box_do_task
   首页访问 assignmentType=10325，itemId 用 ext.materialId。
   小组件任务号在列表 extMap 的 yhfgDesktopTaskId。月黑风高小组件.har 先打开
   4N17ZoK9…（appId=178049308150001、appType=4），再进 babelChannel=ttt159 的会场，
   回到活动页后 itemId 固定是 1、actionType=0。
   浏览 assignmentType=1：waitDuration 为 0 时直接完成。
   outerTaskType 是 7、8、9 或 waitDuration 大于 0 时先领取再等，见 utils/task_interact.py。
   倒计时领取带 jumpUrl，会场 outerTaskType=9 填链接，其余填 itemId。
   逛品牌店 extraType=browseShop，会场列表在 browseShop。
   「当前参与人数较多」按火爆重试。
4. 抽奖      interact_executor  sceneCode=moonlight_box_draw
   这次抓包第一次抽奖带着签到结果。奖池 umc 接口空的也扣次数。

预约商品、邀请助力不做。跳小程序的浏览这次抓包只交任务，不打开小程序。
这次抓包的京豆名字是「秒杀京豆」「京豆*1」「主访京豆」，带「京豆」的计入。抽奖次数另打印。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE。
"""

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from account_common import run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError, page_send, request_json
from task_common import (
    BEAN,
    TYPE_BROWSE,
    TYPE_SIGN,
    as_int,
    assignment_of,
    biz_of,
    compact,
    ensure_ok,
    money_text,
    plain_eid,
    shopping_items,
    success_rewards,
    task_done,
    titled,
)
from task_interact import (
    ACTION_DO,
    ACTION_RECEIVE,
    InteractClient,
    ShoppingBrowse,
    busy_check,
    find_task,
)

API = "https://api.m.jd.com/client.action"
PAGE_ID = "3MwGoRXcgfa3yFYKujMC2AsjmB3h"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html?babelChannel=ttt1"
WIDGET_ID = "4N17ZoK9bQ1KgeBV5shB8whUi8hy"
WIDGET_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + WIDGET_ID
    + "/index.html?appId=178049308150001&migrateToMall=1&appType=4"
)
CHANNEL_ID = "288wUsJsGP2YXwnBaVekVkj3PKRB"
CHANNEL_PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + CHANNEL_ID
    + "/index.html?babelChannel=ttt159&has_native=0&jwebprog=0&hybrid_err_view=1&transparent=1"
)

APPID = "SecKillChannel"
CHANNEL_CODE = "moonless"
H5ST_APP = "8b3f7"
AREA = "12_978_4459_36521"
LAT = "31.731216"
LNG = "119.937362"
SIGNED_TODAY = 2
TYPE_VISIT = 10325
TYPE_PLAIN = 0
OUTER_CONFERENCE = 9
MAX_DRAW = 30
BIZ_BUSY = (-106, -205, -300)
GLOBAL_FORM = {
    "xAPIRegion": "CN",
    "xAPIClientLanguage": "zh_CN",
    "xAPIClientMode": "0",
    "xAPITz": "Asia/Shanghai",
    "xAPICurrency": "CNY",
}


def bean_gain(rows: List[Dict[str, Any]]) -> int:
    total = 0
    for row in rows:
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if name == BEAN or name.endswith(BEAN) or name.startswith(BEAN):
            total += as_int(row.get("quantity"))
    return total


def chance_gain(rows: List[Dict[str, Any]]) -> int:
    total = 0
    for row in rows:
        name = str(row.get("rewardName") or row.get("prizeName") or "")
        if "抽奖机会" in name or (as_int(row.get("rewardType")) == 1 and BEAN not in name):
            total += as_int(row.get("quantity"))
    return total


def busy_of(data: Dict[str, Any]) -> Tuple[int, str]:
    code, message = biz_of(data)
    text = str(assignment_of(data).get("msg") or message or "")
    if "参与人数较多" in text:
        return -300, text
    return code, text or message


def with_shops(task: Dict[str, Any]) -> Dict[str, Any]:
    if shopping_items(task):
        return task
    shops = (task.get("ext") or {}).get("browseShop") or []
    if not isinstance(shops, list) or not shops:
        return task
    copied = dict(task)
    ext = dict(task.get("ext") or {})
    ext["shoppingActivity"] = shops
    copied["ext"] = ext
    return copied


class MoonlessClient(InteractClient, ShoppingBrowse):
    page = PAGE
    headless = "接口会被判定为 405"

    def call(self, body: Dict[str, Any], scene: str, locate: bool = False) -> Dict[str, Any]:
        body_text = compact(body)
        client_version = self.profile.client_version
        lng = str(getattr(self, "longitude", "") or LNG)
        lat = str(getattr(self, "latitude", "") or LAT)

        def send(_attempt: int):
            bridge = self.bridge()
            form = {
                "functionId": "interact_executor",
                "appid": APPID,
                "body": body_text,
                "channelCode": CHANNEL_CODE,
                "sceneCode": scene,
                "uuid": self.uuid,
                "client": self.client,
                "clientVersion": client_version,
                "loginType": "2",
                "d_model": self.profile.d_model,
                "osVersion": self.profile.os_version,
                "eid": plain_eid(self.eid_token),
                "area": AREA,
            }
            form.update(GLOBAL_FORM)
            if locate:
                form.update(
                    {
                        "d_brand": self.profile.d_brand,
                        "model": self.profile.d_model,
                        "mainChannel": "",
                        "gps_area": AREA,
                        "geoLng": lng,
                        "geoLat": lat,
                        "lng": lng,
                        "lat": lat,
                    }
                )
            form["h5st"] = bridge.sign(
                "interact_executor", body_text, H5ST_APP, APPID, self.client, client_version
            )
            form["x-api-eid-token"] = self.eid_token
            return page_send(bridge, API + "?" + urlencode({"functionId": "interact_executor"}), form, self.cookie)

        return request_json(
            "interact_executor",
            send,
            self.retries,
            check=busy_check(BIZ_BUSY, self.retries, busy_of),
        )

    def task_list(self) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        data = self.call({"channel": "0", "queryReceiveTimes": 1}, "moonlight_box_task_list", True)
        ensure_ok(data, "查询任务")
        code, message = biz_of(data)
        if code != 0:
            raise ApiError(f"查询任务失败: {message or code}", code, data)
        result = ((data.get("data") or {}).get("result") or {})
        if not isinstance(result, dict):
            return [], {}
        rows = ((result.get("taskInfo") or {}).get("taskList")) or []
        tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        ext = result.get("extMap") if isinstance(result.get("extMap"), dict) else {}
        return tasks, ext

    def home(self) -> Tuple[int, List[Dict[str, Any]]]:
        data = self.call({}, "moonlight_box_home")
        ensure_ok(data, "查询首页")
        result = ((data.get("data") or {}).get("result") or {})
        if not isinstance(result, dict):
            return 0, []
        rows = ((result.get("taskInfo") or {}).get("taskList")) or []
        tasks = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
        return as_int(result.get("lotteryChances")), tasks

    def do_task(self, assignment_id: str, item_id: str, action: int, jump_url: str = "") -> Dict[str, Any]:
        body: Dict[str, Any] = {"itemId": item_id, "assignmentId": assignment_id, "actionType": action}
        if jump_url:
            body["jumpUrl"] = jump_url
        data = self.call(body, "moonlight_box_do_task", True)
        ensure_ok(data, "做任务")
        return data

    def report(self, title: str, result: Dict[str, Any]) -> None:
        rows = success_rewards(result)
        beans = bean_gain(rows)
        chances = chance_gain(rows)
        if beans:
            self.gain(title, beans)
        if chances:
            print(f"{title}：抽奖次数 x{chances}")
        if not beans and not chances:
            print(f"{title}：已完成")

    def browse_do(self, assignment_id: str, item: Dict[str, Any], action: int, outer: int) -> Dict[str, Any]:
        item_id = str(item.get("itemId") or "")
        jump_url = str(item.get("url") or "")
        if action == ACTION_RECEIVE:
            target = jump_url if outer == OUTER_CONFERENCE else item_id
            return self.do_task(assignment_id, item_id, action, target)
        return self.do_task(assignment_id, item_id, action, jump_url)

    def refetch(self, assignment_id: str) -> Optional[Dict[str, Any]]:
        tasks, _ext = self.task_list()
        return find_task(tasks, assignment_id)

    def widget_task(self, tasks: List[Dict[str, Any]], ext: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        found = find_task(tasks, str(ext.get("yhfgDesktopTaskId") or ""))
        if found is not None:
            return found
        for task in tasks:
            name = str(task.get("assignmentName") or "")
            if as_int(task.get("assignmentType")) == TYPE_PLAIN and "小组件" in name:
                return task
        return None

    def widget(self, tasks: List[Dict[str, Any]], ext: Dict[str, Any]) -> None:
        task = self.widget_task(tasks, ext)
        if task is None:
            return
        title = titled("添加", str(task.get("assignmentName") or "小组件"))
        if task_done(task):
            print(f"{title}：已完成")
            return
        if task.get("canParticipation") is False or as_int(task.get("timeStatus"), 1) != 1:
            print(f"{title}：现在不能做")
            return
        bridge = self.bridge()
        bridge.goto(WIDGET_PAGE, WIDGET_ID)
        bridge.goto(CHANNEL_PAGE, CHANNEL_ID)
        bridge.goto(PAGE, PAGE_ID)
        self.finish(title, self.do_task(str(task.get("encryptAssignmentId") or ""), "1", ACTION_DO))

    def visit(self, tasks: List[Dict[str, Any]]) -> None:
        for task in tasks:
            if as_int(task.get("assignmentType")) != TYPE_VISIT:
                continue
            name = str(task.get("assignmentName") or "首页访问").strip()
            if task_done(task):
                print(f"{name}：已完成")
                continue
            material = str((task.get("ext") or {}).get("materialId") or "")
            if not material:
                print(f"{name}：缺少 materialId，跳过")
                continue
            self.finish(name, self.do_task(str(task.get("encryptAssignmentId") or ""), material, ACTION_DO))

    def sign(self, tasks: List[Dict[str, Any]]) -> None:
        for task in tasks:
            if as_int(task.get("assignmentType")) != TYPE_SIGN:
                continue
            title = titled("签到", str(task.get("assignmentName") or ""))
            ext = task.get("ext") or {}
            info = ext.get("sign1") or ext.get("sign") or {}
            if task.get("completionFlag") or as_int(info.get("status")) == SIGNED_TODAY:
                print(f"{title}：已完成")
                continue
            item_id = str(info.get("itemId") or "1")
            self.finish(title, self.do_task(str(task.get("encryptAssignmentId") or ""), item_id, ACTION_DO))

    def draw(self) -> None:
        chances, _tasks = self.home()
        print(f"抽奖次数：{chances}")
        for _ in range(MAX_DRAW):
            if chances <= 0:
                return
            data = self.call({}, "moonlight_box_draw")
            ensure_ok(data, "抽奖")
            code, text = biz_of(data)
            result = assignment_of(data)
            if code != 0:
                print(f"抽奖：{text or code}")
                return
            sign = (((data.get("data") or {}).get("result") or {}).get("signResult"))
            if isinstance(sign, dict) and str(sign.get("subCode") or "") == "0":
                self.report(titled("签到", "连签"), sign)
            rows = success_rewards(result)
            if bean_gain(rows) or chance_gain(rows):
                self.report("抽奖", result)
            else:
                fails = (result.get("rewardsInfo") or {}).get("failRewards") or []
                msg = fails[0].get("msg") if fails and isinstance(fails[0], dict) else ""
                print(f"抽奖：{msg or '已完成'}")
            left, _tasks = self.home()
            if left >= chances:
                print("抽奖：次数没有减少，停止")
                return
            chances = left
        print(f"抽奖次数：{chances}")

    def run(self) -> None:
        try:
            _chances, home_tasks = self.home()
            self.sign(home_tasks)
            tasks, ext = self.task_list()
            if not tasks:
                print("月黑风高：任务列表是空的")
            else:
                self.visit(tasks)
                self.widget(tasks, ext)
                for task in tasks:
                    if as_int(task.get("assignmentType")) == TYPE_BROWSE:
                        self.browse(with_shops(task))
                widget_id = str((self.widget_task(tasks, ext) or {}).get("encryptAssignmentId") or "")
                skipped = sum(
                    1
                    for task in tasks
                    if as_int(task.get("assignmentType")) not in (TYPE_BROWSE, TYPE_VISIT, TYPE_SIGN)
                    and str(task.get("encryptAssignmentId") or "") != widget_id
                    and not task_done(task)
                )
                if skipped:
                    print(f"其余 {skipped} 个任务要预约或助力，不做")
            self.draw()
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.red_packets:
                print(f"账号收益：红包🧧 x{money_text(self.red_packets)}")
        finally:
            save_script_earnings(self.cookie, self.beans, self.red_packets)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: MoonlessClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
