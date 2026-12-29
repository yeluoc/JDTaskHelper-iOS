# -*- coding: utf-8 -*-
'''
new Env('守护豆田');
12 8,11,14,17,20 * * * jd_shdt.py
版本：20261113
'''
"""
守护豆田：种豆得豆页面里的活动。偷别人的收获值、偷够次数开宝箱、看广告补保护罩，最后回种豆首页把气泡收掉。

数据来自 Fiddler 抓包 种豆得豆守护豆田.har（2026-11-12）。业务请求都在 api.m.jd.com，页面就是种豆得豆的页面。

1. 首页    lbsHome         POST /api?functionId  appid=activities_platform  h5st appId=f3a26
2. 偷取    lbsSeek         POST /api?functionId  appid=activities_platform  h5st appId=28c7d
3. 开宝箱  lbsFlyLottery   POST /api?functionId  appid=activities_platform  h5st appId=475a2
4. 刷新    lbsBaseRefresh  POST /api?functionId  appid=activities_platform  h5st appId=a5e47
5. 保护罩  apStartTaskTime、apDoLimitTimeTask                               见 utils/task_ap.py
6. 收取    plantBeanIndex、plantBeanBubbleInfo、cultureBean                 见 utils/task_plant.py

lbsHome、lbsSeek、lbsBaseRefresh 的 body 带 area 和经纬度，表单 ext 里再带一遍 realArea 和经纬度。
定位用账号缓存里的 area、longitude、latitude，解析 curl 或 HAR 时从 Referer 或请求体 fullUrl 的 tttparams 取来。
缺任何一个就跳过该账号，不拿别的位置顶上。
偷取只找雷达里 type 为 4 的人，剩余次数是 currentSeekTreasureTimes。偷完一个，返回的 nextRadarElement 顶替它的位置，
下一次请求把整份雷达列表带回去。seekAwardInfo.prizeNum 是偷到的收获值，awardVO 是顺带的奖品，只有京豆计入。
偷够次数后 flyExplore.exploreStatus 变成 1，这时 lbsFlyLottery 开宝箱。
保护罩任务是 BROWSE_RTB，taskId 固定 -9999，看 10 秒加 1 小时。剩余时间 protectCoverCountDown 是毫秒。
不足 3 小时就按差多少小时看几次，差不到 5 分钟不看。每看完一次刷新，广告地址每次都换。
进过活动后，偷到和守住的收获值在种豆首页变成气泡「豆田采摘收获值」，用 cultureBean 收。
收获值只累计 cultureBean 收进成长值的气泡数量，偷取时返回的数量只打印。
首页上带倒计时的宝箱 treasureBoxInfo 抓包里没有出现领取请求，脚本不处理。
签名和请求都从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

from typing import Any, Dict, List, Optional

from account_common import current_profile, pause, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, H5stError
from task_common import as_int, titled
from task_plant import PlantClient, harvest_line
import task_ap

LINK_ID = "kiK62lVfcOSKx_LFXaZ2NQ"
LOCATION_FIELDS = ("area", "longitude", "latitude")

LBS_APPID = {
    "lbsHome": "f3a26",
    "lbsSeek": "28c7d",
    "lbsFlyLottery": "475a2",
    "lbsBaseRefresh": "a5e47",
}
# 这三个接口的表单 ext 里要带定位。
LOCATED = ("lbsHome", "lbsSeek", "lbsBaseRefresh")

RADAR_USER = 4
RADAR_KEYS = ("type", "encryptId", "nickName", "header", "userType")
EXPLORE_READY = 1
TASK_PROTECT = "BROWSE_RTB"
BEAN_NAME = "京豆"

HOUR_MS = 3600 * 1000
PROTECT_TARGET_MS = 3 * HOUR_MS
# 看完三次会比 3 小时少几十秒，这点差距不再补一小时。
PROTECT_SLACK_MS = 5 * 60 * 1000
BROWSE_WAIT_SECONDS = 5
SEEK_PAUSE_SECONDS = 3


def missing_location(profile: Any) -> List[str]:
    return [name for name in LOCATION_FIELDS if not str(getattr(profile, name, "") or "").strip()]


def radar_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {key: row.get(key) for key in RADAR_KEYS}


def bean_amount(award: Any) -> int:
    if isinstance(award, dict) and str(award.get("prizeConfigName") or "") == BEAN_NAME:
        return as_int(award.get("amount"))
    return 0


def ads_needed(left_ms: int) -> int:
    short = PROTECT_TARGET_MS - left_ms - PROTECT_SLACK_MS
    return max(0, -(-short // HOUR_MS))


def span(ms: int) -> str:
    minutes = max(0, ms) // 60000
    return f"{minutes // 60}小时{minutes % 60}分"


def protect_task(state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for task in state.get("taskList") or []:
        if isinstance(task, dict) and str(task.get("taskType") or "") == TASK_PROTECT:
            return task
    return None


def ad_item(task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """抓包里看的都是带地址的广告，只有商品编号的没有样本。"""
    for item in task.get("taskItemList") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("itemId") or "")
        if url.startswith("http") and (item.get("pipeExt") or {}).get("itemId"):
            return item
    return None


class GuardFieldClient(PlantClient):
    FORM_APPID = {**task_ap.FORM_APPID, **{name: "activities_platform" for name in LBS_APPID}}
    H5ST_APPID = {**task_ap.H5ST_APPID, **LBS_APPID}

    def __init__(self, cookie: str, retries: int = 3):
        super().__init__(cookie, retries)
        self.longitude = ""
        self.latitude = ""
        self.area = ""

    def locate(self) -> None:
        profile = self.profile
        missing = missing_location(profile)
        if missing:
            raise ValueError(f"缺少 {'、'.join(missing)}")
        self.area = profile.area
        self.longitude = profile.longitude
        self.latitude = profile.latitude
        print(f"定位：{self.longitude},{self.latitude}")

    def located(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return {**body, "area": self.area, "longitude": self.longitude, "latitude": self.latitude}

    def ext_extra(self, function_id: str) -> Optional[Dict[str, Any]]:
        if function_id not in LOCATED:
            return None
        return {"realArea": self.area, "longitude": self.longitude, "latitude": self.latitude}

    def lbs(self, function_id: str, body: Dict[str, Any], action: str) -> Dict[str, Any]:
        data = self.call(function_id, body)
        task_ap.ensure_ok(data, action)
        return data.get("data") or {}

    def home(self) -> Dict[str, Any]:
        return self.lbs("lbsHome", self.located({"envType": 1, "linkId": LINK_ID}), "进入守护豆田")

    def refresh(self) -> Dict[str, Any]:
        return self.lbs("lbsBaseRefresh", self.located({"envType": 1, "linkId": LINK_ID}), "刷新守护豆田")

    def steal(self, home: Dict[str, Any]) -> Dict[str, Any]:
        """把剩余次数偷完，返回最后的 flyExplore。"""
        radar: List[Dict[str, Any]] = [
            radar_row(row) for row in home.get("radarShowList") or [] if isinstance(row, dict)
        ]
        times = as_int(home.get("currentSeekTreasureTimes"))
        fly = home.get("flyExplore") or {}
        while times > 0:
            index = next((i for i, row in enumerate(radar) if row.get("type") == RADAR_USER), -1)
            if index < 0:
                print("偷取：附近没有可偷的人")
                break
            target = radar[index]
            title = titled("偷取", str(target.get("nickName") or "附近的人"))
            body = {
                **self.located({"envType": 1, "linkId": LINK_ID}),
                "seekType": RADAR_USER,
                "encryptId": target.get("encryptId"),
                "radarShowList": radar,
            }
            try:
                data = self.lbs("lbsSeek", body, "偷取")
            except ApiError as exc:
                print(f"{title}：{exc}")
                break
            award = data.get("seekAwardInfo") or {}
            print(harvest_line(title, as_int(award.get("prizeNum"))))
            beans = bean_amount(award.get("awardVO"))
            if beans:
                self.beans += beans
                print(f"{title}：京豆🥔 x{beans}")
            following = data.get("nextRadarElement")
            if isinstance(following, dict) and following.get("encryptId"):
                radar[index] = radar_row(following)
            else:
                radar.pop(index)
            # 接口不回剩余次数时按偷掉一次算，免得一直转。
            left = data.get("currentSeekTreasureTimes")
            times = as_int(left) if left is not None else times - 1
            fly = data.get("flyExplore") or fly
            pause(SEEK_PAUSE_SECONDS)
        return fly

    def open_box(self, fly: Dict[str, Any]) -> None:
        if as_int(fly.get("exploreStatus")) != EXPLORE_READY:
            need = fly.get("nextExploreNeedCapture")
            if need:
                print(f"开启 宝箱：还差 {need} 次偷取")
            return
        try:
            data = self.lbs("lbsFlyLottery", {"envType": 1, "linkId": LINK_ID}, "开宝箱")
        except ApiError as exc:
            print(f"开启 宝箱：{exc}")
            return
        award = data.get("awardInfo") or {}
        beans = bean_amount(award)
        self.beans += beans
        if beans:
            print(f"开启 宝箱：京豆🥔 x{beans}")
        else:
            print(f"开启 宝箱：{award.get('prizeConfigName') or '已完成'}")

    def watch_ad(self, task: Dict[str, Any], item: Dict[str, Any]) -> None:
        body = {
            "linkId": LINK_ID,
            "taskId": task.get("id"),
            "itemType": str(item.get("itemType") or ""),
            "itemId": str(item.get("itemId")),
            "channel": task_ap.CHANNEL,
            "pipeExt": {
                **(task.get("pipeExt") or {}),
                "itemId": str((item.get("pipeExt") or {}).get("itemId")),
            },
        }
        task_ap.start_task(self.call, body)
        wait = max(as_int(task.get("timeLimitPeriod")), BROWSE_WAIT_SECONDS) + 1
        task_ap.finish_task(self.call, LINK_ID, wait, BROWSE_WAIT_SECONDS)

    def protect(self) -> None:
        state = self.refresh()
        left = as_int(state.get("protectCoverCountDown"))
        for _ in range(ads_needed(left)):
            task = protect_task(state)
            if task is None:
                print("浏览 保护罩：没有保护罩任务")
                break
            name = str(task.get("taskShowTitle") or "保护罩")
            done = as_int(task.get("taskDoTimes"))
            limit = as_int(task.get("taskLimitTimes"))
            title = f"浏览 {name}({done + 1}/{limit})"
            if task.get("taskFinished") or (limit and done >= limit):
                print(f"浏览 {name}({done}/{limit})：今天的次数用完了")
                break
            item = ad_item(task)
            if item is None:
                print(f"{title}：没有可看的广告")
                break
            try:
                self.watch_ad(task, item)
            except ApiError as exc:
                print(f"{title}：{exc}")
                break
            print(f"{title}：已完成")
            state = self.refresh()
            left = as_int(state.get("protectCoverCountDown"))
        print(f"保护罩：剩余 {span(left)}")

    def run(self) -> None:
        try:
            self.locate()
            home = self.home()
            fly = self.steal(home)
            self.open_box(fly)
            self.protect()
            current = self.current_round()
            growth = self.collect(str(current.get("roundId") or ""))
            print(f"成长值：{growth or current.get('growth') or 0}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            print(f"账号收益：收获值🟢 x{self.harvest}")
            save_script_earnings(self.cookie, self.beans, harvest=self.harvest)
            self.close()


def start(cookie: str) -> None:
    profile = current_profile()
    missing = missing_location(profile)
    if missing:
        print(f"账号 {profile.pt_pin} 缺少 {'、'.join(missing)}，跳过")
        return
    GuardFieldClient(cookie).run()


def main() -> None:
    run_main(
        start,
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
