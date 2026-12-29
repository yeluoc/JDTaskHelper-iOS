# -*- coding: utf-8 -*-
'''
new Env('京东特价农场');
28 8,12,18,23 * * * jd_jdtjnc.py
版本：20261209
'''
"""
京东特价农场。

数据来自 抓包/京东特价农场.har。
页面 https://pro.m.jd.com/mall/active/3ZGKHnzhEjaaYKd4Fdj5Uq8nDD1g/index.html
进度、水滴和浇水与东东农场同一套接口，channelParam 是 6，自己的农场页 babelChannel 是 ttt3。
任务列表不是东东农场那套。首页 taskActId 是 2O3VP9OxmzfMQU8WWKZ6aQ。
在线礼包 linkId 是 E1tbi-x56X5IUpro7HAkvQ。

只前两个号助力好友，助力码用服务器下发的。其他号先助力第一个号，再按 TJNC_ASSIST_PRIORITY、TJNC_ASSIST_CODE。
TJNC_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。TJNC_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 35 次。
每个号只能助力一次，成功一次即停。邀请码按 pt_pin 缓存在 cache/jdtjnc_invite.json，已有的不覆盖。不助力自己。
分享页是特价农场自己的页面，babelChannel=ttt19，inviteChannel=6，不带 utm_term。
farm_assist 的 inviteChannel 跟 channelParam 一样是 6。写成 1 会返回该邀请仅支持在原APP中助力。
助力一次没成功也继续做任务和浇水。

浇水、浏览任务和签名沿用东东农场。成功浇水的间隔读 FARM_WATER_SECONDS，不填则 3 秒。
"""

import os
import time

from proxy_pool import ProxyError, pool
from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    check_login,
    notify,
    ready_accounts,
    run_account,
    run_entry,
)
from edge_bridge import ApiError, H5stError
from jd_mobileFarm import ASSIST_PER_ACCOUNT, FarmClient, WATER_RETRY_SECONDS
from task_farm import (
    assist_full,
    assist_labels,
    assist_limit,
    assist_priority,
    direct_assist_codes,
    load_invite_cache,
    warn_missing_priority,
)

PAGE = "https://pro.m.jd.com/mall/active/3ZGKHnzhEjaaYKd4Fdj5Uq8nDD1g/index.html"
HOME_PAGE = PAGE + "?hdFrom=homePage&babelChannel=ttt3"
TASK_LINK = "2O3VP9OxmzfMQU8WWKZ6aQ"
GIFT_LINK = "E1tbi-x56X5IUpro7HAkvQ"
ACTIVITY = "京东特价农场"
AUTHOR_HELP_COUNT = 2
DEFAULT_ASSIST_TIMES = 35
INVITE_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "jdtjnc_invite.json")


class SpecialFarmClient(FarmClient):
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3, assist_codes=None, assist_cap: int = DEFAULT_ASSIST_TIMES):
        super().__init__(
            cookie,
            user_agent,
            retries,
            assist_codes,
            channel="6",
            babel="ttt3",
            activity_page=PAGE,
            home_page=HOME_PAGE,
            link_id=TASK_LINK,
            gift_link=GIFT_LINK,
            activity_name=ACTIVITY,
            invite_cache=INVITE_CACHE,
            assist_cap=assist_cap,
        )


def times_limit() -> int:
    return assist_limit("TJNC_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_targets(pin: str, help_author: bool, first_pin: str, cap: int) -> list:
    """前两个号助力好友，其他号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    chosen = []

    def add(code: str) -> None:
        code = (code or "").strip()
        own = cache.get(pin, "")
        if not code or code in chosen or (own and code == own) or assist_full(code, cap):
            return
        chosen.append(code)

    if help_author:
        from author_tasks import author_code

        add(author_code())
    elif first_pin and first_pin != pin:
        add(cache.get(first_pin, ""))
    for priority in assist_priority("TJNC_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(cache.get(priority, ""))
    for code in direct_assist_codes("TJNC_ASSIST_CODE"):
        add(code)
    return chosen


def main() -> None:
    notify(
        "前两个号助力好友，其他的号助力第一个号",
        "环境变量 TJNC_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 35 次。每个账号只能助力一次。",
        "环境变量 TJNC_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在好友或第一个号后面。",
        "环境变量 TJNC_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 inviteCode 的分享链接。排在优先 pin 之后。",
        "环境变量 FARM_WATER_SECONDS：成功浇水之间的间隔秒数。不填则 3 秒。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    cap = times_limit()
    warn_missing_priority(assist_priority("TJNC_ASSIST_PRIORITY"), INVITE_CACHE)
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > AUTHOR_HELP_COUNT and not missed_first and not load_invite_cache(INVITE_CACHE).get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        print(f"\n======== 账号{index}/{total}：{name} ========")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        from author_tasks import author_open

        help_author = author_open(ACTIVITY, index <= AUTHOR_HELP_COUNT)
        codes = assist_targets(name, help_author, first_pin, cap)
        if codes:
            labels = assist_labels(INVITE_CACHE, codes)
            shown = "、".join(labels[code] for code in codes)
            print(f"助力顺序：{shown}（成功{ASSIST_PER_ACCOUNT}次即停，每个助力码最多被助力{cap}次）")
        with account_session(profile):
            signed_in = check_login(cookie, index, name)
            if signed_in is LOGIN_HOT:
                continue
            if not signed_in:
                failed += 1
                continue
            ok = run_account(
                name,
                lambda cookie=cookie, codes=codes: SpecialFarmClient(
                    cookie=cookie, assist_codes=codes, assist_cap=cap
                ).run(codes),
                retry_seconds=WATER_RETRY_SECONDS,
                retry_reason="准备重试该账号",
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ApiError(f"{failed}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
