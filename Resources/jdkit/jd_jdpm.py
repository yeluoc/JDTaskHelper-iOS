# -*- coding: utf-8 -*-
'''
new Env('京豆拍卖');
0 6 * * * jd_jdpm.py
版本：20261204
'''
"""
京豆拍卖猜价格，做浏览任务，再按邀请码助力。

数据来自 Fiddler 抓包 拍卖猜价2.har（2026-12-03）。
页面1 https://pro.m.jd.com/mall/active/3xVB23LvQ7W5hEQVeMKbuu53wLn/index.html babelChannel=ttt1
页面2 https://pro.m.jd.com/jdjr/active/3LCRkZ5Fxguxtf7b4ersrUinUFDG/index.html babelChannel=ttt7
频道首页 244pVabo 和金融容器 3z56 的猜价入口打开的是这一页，和页面1不是同一套题。
业务接口 appid=auctionChannel，h5st appId=d8c25。
签名字段是 functionId、appid、client、clientVersion、body、t。client 固定 m，clientVersion 固定 16.1.90。

1. 助力码    interact_pre_executor        sceneCode=task_list_v2  extMap.inviteCode
2. 助力      common_do_task               channelId=13，body 带 inviteCode
3. 题目      页面1、页面2各自正文里的 guessPriceVoList。没有题目再问 auction.soa.interactive.home
4. 猜价格    auction.soa.query.channel.floors  floorCode=auctionDoTaskV2
5. 任务列表  interact_pre_executor        channelCode=auction sceneCode=task_list_v2 channelId=13
6. 做任务    common_do_task               浏览先领取，等倒计时，再完成，再领奖

题目是 guessPriceVoList，每题有 auctionId、smallOption、largeOption。
题目里的 correctOption 是空的。题目都是已结束的拍卖，成交价用 getBiddingRealTimeResult
按 auctionId 查，paimaiStatus=3 时 currentPrice 就是成交价，落在哪个区间就选哪个。
查不到成交价时，只有 AUCTION_GUESS_RANDOM=1 才从选项里随便猜。
桌面小组件要从桌面点开，这次抓包没有可直接完成的请求，跳过。

好友的助力码由服务器下发。第一个号助力好友，后面的号助力第一个号，再按 AUCTION_ASSIST_PRIORITY、AUCTION_ASSIST_CODE。
AUCTION_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。AUCTION_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 10 次。
每个号只能助力一次，成功一次即停。助力码按 pt_pin 写在 cache/auction_invite.json，已有的不覆盖。不助力自己。
助力没成功也继续猜价格和做任务。

京豆累计 rewardName 正好是京豆、或以京豆结尾的数量，例如浏览好物得京豆。猜价的 actualReward 也计入。
京豆频道任务奖励和其他奖品不计入。
签名和请求都从拍卖页面里的浏览器发出。
青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import time

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    check_login,
    note_run,
    notify,
    ready_accounts,
    run_account,
    run_entry,
)
from edge_bridge import ApiError, H5stError
from task_auction import INVITE_CACHE, AuctionClient, assist_priority, assist_targets, times_limit
from task_farm import load_invite_cache, warn_missing_priority

PAGE = "https://pro.m.jd.com/mall/active/3xVB23LvQ7W5hEQVeMKbuu53wLn/index.html?hideNavi=1&babelChannel=ttt1"
PAGE_GUESS = "https://pro.m.jd.com/jdjr/active/3LCRkZ5Fxguxtf7b4ersrUinUFDG/index.html?babelChannel=ttt7&hideNavi=1"


class MallAuction(AuctionClient):
    page = PAGE
    guess_pages = (
        ("页面1", PAGE),
        ("页面2", PAGE_GUESS),
    )


def main() -> None:
    notify(
        f"页面1:{PAGE.split('?')[0]}",
        f"页面2:{PAGE_GUESS.split('?')[0]}",
        "第一个号助力好友，后面的号助力第一个号",
        "环境变量 AUCTION_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 10 次。",
        "环境变量 AUCTION_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在好友或第一个号后面。",
        "环境变量 AUCTION_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 inviteCode 的分享链接。排在优先 pin 之后。",
        "环境变量 AUCTION_GUESS_RANDOM：设为 1 时，会随便猜拍卖价格。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    warn_missing_priority(assist_priority("AUCTION_ASSIST_PRIORITY"), INVITE_CACHE)
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > 1 and not missed_first and not load_invite_cache(INVITE_CACHE).get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        from author_tasks import author_open

        pairs = assist_targets(name, index == 1 and author_open("京豆拍卖", True), first_pin)
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if pairs:
            shown = "、".join(label for label, _code in pairs)
            print(f"助力顺序：{shown}（每个助力码最多被助力{times_limit()}次）")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        with account_session(profile):
            signed_in = check_login(cookie, index, name)
            if signed_in is LOGIN_HOT:
                continue
            if not signed_in:
                failed += 1
                continue
            ok = run_account(
                name,
                lambda cookie=cookie, pairs=pairs: MallAuction(cookie=cookie).run(pairs),
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        note_run("fail", f"{failed}/{total} 个账号失败", failed, total)
        raise ApiError(f"{failed}/{total} 个账号失败")
    note_run("ok", failed=failed, total=total)


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
