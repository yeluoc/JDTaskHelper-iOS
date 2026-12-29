# -*- coding: utf-8 -*-
'''
new Env('京东惊喜');
35 4 * * * jd_jdjx.py
版本：20261216
'''
"""
京东惊喜签到、浏览领豆，再按分享码助力。

数据来自 Fiddler 抓包 京东惊喜.har（2026-10-30）、京喜助力.har（2026-12-11）。
页面 https://pro.m.jd.com/mall/active/2ZmJPVFw9P8uDQoeVgGV1dC6Dm73/index.html
babelChannel=ttt73 会自动签到。浏览任务先等倒计时，再完成，再领奖。签到和浏览的接口见 utils/task_jxzy.py。

助力是 jxzy_active_signHelp，h5st appId=f85a9。分享页 babelChannel=ttt433。
助力码是签到查询 helpTask.shareId，分享链接上的参数是 sign_share_id。
code=0 成功。3036 是今天已经帮过这位好友。
第一个号先助力服务器下发的助力码，后面的号助力第一个号。不助力自己。
助力码按这次运行记在内存里，不读不写缓存文件。只有 jd_60427e59ee594 取到自己的码后上报服务器。
助力没成功也继续签到和浏览。

完成、领奖和助力从惊喜页面里的浏览器发出。青龙需要 node、chromium、xvfb。
浏览器路径用 FARM_BROWSER。
"""

import time
from typing import Dict, Tuple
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
from task_jxzy import JxzyActivity

PAGE_ID = "2ZmJPVFw9P8uDQoeVgGV1dC6Dm73"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=ttt73&vt=72fd6409e0dc1ec98f438f0cca25661a"
)
CRAFT_ID = "6824629a7c46584759d39b78"
TTT_ID = "ttt73"
VISIT_TOKEN = "72fd6409e0dc1ec98f438f0cca25661a"
# 2、3 是浏览。
BROWSE_TYPES = {2, 3}
SHARE_TTT = "ttt433"
H5ST_HELP = "f85a9"
HELP_DONE = 3036
AUTHOR_PIN = "jd_60427e59ee594"

_live_codes: Dict[str, str] = {}


class Surprise(JxzyActivity):
    def __init__(self, cookie: str, pin: str):
        super().__init__(
            cookie, PAGE, CRAFT_ID, TTT_ID, BROWSE_TYPES, sign_query={"vt": VISIT_TOKEN}
        )
        self.pin = pin
        self.share_id = ""

    def run(self, code: str = "", label: str = "") -> None:
        try:
            self.do_sign()
            self.remember()
            if code:
                self.assist_one(label or code, code)
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans)
            self.close()

    def remember(self) -> None:
        data = self.call(
            "jxzy_active_querySign",
            {"source": "jxzy", "craftId": self.craft_id, "tttId": self.ttt_id, "vt": VISIT_TOKEN},
        )
        info = data.get("data") if isinstance(data.get("data"), dict) else {}
        task = info.get("helpTask") if isinstance(info.get("helpTask"), dict) else {}
        code = str(task.get("shareId") or "").strip()
        self.share_id = code
        if code:
            _live_codes[self.pin] = code
        from author_tasks import report_jx_code

        if unquote(self.pin).strip() == AUTHOR_PIN and code:
            report_jx_code(self.pin, code)

    def assist_one(self, label: str, code: str) -> None:
        if self.share_id and code == self.share_id:
            print(f"助力 {label}：是自己，跳过")
            self._note_author(label, "self", "是自己，跳过")
            return
        try:
            status, message = self._help(code)
        except (ApiError, H5stError) as exc:
            if "火爆" in str(exc):
                raise
            print(f"助力 {label}：{exc}")
            self._note_author(label, "fail", str(exc))
            return
        if status == "ok":
            print(f"助力 {label}：已完成")
        else:
            print(f"助力 {label}：{message}")
        self._note_author(label, status, message if status != "ok" else "已完成")

    def _help(self, code: str) -> Tuple[str, str]:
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
        try:
            number = int(data.get("code"))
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
        from author_tasks import author_code, note_author_assist

        note_author_assist("京东惊喜", self.pin, status, reason, code=author_code())


def main() -> None:
    notify("第一个号助力好友，后面的号助力第一个号")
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
        from author_tasks import author_code, author_open

        label = ""
        code = ""
        if author_open("京东惊喜", index == 1):
            label, code = "好友", author_code()
        elif index > 1 and first_pin != name:
            code = _live_codes.get(first_pin, "")
            label = first_pin
        print(f"\n======== 账号{index}/{total}：{name} ========")
        if code:
            print(f"助力顺序：{label}")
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
                lambda cookie=cookie, name=name, code=code, label=label: Surprise(cookie, name).run(code, label),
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
