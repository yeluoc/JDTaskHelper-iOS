# -*- coding: utf-8 -*-
'''
new Env('捕鱼助力');
4 1 * * * jd_byzl.py
版本：20261202
'''
"""
京融捕鱼助力。

环境变量 FISH_ASSIST_PRIORITY：被助力的 pt_pin，用 &、逗号或换行分隔。不填则用 JD_ASSIST_PIN。
环境变量 FISH_ASSIST_CODE：直接指定的邀请码，用 &、逗号或换行分隔，也可以贴带 inviteCode 的分享链接。排在优先号之后。
环境变量 FISH_ASSIST_TIMES：每个邀请码最多被助力成功的次数，不填则 10 次。到上限的码不再助力。好友同样受限。
第一个账号先助力好友。邀请码缓存在 cache/fish_invite.json。账号运行时，缓存里已有就打印已存在缓存助力码，没有再取，取到打印获取助力码，已记录。
缓存里没有，或者助力返回邀请码失效，再向 queryInviterHelpInfo 要。
不助力自己。每次助力都打印结果。缓存读写和取码循环见 utils/task_farm.py。
"""

import os
from typing import Dict, List, Tuple

from proxy_pool import ProxyError, pool
from account_common import LOGIN_HOT, DeviceProfile, NoAccounts, account_name, account_session, check_login, notify, ready_accounts, run_account, run_entry
from edge_bridge import ApiError, H5stError
from task_farm import (
    assist_limit,
    collect_missing_codes,
    direct_assist_codes,
    load_invite_cache,
    note_invite_code,
    assist_priority,
    warn_missing_priority,
)
from task_fish import FishClient

INVITE_CACHE = os.path.join("cache", "fish_invite.json")
DEFAULT_ASSIST_TIMES = 10

# 这次运行里每个邀请码已经被助力成功的次数。
_assisted: Dict[str, int] = {}


def priority_pins() -> List[str]:
    return assist_priority("FISH_ASSIST_PRIORITY")


def times_limit() -> int:
    return assist_limit("FISH_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def fetch_code(cookie: str) -> str:
    client = FishClient(cookie=cookie)
    try:
        return client.invite_code()
    finally:
        client.close()


def _note_author(cookie: str, label: str, status: str, reason: str) -> None:
    if label != "好友":
        return
    from author_tasks import note_author_assist

    note_author_assist("捕鱼助力", account_name(cookie), status, reason)


def show_assist(label: str, status: str, message: str) -> None:
    if status == "ok":
        print(f"助力 {label}：已完成")
        return
    print(f"助力 {label}：{message}")


def assist_codes(cookie: str, pairs: List[Tuple[str, str]]) -> None:
    client = FishClient(cookie=cookie)
    try:
        for label, code in pairs:
            if assist_full(code):
                continue
            try:
                status, message = client.assist(code)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                _note_author(cookie, label, "fail", str(exc))
                continue
            show_assist(label, status, message)
            _note_author(cookie, label, "ok" if status == "ok" else status, message or status)
            if status == "ok":
                _assisted[code] = _assisted.get(code, 0) + 1
                continue
            # 只有缓存里的号能重新取码。好友和直接指定的码失效就跳过。
            if status != "invalid" or load_invite_cache(INVITE_CACHE).get(label) != code:
                continue
            print(f"邀请码失效，重新获取：{label}")
            fresh = refetch(label)
            if not fresh or fresh == code or assist_full(fresh):
                continue
            try:
                status, message = client.assist(fresh)
            except (ApiError, H5stError) as exc:
                print(f"助力 {label}：{exc}")
                _note_author(cookie, label, "fail", str(exc))
                continue
            show_assist(label, status, message)
            _note_author(cookie, label, "ok" if status == "ok" else status, message or status)
            if status == "ok":
                _assisted[fresh] = _assisted.get(fresh, 0) + 1
    finally:
        client.close()


def refetch(pin: str) -> str:
    profile = next((item for item in ready_accounts() if item.pt_pin == pin), None)
    if profile is None:
        return ""
    with account_session(profile):
        code = fetch_code(profile.cookie)
    if not code:
        return ""
    return note_invite_code(INVITE_CACHE, pin, code, replace=True)


def collect(profile: DeviceProfile) -> None:
    code = fetch_code(profile.cookie)
    if not code:
        raise ApiError("没有邀请码")
    note_invite_code(INVITE_CACHE, profile.pt_pin, code)


def targets(pin: str, help_author: bool) -> List[Tuple[str, str]]:
    """好友、优先号、直接指定的码。被助力次数到上限的码不排进去。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        own = cache.get(pin, "")
        if not code or code in seen or (own and code == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_author:
        from author_tasks import author_code

        add("好友", author_code())
    for priority in priority_pins():
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_assist_codes("FISH_ASSIST_CODE"):
        add(by_code.get(code, code), code)
    return chosen


def main() -> None:
    notify(
        "环境变量 FISH_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。第一个号先助力好友。",
        "环境变量 FISH_ASSIST_CODE：直接指定的邀请码，用 & 或逗号分隔。排在优先号之后。",
        "环境变量 FISH_ASSIST_TIMES：每个邀请码最多被助力的次数。不填则 10 次。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    collect_missing_codes(
        accounts,
        INVITE_CACHE,
        collect,
        errors=(ValueError, ApiError, H5stError),
    )
    warn_missing_priority(priority_pins(), INVITE_CACHE)
    failed = 0
    total = 0
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        # 排到这个号时再算，前面的号已经助力满的码不再排。
        from author_tasks import author_open

        pairs = targets(name, author_open("捕鱼助力", index == 1))
        if not pairs:
            continue
        total += 1
        print(f"\n======== 账号{index}/{len(accounts)}：{name} ========")
        note_invite_code(INVITE_CACHE, name)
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
                lambda cookie=cookie, pairs=pairs: assist_codes(cookie, pairs),
                errors=(ValueError, ApiError, H5stError),
            )
        if not ok:
            failed += 1
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ApiError(f"{failed}/{total} 个账号失败")


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
