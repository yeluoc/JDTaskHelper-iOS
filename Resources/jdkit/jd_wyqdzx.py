# -*- coding: utf-8 -*-
'''
new Env('网页签到中心');
28 20 * * * jd_wyqdzx.py
版本：20261115
'''
"""
京东网页签到中心：签到领京豆，再做浏览任务。

数据来自 网页签到中心任务.har（2026-11-03）。
页面 https://www.jd.com/
签到 pc_interact_doSign，浏览任务 pc_interact_doInteractiveAssignment。
appid=www-jd-com，client=pc，loginType=3，h5st appId=b5216。
签名在电脑版京东首页里生成。请求单独带上 Cookie，页面里的 fetch 带不上 thor。
浏览先开始、等说明里的秒数再领取，等待见 utils/task_browse.py。

登录态是网页 Cookie 里的 thor，不是手机端的 pt_key、pt_pin。
账号名用 pin，没有 pin 时用 _pst。两套不能通用，所以单独放在 WEBJD_COOKIE。
多账号用 & 或换行分隔，每段要带上 thor。

青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
环境变量：WEBJD_COOKIE。
"""

import os
import re
import time
import urllib.parse
from typing import Any, Dict, List
from urllib.parse import unquote

from proxy_pool import HotSkip, ProxyError, pool
from account_common import (
    ACCOUNT_ATTEMPTS,
    begin_attempt_earnings,
    carried_earnings,
    notify,
    pause,
    run_entry,
    save_script_earnings,
)
from edge_bridge import REQUEST_GAP_SECONDS, ApiError, EdgeBridge, H5stError, request_json
from task_browse import listed_beans, seconds_in, timed_browse
from task_common import as_int, compact

API = "https://api.m.jd.com/"
PAGE = "https://www.jd.com/"
FORM_APPID = "www-jd-com"
H5ST_APPID = "b5216"
CLIENT = "pc"
CLIENT_VERSION = "1.0.0"
LOGIN_TYPE = "3"
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36 Edg/140.0.0.0"
)

# 浏览任务。actionType 1 开始，0 领取。
TASK_BROWSE = 1
ACTION_START = 1
ACTION_FINISH = 0
# 开始后马上领，页面返回浏览时长不足。
CODE_TOO_SHORT = "5020"
# 说明里写的是「浏览10s」或「浏览10秒」。
SECONDS_RE = r"(\d+)\s*(?:s|秒)"

class LoginError(ApiError):
    """网页 Cookie 失效，不再重试。"""

def cookie_value(cookie: str, name: str) -> str:
    matched = re.search(rf"(?:^|;)\s*{re.escape(name)}=([^;]*)", cookie)
    return unquote(matched.group(1)).strip() if matched else ""

def account_pin(cookie: str) -> str:
    """网页登录不一定下发 pin，账号名会写在 _pst。"""
    return cookie_value(cookie, "pin") or cookie_value(cookie, "_pst")

def split_cookie_text(raw: str) -> tuple:
    """返回网页账号和被跳过的手机账号数。"""
    web: List[str] = []
    mobile = 0
    for part in re.split(r"[\r\n]+|&", raw):
        text = part.strip().strip(";")
        if not text:
            continue
        if cookie_value(text, "thor") and account_pin(text):
            web.append(text + ";")
        elif "pt_key=" in text and "pt_pin=" in text:
            mobile += 1
    return web, mobile

def browse_seconds(desc: str) -> int:
    return seconds_in(desc, 5, SECONDS_RE, re.I, least=5) + 1

def prepare_web_cookie(cookie: str) -> str:
    """网页登录校验认 pin。导出的 Cookie 经常只有 _pst，这里补上同名 pin。"""
    text = cookie.strip().strip(";")
    pin = account_pin(text)
    if pin and not cookie_value(text, "pin"):
        text += "; pin=" + pin
    return text + ";"

def logged_out(data: Dict[str, Any]) -> bool:
    message = str(data.get("message") or data.get("msg") or "")
    if str(data.get("code")) in {"3", "13"}:
        return True
    return "登录" in message

