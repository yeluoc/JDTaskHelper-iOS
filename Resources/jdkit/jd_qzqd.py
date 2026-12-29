# -*- coding: utf-8 -*-
'''
new Env('圈子签到');
53 15 * * * jd_qzqd.py
版本：20261115
'''
"""
圈子普通签到领京豆。

数据来自 Fiddler 抓包 圈子签到.har（2026-10-31）。
页面 https://comment.m.jd.com/circle/home
先查圈子首页，appJobs 里 taskType=5 才是签到。没有这项就跳过。
签到是 subject_app_bff_getTaskRewardPanel，body 为 bizId、taskId、ticket=-99。
这次抓包签到成功是 2 个京豆。名额领完会返回「您来晚啦」，不重试。

1. 圈子首页  subject_app_bff_queryCircleMainInfo   h5st appId=ad41d
2. 签到      subject_app_bff_getTaskRewardPanel    h5st appId=bb1d9

接口和表单见 utils/task_babel.py。
圈子写在 CIRCLES，一行一个 id。新圈子按同样格式往下加，没有签到任务的会跳过。
签名和请求都从圈子页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：JD_COOKIE、JD_UA、JD_UUID。
"""

from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_babel import HEADLESS_403, CircleSign

PAGE = "https://comment.m.jd.com/circle/home?id=13845572&source=8"

# 这次抓包打开过的圈子。写圈子 id。新圈子加一行，能签到的会自动签。
CIRCLES = [
    "11712792",
    "13453379",
    "13513335",
    "13845536",
    "13845572",
    "14593616",
    "14683632",
    "14833541",
    "14863704",
    "14893677",
    "14923626",
    "14923365",
    "14984016",
    "15043700",
    "15073803",
]


class CircleSignClient(CircleSign):
    def __init__(self, cookie: str, user_agent: str = "", timeout: float = 15, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge = EdgeBridge(self.user_agent, PAGE, headless=HEADLESS_403)

    def close(self) -> None:
        self._bridge.close()

    def run(self) -> None:
        try:
            seen = set()
            for raw in CIRCLES:
                circle_id = str(raw or "").strip()
                if not circle_id.isdigit() or circle_id in seen:
                    continue
                seen.add(circle_id)
                self.sign_one(circle_id)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def sign_one(self, circle_id: str) -> None:
        info = self.circle_home(
            self._bridge,
            circle_id,
            {
                "circleId": circle_id,
                "source": "8",
                "needCrossCircle": 1,
                "encAssignId": "",
                "latitude": "",
                "longitude": "",
            },
        )
        if info is None:
            return
        title = str(info.get("title") or circle_id)
        self.sign_circle_jobs(self._bridge, circle_id, title, info)


def main() -> None:
    run_main(
        lambda cookie: CircleSignClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
