# -*- coding: utf-8 -*-
'''
new Env('交易指数');
56 10 * * * jd_jyzs.py
版本：20261115
'''
"""
交易指数签到和浏览领豆。

数据来自 Fiddler 抓包 交易指数.har（2026-10-31）。
页面 https://pro.m.jd.com/mall/active/3XzyjnTW4gbEk1BMxafkjP9QEKRw/index.html
babelChannel=gdpd。浏览任务先等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

这次抓包的浏览都是 taskType=3。分享助力要好友，这次没有助力请求，跳过。
完成和领奖从指数页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

from account_common import run_entry, run_main
from edge_bridge import ApiError, H5stError
from task_jxzy import JxzyActivity

PAGE_ID = "3XzyjnTW4gbEk1BMxafkjP9QEKRw"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=gdpd"
)
CRAFT_ID = "6a8270f9a65ae0dacfa38042"
TTT_ID = "gdpd"
# 3 是浏览会场。
BROWSE_TYPES = {3}


def main() -> None:
    run_main(
        lambda cookie: JxzyActivity(cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
