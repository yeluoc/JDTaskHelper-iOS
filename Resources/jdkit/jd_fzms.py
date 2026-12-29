# -*- coding: utf-8 -*-
'''
new Env('服装美饰');
30 0 * * * jd_fzms.py
版本：20261213
'''
"""
服装美饰签到和浏览领豆。

数据来自 Fiddler 抓包 服装美饰.har（2026-12-13）。
页面 https://pro.m.jd.com/mall/active/3i11dVqMyKjD3RdMkj5DsLy4aCur/index.html
babelChannel=ttt208。浏览任务先打开会场，等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

这次抓包的浏览都是 taskType=3。邀友助力要好友，这次没有助力请求，跳过。
许愿抽奖只有任务列表，没有完成请求，不做。
完成和领奖从服装美饰页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

from account_common import run_entry, run_main
from edge_bridge import ApiError, H5stError
from task_jxzy import JxzyActivity

PAGE_ID = "3i11dVqMyKjD3RdMkj5DsLy4aCur"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId="
    + PAGE_ID
    + "&babelChannel=ttt208"
)
CRAFT_ID = "69266d9f129fbf6b80a8b1cd"
TTT_ID = "ttt1"
# 3 是浏览会场。
BROWSE_TYPES = {3}


def main() -> None:
    run_main(
        lambda cookie: JxzyActivity(
            cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, open_venue=True
        ).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