class WebSignClient:
    def __init__(self, cookie: str, timeout: float = 15, retries: int = 3):
        cookie = (cookie or "").strip()
        self.pin = account_pin(cookie)
        if not cookie_value(cookie, "thor") or not self.pin:
            raise ValueError("网页 Cookie 里没有 thor，或没有 pin / _pst")
        self.cookie = prepare_web_cookie(cookie)
        self.uuid = cookie_value(self.cookie, "__jdu") or str(int(time.time() * 1000))
        self.timeout = timeout
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        # 抓包里的 x-api-eid-token 就是 3AB9D23F7A4B3CSS。换成签名浏览器新生成的，网页登录对不上。
        saved_eid = cookie_value(self.cookie, "3AB9D23F7A4B3CSS")
        self._bridge = EdgeBridge(None, PAGE, self.cookie or None, extra_env={"FARM_DESKTOP": "1"})
        if saved_eid.startswith("jdd"):
            self.eid_token = saved_eid
        else:
            try:
                self.eid_token = self._bridge.eid()
            except Exception:
                self.close()
                raise

    def close(self) -> None:
        self._bridge.close()

    def call(self, function_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """签名在页面里做，请求由脚本直接发，页面里的 fetch 带不上 thor。"""
        body_text = compact(body)

        def send(_attempt: int):
            t = str(int(time.time() * 1000))
            h5st = self._bridge.sign(function_id, body_text, H5ST_APPID, FORM_APPID, CLIENT, CLIENT_VERSION, t)
            query = urllib.parse.urlencode(
                {
                    "appid": FORM_APPID,
                    "body": body_text,
                    "client": CLIENT,
                    "clientVersion": CLIENT_VERSION,
                    "functionId": function_id,
                    "h5st": h5st,
                    "loginType": LOGIN_TYPE,
                    "t": t,
                    "uuid": self.uuid,
                    "x-api-eid-token": self.eid_token,
                }
            )
            posted = pool.post(
                API + "?" + query,
                data="",
                plain=True,
                headers={
                    "Cookie": self.cookie,
                    "User-Agent": DESKTOP_UA,
                    "Origin": "https://www.jd.com",
                    "Referer": "https://www.jd.com/",
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                timeout=self.timeout,
            )
            return getattr(posted, "status_code", 0), getattr(posted, "text", "")

        def check(data: Dict[str, Any], _attempt: int) -> None:
            if logged_out(data):
                raise LoginError(str(data.get("message") or data.get("msg") or "未登录"), data.get("code"), data)

        return request_json(function_id, send, self.retries, network_retry=False, check=check, gap=REQUEST_GAP_SECONDS)

    def run(self) -> None:
        try:
            self.sign_in()
            self.do_tasks()
            print(f"账号收益：京豆🥔 x{self.beans}")
        finally:
            save_script_earnings(self.cookie, self.beans, pin=account_pin(self.cookie))
            self.close()

    def sign_in(self) -> None:
        detail = self.call("pc_interact_querySignDetail", {"source": "homepage"})
        if str(detail.get("code")) != "0" or str(detail.get("subCode")) != "0":
            print(f"签到 查询：{detail.get('message') or detail.get('code')}")
            return
        data = detail.get("data") or {}
        if not isinstance(data, dict):
            print("签到 查询：没有签到任务")
            return
        name = str(data.get("assignmentName") or "签到领京豆")
        if data.get("completionFlag") or self._signed_today(data):
            print(f"签到 {name}：已完成")
            return
        assignment_id = str(data.get("encryptAssignmentId") or "")
        if not assignment_id:
            print(f"签到 {name}：没有任务编号")
            return
        result = self.call(
            "pc_interact_doSign",
            {
                "itemId": str(data.get("itemId") or "1"),
                "source": "jingdou_channel",
                "encryptAssignmentId": assignment_id,
            },
        )
        if str(result.get("code")) != "0" or str(result.get("subCode")) != "0":
            message = str(result.get("message") or result.get("code"))
            if "已签" in message:
                print(f"签到 {name}：已完成")
                return
            print(f"签到 {name}：{message}")
            return
        beans = listed_beans([result.get("data") or {}])
        if beans > 0:
            self.beans += beans
            print(f"签到 {name}：京豆🥔 x{beans}")
            return
        print(f"签到 {name}：已完成")

    @staticmethod
    def _signed_today(data: Dict[str, Any]) -> bool:
        rows = data.get("signInfoPeerDayList") or []
        if not isinstance(rows, list):
            return False
        for row in rows:
            if not isinstance(row, dict):
                continue
            if as_int(row.get("currentDay")) == 1 and as_int(row.get("signStatus")) == 1:
                return True
        return False

    def do_tasks(self) -> None:
        info = self.call("pc_interact_queryInteractiveInfo", {})
        if str(info.get("code")) != "0" or str(info.get("subCode")) != "0":
            print(f"任务 查询：{info.get('message') or info.get('code')}")
            return
        rows = ((info.get("data") or {}).get("assignmentDetailList") or [])
        if not isinstance(rows, list):
            print("任务 查询：没有任务")
            return
        for row in rows:
            if isinstance(row, dict):
                self.do_assignment(row)

    def do_assignment(self, row: Dict[str, Any]) -> None:
        name = str(row.get("assignmentName") or "浏览任务")
        limit = as_int(row.get("assignmentTimesLimit"))
        done = as_int(row.get("completionCnt"))
        if row.get("completionFlag") or (limit > 0 and done >= limit):
            print(f"浏览 {name}({done}/{limit or done})：已完成")
            return
        if as_int(row.get("assignmentType")) != TASK_BROWSE:
            print(f"{name}：任务类型 {row.get('assignmentType')} 这次抓包里没有")
            return
        items = row.get("taskList") or []
        if not isinstance(items, list):
            print(f"浏览 {name}：没有入口")
            return
        pending = [item for item in items if isinstance(item, dict) and item.get("itemId") and as_int(item.get("status")) == 1]
        need = max(limit - done, 0) if limit else len(pending)
        if need <= 0 or not pending:
            print(f"浏览 {name}({done}/{limit or done})：已完成")
            return
        for item in pending[:need]:
            done = self.browse_one(row, item, done, limit or need)

    def browse_one(self, row: Dict[str, Any], item: Dict[str, Any], done: int, limit: int) -> int:
        name = str(row.get("assignmentName") or item.get("name") or "浏览任务")
        label = str(item.get("name") or name)
        title = name if label == name else f"{name}-{label}"
        body = {
            "encryptAssignmentId": str(row.get("encryptAssignmentId") or ""),
            "assignmentType": TASK_BROWSE,
            "itemId": str(item.get("itemId")),
            "actionType": ACTION_START,
        }
        if not body["encryptAssignmentId"]:
            print(f"浏览 {title}：没有任务编号")
            return done
        finished = timed_browse(
            lambda: self.start_browse(body, title),
            browse_seconds(str(row.get("assignmentDesc") or "")),
            lambda: self.finish_browse(body),
            "浏览",
            REQUEST_GAP_SECONDS,
        )
        if finished is None:
            return done
        current = done + 1
        if str(finished.get("code")) != "0" or str(finished.get("subCode")) != "0":
            print(f"浏览 {title}({current}/{limit})：{finished.get('message') or finished.get('subCode')}")
            return done
        beans = listed_beans((finished.get("data") or {}).get("successRewardList") or [])
        if beans > 0:
            self.beans += beans
            print(f"浏览 {title}({current}/{limit})：京豆🥔 x{beans}")
        else:
            print(f"浏览 {title}({current}/{limit})：已完成")
        return current

    def start_browse(self, body: Dict[str, Any], title: str) -> bool:
        started = self.call("pc_interact_doInteractiveAssignment", body)
        if str(started.get("code")) != "0" or str(started.get("subCode")) != "0":
            print(f"浏览 {title}：{started.get('message') or started.get('subCode')}")
            return False
        return True

    def finish_browse(self, body: Dict[str, Any]) -> Dict[str, Any]:
        body["actionType"] = ACTION_FINISH
        finished = self.call("pc_interact_doInteractiveAssignment", body)
        if str(finished.get("subCode")) == CODE_TOO_SHORT:
            finished = self.call("pc_interact_doInteractiveAssignment", body)
        return finished

def main() -> None:
    notify("环境变量 WEBJD_COOKIE：www.jd.com 登录后的 Cookie，里面要有 thor。多账号用 & 或换行。")
    raw = os.environ.get("WEBJD_COOKIE", "").strip()
    if not raw:
        raise ValueError("请配置环境变量 WEBJD_COOKIE")
    accounts, mobile = split_cookie_text(raw)
    if mobile:
        print(f"跳过 {mobile} 段手机端 Cookie：WEBJD_COOKIE 要填网页登录的 thor")
    if not accounts:
        raise ValueError("WEBJD_COOKIE 里没有可用账号。请贴 www.jd.com 登录后的 Cookie，里面要有 thor")
    failed = 0
    total = len(accounts)
    for index, cookie in enumerate(accounts, 1):
        name = account_pin(cookie) or "unknown"
        print(f"\n======== 账号{index}/{total}：{name} ========")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            failed += 1
            continue
        ok = False
        skipped_hot = False
        begin_attempt_earnings()
        for attempt in range(1, ACCOUNT_ATTEMPTS + 1):
            try:
                WebSignClient(cookie).run()
                ok = True
                break
            except LoginError as exc:
                print(f"账号 {name} 网页 Cookie 已失效: {exc}")
                break
            except HotSkip as exc:
                print(exc)
                skipped_hot = True
                break
            except (ProxyError, ValueError, ApiError, H5stError) as exc:
                if "火爆" in str(exc):
                    print(f"账号 {name} 活动火爆，跳过: {exc}")
                    skipped_hot = True
                    break
                if attempt >= ACCOUNT_ATTEMPTS:
                    print(f"账号 {name} 连续{ACCOUNT_ATTEMPTS}次失败，跳过: {exc}")
                    break
                print(f"账号 {name} 第{attempt}次失败: {exc}")
                try:
                    pool.on_retry()
                except ProxyError as proxy_exc:
                    print(proxy_exc)
                    break
                pause(5)
        if not ok and not skipped_hot:
            failed += 1
        if index < total:
            time.sleep(3)
    print(f"\n全部账号处理完毕，失败 {failed}/{total}")
    if failed:
        raise ApiError(f"{failed}/{total} 个账号失败")

if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
