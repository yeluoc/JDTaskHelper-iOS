# -*- coding: utf-8 -*-
'''
new Env('手机馆');
32 17 * * * jd_sjg.py
版本：20261206
'''
"""
手机馆签到和浏览领豆，再按分享码助力。

数据来自 Fiddler 抓包 小豆任务.har（2026-10-31）、手机圈分享.har（2026-12-04）。
页面 https://pro.m.jd.com/mall/active/Y9FVe619hMoajzqpxky1CQQJAkk/index.html
babelChannel=ttt112。浏览任务先打开会场，等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

助力是 jxzy_active_signHelp，h5st appId=f85a9。分享页 babelChannel=ttt162。
助力码是签到查询 helpTask.shareId，分享链接上的参数是 sign_share_id。
code=0 成功。3036 是今天已经帮过这位好友。
第一个号助力好友，其他的默认助力第一个号，再按 SJG_ASSIST_PRIORITY、SJG_ASSIST_CODE。
SJG_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。SJG_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 100 次。
助力码每次向签到查询现取，不读不写缓存文件。本轮取到的记在内存里。账号权重页上的号把自己的码上报服务器，别的号不上报也不为此打印。不助力自己。助力没成功也继续签到和浏览。

完成、领奖和助力从手机馆页面里的浏览器发出。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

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
    save_script_earnings,
)
from edge_bridge import ApiError, H5stError
from task_farm import assist_limit, assist_priority
from task_jxzy import JxzyActivity

PAGE_ID = "Y9FVe619hMoajzqpxky1CQQJAkk"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?mTabId=8tHNdJLcqwqhkLNA8hqwNRaNu5f&babelChannel=ttt112"
)
CRAFT_ID = "6a62024d81c312970b2026ca"
TTT_ID = "ttt112"
SHARE_TTT = "ttt162"
# 3 是浏览会场。
BROWSE_TYPES = {3}
DEFAULT_ASSIST_TIMES = 100
H5ST_HELP = "f85a9"
HELP_DONE = 3036

_assisted: Dict[str, int] = {}
_live_codes: Dict[str, str] = {}


def times_limit() -> int:
    return assist_limit("SJG_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def direct_codes() -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 sign_share_id。"""
    raw = os.environ.get("SJG_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"(?:sign_share_id|shareId)=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and not re.search(r"(?:sign_share_id|shareId)=", text, re.I):
            add(text)
    return codes


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力好友，其他号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    by_code = {code: owner for owner, code in _live_codes.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = _live_codes.get(pin, "")

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        if not code or code in seen or (own and code == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("好友", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, _live_codes.get(first_pin, ""))
    for priority in assist_priority("SJG_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, _live_codes.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


class PhoneHall(JxzyActivity):
    def __init__(self, cookie: str, pin: str):
        super().__init__(cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, open_venue=True)
        self.pin = pin
        self.share_id = ""

    def run(self, pairs: Optional[List[Tuple[str, str]]] = None) -> None:
        try:
            self.do_sign()
            self.remember()
            self.assist_many(pairs or [])
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def remember(self) -> None:
        data = self.call(
            "jxzy_active_querySign",
            {"source": "jxzy", "craftId": self.craft_id, "tttId": self.ttt_id},
        )
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        task = info.get("helpTask") if isinstance(info.get("helpTask"), dict) else {}
        code = str(task.get("shareId") or "").strip()
        self.share_id = code
        if code:
            _live_codes[self.pin] = code
        from author_tasks import author_owner, report_sjg_code

        if author_owner(self.pin) and code:
            report_sjg_code(self.pin, code)

    def assist_one(self, code: str) -> Tuple[str, str]:
        data = self.call(
            "jxzy_active_signHelp",
            {
                "source": "jxzy",
                "craftId": self.craft_id,
                "shareId": code,
                "tttId": SHARE_TTT,
            },
            H5ST_HELP,
        )
        text = str(data.get("msg") or data.get("message") or "")
        number = data.get("code")
        try:
            number = int(number)
        except (TypeError, ValueError):
            number = -1
        if number == 0:
            return "ok", "已完成"
        if number == HELP_DONE or any(word in text for word in ("已经帮过", "已助力", "助力过")):
            return "done", text or "您今天已经帮过这位好友啦"
        if any(word in text for word in ("上限", "足够", "已满", "次数已")):
            return "full", text or "助力次数已满"
        if "自己" in text:
            return "self", text
        return "fail", text or str(data.get("code") or "失败")

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "好友":
            return
        from author_tasks import note_author_assist

        note_author_assist("手机馆", self.pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if assist_full(code):
                continue
            if self.share_id and code == self.share_id:
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                status, message = self.assist_one(code)
            except (ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    raise
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                print(f"助力 {label}：已完成")
                self._note_author(label, "ok", "已完成")
                continue
            if status == "full":
                note_assist_full(code)
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)


def main() -> None:
    notify(
        "第一个号助力好友，其他的默认助力第一个号",
        "环境变量 SJG_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 100 次。",
        "环境变量 SJG_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在好友或第一个号后面。",
        "环境变量 SJG_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 sign_share_id 的分享链接。排在优先 pin 之后。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    failed = 0
    total = len(accounts)
    first_pin = accounts[0].pt_pin
    missed_first = False
    for index, profile in enumerate(accounts, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        if index > 1 and not missed_first and not _live_codes.get(first_pin):
            print(f"第一个号 {first_pin} 没有邀请码，不助力它")
            missed_first = True
        from author_tasks import author_open

        pairs = assist_targets(name, author_open("手机馆", index == 1), first_pin)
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
                lambda cookie=cookie, name=name, pairs=pairs: PhoneHall(cookie, name).run(pairs),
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
