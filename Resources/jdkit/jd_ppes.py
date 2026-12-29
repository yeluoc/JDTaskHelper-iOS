# -*- coding: utf-8 -*-
'''
new Env('拍拍二手自营');
47 14 * * * jd_ppes.py
版本：20261203
'''
"""
拍拍二手自营签到和浏览领豆。

数据来自 Fiddler 抓包 拍拍二手修复.har（2026-12-03）。
页面 https://pro.m.jd.com/mall/active/DPU14NfrUiXinFUp712mWkc1ZLe/index.html
这次抓包签到查询和任务列表的 tttId 是 ttt1，跟地址上的 babelChannel 一样。浏览任务先打开会场，等倒计时，再完成，再领奖。
签到这次是 1 个京豆。签到和浏览的接口见 utils/task_jxzy.py。

这次抓包的浏览都是 taskType=3。分享助力要好友，这次没有助力请求，跳过。
完成和领奖从拍拍二手自营页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE、JD_UA。浏览器路径用 FARM_BROWSER。
"""

from account_common import run_entry, run_main
from edge_bridge import ApiError, H5stError
from task_jxzy import JxzyActivity

PAGE_ID = "DPU14NfrUiXinFUp712mWkc1ZLe"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId="
    + PAGE_ID
    + "&embedMTab=1&babelChannel=ttt1"
)
CRAFT_ID = "69e98e5792e74fba21d62494"
# 这次抓包 body 里 tttId 是 ttt1。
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
