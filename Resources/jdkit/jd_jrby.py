# -*- coding: utf-8 -*-
'''
new Env('京融捕鱼');
48 7 * * * jd_jrby.py
版本：20261202
'''
"""
京融捕鱼。

数据来自 金融捕鱼.har（2026-11-08 21:38）。
页面 https://u.jr.jd.com/uc-fe-wxgrowing/catch-fish/index/

每个账号先助力好友一次，接口是 completeFissionHelp4JKL，邀请码在 author_invite.py。没成功就继续后面的步骤。

1. 7 日签到              calendar，当天 signYn 为假再 sign。京豆类型是 JFA。
2. 每日任务              viewTask。state=1 领取，state=2 已领。
   浏览任务不做。绑卡不做。
   击杀和消耗能量要房间里开炮才会涨。等长连接进房后再开炮，
   房间回包之前不发炮。开炮连续回 1004 非法参数就停这轮。
   能量数字有变化就打印。
   开炮之后要再发击中，鱼死了游戏币才入账。
   开炮前按余额选付得起的最高档。这一档的单价高于余额时，页面本来就不会发炮，
   脚本再发就会回 1007。最低档也不够才领赠送，余额没有增加就停止打鱼。
3. 活跃度                current 达到档位且没领过，awardReceive type=4。
4. 使用道具              只在开炮过程中用，每隔 20 秒一个。
   数量以进房推送和 propsUse 的 lastProps 为准，为 0 不再请求。
   领任务后重新读一次，任务奖励的道具可以接着用。
5. 第一次把能量打空      先领桌面进入的 10 能量（awardReceive type=2，能量还够是 1005），
   再做 3 次补能量。把补上的能量再打空，然后做 2 次补能量，补完再打空。
   这一轮回了 1008 就先停炮。1008 不把炮台能量改成 0。
   补完能量后清掉这个错误，再开一轮尝试。
   查到剩余次数是 0 就停，不再请求。
   queryEnduranceMission 拿到跳转任务，getJumpInfo 签 {juid, PIN}。
   做完一次把 20 能量加到炮台上，再开炮。
   能量打空且补能量没有任务时，queryInviterHelpInfo 带 addFlag 领邀请能量，领到再打。
   任务进度只统计到 200%。满了就不再做补能量任务。
   桌面进入还有 10，助力还有 100，这两笔照领，实际可以打到 310。

签名和请求都从捕鱼页里的浏览器发出，请求基础见 utils/task_finance.py。捕鱼场景要 WebGL，比别的脚本吃配置。
青龙需要 node、chromium、xvfb 和字体。内存建议 1G 以上。
环境变量：JD_COOKIE。浏览器路径用 FARM_BROWSER。
"""

from account_common import run_entry, run_main
from edge_bridge import ApiError, H5stError
from task_fish import FishClient


def main() -> None:
    run_main(
        lambda cookie: FishClient(cookie=cookie).run(),
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
        notice=(
            "该脚本默认助力好友，指定助力使用捕鱼助力脚本。运行脚本前先手动进入游戏，游戏需要实名认证。\n"
            "推荐配置：容器安装 nodejs、chromium、xvfb、ttf-freefont、font-noto。捕鱼要打开游戏场景，内存建议 1G 以上。"
        ),
    )

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
