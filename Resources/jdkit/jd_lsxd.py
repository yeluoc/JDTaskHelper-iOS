# -*- coding: utf-8 -*-
'''
new Env('零散小豆');
4 13 * * * jd_lsxd.py
版本：20261207
'''
"""
刮京豆频道点两个商品领京豆，厨房用品签到，PLUS 天天盲盒，PLUS 京豆商城签到卡。

数据来自 Fiddler 抓包 零散小豆.har（2026-11-10）、厨房用品签到.har（2026-11-20）。

1. 点商品  comp_data_load / comp_data_interact     进度满 2 后 fnCode=receive，这次是 3 个京豆，见 utils/task_comp_click.py
2. 厨房签到 jxzy_active_querySign / drawSign       厨房用品频道，这次是 1 个京豆，见 utils/task_jxzy.py
3. 盲盒    bff_marketing_interaction_blindBox      scene=commonReceiveBlindBox，这次是 2 个京豆，见 utils/task_plus.py
4. 商城卡  bff_rightsCenter_interaction            京豆商城每日刮卡 actionType=100，这次是 5 个京豆，见 utils/task_plus.py

JOY 游记签到已挪到 jd_joyyj.py。

点商品的进度由服务端按京豆频道瀑布流商品点击记数。脚本点 intelligentFeed 卡片，页面自己上报点击，然后再查进度。
商品任务的 token 是楼层里的正式环境值，actKey 优先读页面，读不到再用这次抓包的值。
签名和业务请求从对应活动页面发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

from account_common import apply_device, carried_earnings, run_entry, run_main, save_script_earnings
from edge_bridge import ApiError, EdgeBridge, H5stError
from task_comp_click import ProductClick
from task_jxzy import sign_jxzy
from task_plus import open_blind_box, scratch_bean_card

BEAN_PAGE_ID = "4E1fFrgX1eGtWTc5KBNFzXMrh6xn"
KITCHEN_PAGE_ID = "FEtAd86BW8TpiRKshRZX8PPEjpo"
BLIND_PAGE_ID = "6w3mq3TEifS3Js7G6f41YLMJj8N"
MALL_PAGE_ID = "34reXyssCxRwPo1taDaPmoPwLLJt"
BEAN_PAGE = f"https://pro.m.jd.com/mall/active/{BEAN_PAGE_ID}/index.html?babelChannel=ttt109"
KITCHEN_PAGE = (
    f"https://pro.m.jd.com/mall/active/{KITCHEN_PAGE_ID}/index.html"
    "?mTabId=2H8G6a7JecjqHH3t1ZWSoJjPtziP&babelChannel=ttt408&embedMTab=1"
)
BLIND_PAGE = f"https://pro.m.jd.com/mall/active/{BLIND_PAGE_ID}/index.html"
MALL_PAGE = f"https://pro.m.jd.com/mall/active/{MALL_PAGE_ID}/index.html?babelChannel=ttt4"
KITCHEN_CRAFT_ID = "6a6890eaa0c21743163fe444"
KITCHEN_TTT_ID = "ttt408"

# 楼层 main.5320659f.js 里正式环境的 token。actKey 写在京豆频道页面的楼层参数里。
PRODUCT_TOKEN = "tcjYpMVHn2WiLCFVnucAp"
PRODUCT_ACT_KEY = "guekwbxmoemrcrrz8fdp3"


class ScatterBeanClient:
    def __init__(self, cookie: str, retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self)
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self._bridge = EdgeBridge(self.user_agent, BEAN_PAGE, headless="接口会被判定为 403")

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def run(self) -> None:
        try:
            self.beans += ProductClick(
                self._bridge,
                self,
                BEAN_PAGE,
                BEAN_PAGE_ID,
                PRODUCT_TOKEN,
                PRODUCT_ACT_KEY,
                self.retries,
            ).run()
            self.beans += sign_jxzy(
                self._bridge,
                self,
                self.retries,
                KITCHEN_CRAFT_ID,
                KITCHEN_TTT_ID,
                KITCHEN_PAGE,
                KITCHEN_PAGE_ID,
                title="签到 厨房用品",
                signed_detail=False,
            )
            self.beans += open_blind_box(self._bridge, self, self.retries, BLIND_PAGE, BLIND_PAGE_ID)
            self.beans += scratch_bean_card(self._bridge, self, self.retries, MALL_PAGE, MALL_PAGE_ID)
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: ScatterBeanClient(cookie).run(),
        notice="刮京豆频道点两个商品领京豆，厨房用品签到，再领 PLUS 盲盒和 PLUS 京豆商城签到卡。",
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
