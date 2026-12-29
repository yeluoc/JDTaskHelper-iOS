# -*- coding: utf-8 -*-
'''
new Env('能源工坊');
18 8 * * * jd_nygf.py
版本：20261203
'''
"""
能源工坊：签到领京豆，浏览频道领能源和京豆，再用能源造零件。

数据来自 Fiddler 抓包 能源工坊.har（2026-11-19）、能源工坊助力.har（2026-11-28）。
页面 https://pro.m.jd.com/mall/active/3Fmevc3fZKGpTw1NGDvTcZptpQjh/index.html
babelChannel=ttt15。业务在 qcxyx.jd.com/hdgf/basic-client/api。

1. 活动  GET  /activity/getActivityInfo?containerId=1
2. 登录  POST /user/login
   登录票是页面里的 requestIsvToken，地址固定为 https://midea-guanmei-isv.isvjcloud.com。
   脚本用 api.m.jd.com 的 isvObfuscator 换同一张票。登录返回 token、openId 和会话密钥。
   自己的助力码是这次返回的 openId。getUserInfo 里的 inviteCode 不用于助力。
3. 助力  POST /friends/addByOpenId，再 POST /jdInteractive/task/complete
   加好友的字段是 friendOpenId。addByOpenId 返回 true 只表示好友加上了，不算助力成功。
   成功要看任务完成：itemId 用对方「邀请好友完成助力」的 assistTaskDetail.itemId，taskId 用这条任务的 taskId。
   返回 success 且 taskType=assist 才是已完成。第一个号助力好友，后面的号助力第一个号。
   助力没成功也继续签到、任务和造零件。
4. 签到  POST /sign/info、/sign/doSign
   今天没签才签。rewardType=3 是京豆。
5. 任务  POST /jdInteractive/task/list、/task/receive、/task/complete
   列表带 channelPinned=true。只做 browse_channel：先领，打开会场，等倒计时再多等 2 秒，再完成。
   会场页面里嵌的「活动太火爆了」不换代理，也不跳过账号。
   奖励按返回统计。rewardType=1 是能源，rewardType=3 是京豆。
   邀请好友、在线 30 分钟、参加赛车只打印后跳过。单个任务失败继续下一个。
6. 造零件  POST /workshop/productionRewards、/workshop/status、/user/getUserInfo、/workshop/startProduction
   先领已完成的产出。没有进行中的生产，并且能源够最低投入，就按当前等级在最低和最高之间尽量多投。
   零件数量和时长按页面的比例算。不使用生产加速器。脉冲加速按当天剩余额度，不超过等级配置。

好友的助力码由服务器下发，格式是 openId|itemId|taskId。第一个号助力好友，后面的号助力第一个号，再按 NYGF_ASSIST_PRIORITY、NYGF_ASSIST_CODE。
NYGF_ASSIST_PRIORITY 不填则用 JD_ASSIST_PIN。NYGF_ASSIST_TIMES 是每个助力码被助力成功的上限，不填则 10 次。
助力码按 pt_pin 写在 cache/nygf_invite.json，已有的不覆盖。不助力自己。
登录之后的请求用会话 AES 加密，签名是 X-GM-SIGNATURE。只累计京豆。能源和零件只打印。
登录票从活动页里的浏览器去换。活动域名不走 JA4，服务器选的加密套件客户端不支持。青龙需要 node、chromium、xvfb。浏览器路径用 FARM_BROWSER。
"""

import hashlib
import json
import math
import os
import random
import re
import secrets
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from account_common import (
    LOGIN_HOT,
    NoAccounts,
    account_session,
    apply_device,
    carried_earnings,
    check_login,
    note_run,
    notify,
    pause,
    ready_accounts,
    run_account,
    run_entry,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError
from proxy_pool import HotSkip, ProxyError, pool
from task_common import compact, float_int, open_venue, titled
from task_farm import assist_limit, assist_priority, load_invite_cache, note_invite_code, warn_missing_priority

NYGF_ASSIST_TASK = "2"
PAGE_ID = "3Fmevc3fZKGpTw1NGDvTcZptpQjh"
PAGE = (
    "https://pro.m.jd.com/mall/active/"
    + PAGE_ID
    + "/index.html?babelChannel=ttt15"
)
HOST = "https://qcxyx.jd.com/hdgf/basic-client/api"
CONTAINER_ID = 1
ISV_URL = "https://midea-guanmei-isv.isvjcloud.com"
# isvObfuscator 的 sv=111 签名串末尾这一段。页面里的 requestIsvToken 走京东 App，脚本用同一张票。
SIGN_KEY = "12aea658f76e453faf803d15c40a72e0"
ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BEAN_TYPE = 3
ENERGY_TYPE = 1
HOT_LIMIT = 3
INVITE_CACHE = os.path.join("cache", "nygf_invite.json")
DEFAULT_ASSIST_TIMES = 10
_assisted: Dict[str, int] = {}
_AES_JS = r"""
const crypto = require("crypto");
const fs = require("fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const key = Buffer.from(input.key, "utf8");
const iv = Buffer.from(input.iv, "utf8");
if (input.decrypt) {
  const decipher = crypto.createDecipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    decipher.update(Buffer.from(input.data, "hex")),
    decipher.final(),
  ]).toString("utf8"));
} else {
  const cipher = crypto.createCipheriv("aes-128-cbc", key, iv);
  process.stdout.write(Buffer.concat([
    cipher.update(Buffer.from(input.data, "utf8")),
    cipher.final(),
  ]).toString("hex"));
}
"""


def aes_box(data: str, key: str, iv: str, decrypt: bool) -> str:
    """和页面 CryptoJS 一样：AES-128-CBC、PKCS7。密钥和向量都是 16 位可见字符。"""
    if len(key) != 16 or len(iv) != 16:
        raise ApiError("会话密钥长度不对")
    try:
        done = subprocess.run(
            ["node", "-e", _AES_JS],
            input=json.dumps({"data": data, "key": key, "iv": iv, "decrypt": decrypt}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError(f"加密失败: {exc}") from exc
    if done.returncode != 0 or not (done.stdout or ""):
        detail = (done.stderr or done.stdout or "").strip()
        raise ApiError(f"加密失败: {detail[:180]}")
    return done.stdout


def scale(value: int, low_in: int, high_in: int, low_out: int, high_out: int) -> int:
    """页面投入滑条的换算。两端取配置，中间按比例截断。"""
    if value == low_in:
        return low_out
    if value == high_in or high_in == low_in:
        return high_out
    return math.trunc(low_out + (value - low_in) * (high_out - low_out) / (high_in - low_in))


def signature(body: Dict[str, Any], open_id: str, sign_key: str) -> str:
    """按字段名排序拼接非空值，再用 openId 和 sessionSignKey 做 MD5。"""
    pairs: Dict[str, str] = {}
    for name, value in body.items():
        if value is None or value == "":
            continue
        if isinstance(value, (dict, list)):
            pairs[name] = compact(value)
        else:
            pairs[name] = str(value)
    joined = "".join(name + pairs[name] for name in sorted(pairs))
    raw = f"{open_id}[{sign_key}{joined}{sign_key}]{open_id}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def times_limit() -> int:
    return assist_limit("NYGF_ASSIST_TIMES", DEFAULT_ASSIST_TIMES)


def assist_full(code: str) -> bool:
    return _assisted.get(code, 0) >= times_limit()


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str) -> None:
    _assisted[code] = max(_assisted.get(code, 0), times_limit())


def pack_code(open_id: str, item_id: str, task_id: str = NYGF_ASSIST_TASK) -> str:
    """openId、对方助力任务的 itemId、taskId。完成助力时要这三项。"""
    return "|".join([str(open_id or "").strip(), str(item_id or "").strip(), str(task_id or NYGF_ASSIST_TASK)])


def split_code(code: str) -> Tuple[str, str, str]:
    parts = str(code or "").split("|")
    open_id = parts[0].strip() if parts else ""
    item_id = parts[1].strip() if len(parts) > 1 else ""
    task_id = parts[2].strip() if len(parts) > 2 and parts[2].strip() else NYGF_ASSIST_TASK
    return open_id, item_id, task_id


def direct_codes() -> List[str]:
    """分享链接取出 openId、itemId、taskId。裸码按 openId|itemId|taskId。"""
    raw = os.environ.get("NYGF_ASSIST_CODE", "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for url in re.findall(r"https?://\S+", raw, re.I):
        found = {}
        for name in ("openId", "itemId", "taskId"):
            matched = re.search(name + r"=([^&#\s]+)", url, re.I)
            if matched:
                found[name.lower()] = unquote(matched.group(1))
        if found.get("openid") and found.get("itemid"):
            add(pack_code(found["openid"], found["itemid"], found.get("taskid") or NYGF_ASSIST_TASK))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and not re.search(r"(?:openId|itemId|taskId)=", text, re.I):
            add(text)
    return codes


def assist_targets(pin: str, help_owner: bool, first_pin: str) -> List[Tuple[str, str]]:
    """第一个号助力好友，后面的号助力第一个号，再按指定 pin 和指定助力码。不助力自己。"""
    cache = load_invite_cache(INVITE_CACHE)
    by_code = {code: owner for owner, code in cache.items()}
    chosen: List[Tuple[str, str]] = []
    seen = set()
    own = split_code(cache.get(pin, ""))[0]

    def add(label: str, code: str) -> None:
        code = (code or "").strip()
        target = split_code(code)[0]
        if not code or code in seen or (own and target == own) or assist_full(code):
            return
        seen.add(code)
        chosen.append((label, code))

    if help_owner:
        from author_tasks import author_code

        add("好友", author_code())
    elif first_pin and first_pin != pin:
        add(first_pin, cache.get(first_pin, ""))
    for priority in assist_priority("NYGF_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(priority, cache.get(priority, ""))
    for code in direct_codes():
        add(by_code.get(code, code), code)
    return chosen


def reward_split(rows: Any) -> Tuple[int, int]:
    """rewardType 3 或名称是京豆计京豆，1 或名称是能源计能源。"""
    beans = 0
    energy = 0
    if not isinstance(rows, list):
        return beans, energy
    for row in rows:
        if not isinstance(row, dict):
            continue
        amount = float_int(row.get("rewardAmount"))
        if amount <= 0:
            amount = float_int(row.get("rewardValue"))
        name = str(row.get("rewardName") or "")
        kind = float_int(row.get("rewardType"))
        if name == "京豆" or kind == BEAN_TYPE:
            beans += amount
        elif name == "能源" or kind == ENERGY_TYPE:
            energy += amount
    return beans, energy


def task_items(task: Dict[str, Any]) -> List[Dict[str, Any]]:
    ext = task.get("ext") if isinstance(task.get("ext"), dict) else {}
    found: List[Dict[str, Any]] = []
    for value in ext.values():
        if not isinstance(value, list):
            continue
        for row in value:
            if isinstance(row, dict) and row.get("itemId"):
                found.append(row)
    return found


def item_done(item: Dict[str, Any]) -> bool:
    return str(item.get("status") or "") == "2"


class Workshop:
    def __init__(self, cookie: str):
        apply_device(self)
        self.cookie = cookie
        self.beans = carried_earnings()[0]
        self.activity_id = 0
        self.activity_no = ""
        self.token = ""
        self.open_id = ""
        self.aes_key = ""
        self.sign_key = ""
        self.key_id = ""
        self._hot = 0
        self._bridge: Optional[EdgeBridge] = None

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None

    def run(self, pairs: Optional[List[Tuple[str, str]]] = None) -> None:
        ready = False
        try:
            self.prepare()
            ready = True
            self.remember_assist()
            self.assist_many(pairs or [])
            self.sign_in()
            self.tasks()
            try:
                self.produce()
            except ApiError as exc:
                print(exc)
        finally:
            self.close()
            if ready:
                print(f"账号收益：京豆🥔 x{self.beans}")
                save_script_earnings(self.cookie, self.beans)

    def own_assist(self) -> Tuple[str, str]:
        """自己的邀请任务。itemId 在 assistTaskDetail，完成别人的助力时要用对方的这一项。"""
        listed = self._read("POST", "/jdInteractive/task/list", {"channelPinned": False})
        groups = listed.get("groups") if isinstance(listed, dict) else None
        if not isinstance(groups, list):
            return "", ""
        for group in groups:
            if not isinstance(group, dict):
                continue
            for task in group.get("tasks") or []:
                if not isinstance(task, dict) or str(task.get("taskType") or "") != "assist":
                    continue
                ext = task.get("ext") if isinstance(task.get("ext"), dict) else {}
                detail = ext.get("assistTaskDetail") if isinstance(ext.get("assistTaskDetail"), dict) else {}
                item_id = str(detail.get("itemId") or "")
                task_id = str(task.get("taskId") or NYGF_ASSIST_TASK)
                return item_id, task_id
        return "", ""

    def remember_assist(self) -> None:
        """记下自己的 openId 和邀请任务。缓存里只有 openId 时补上任务号，已有完整的不覆盖。"""
        item_id, task_id = self.own_assist()
        packed = pack_code(self.open_id, item_id, task_id) if item_id else ""
        cached = load_invite_cache(INVITE_CACHE).get(self.profile.pt_pin, "")
        if "|" in cached:
            note_invite_code(INVITE_CACHE, self.profile.pt_pin)
            return
        if packed:
            note_invite_code(INVITE_CACHE, self.profile.pt_pin, packed, replace=True)

    def assist_one(self, code: str) -> Tuple[str, str, int]:
        """返回状态、文案和这次助力人拿到的能源。addByOpenId 为 true 还不算成功。"""
        open_id, item_id, task_id = split_code(code)
        if not open_id or not item_id:
            return "fail", "没有对方的助力任务", 0
        added = self._read("POST", "/friends/addByOpenId", {"friendOpenId": open_id})
        if added is not True:
            message = ""
            if isinstance(added, dict):
                message = str(added.get("message") or added.get("msg") or "")
            return "fail", message or "加好友失败", 0
        done = self._read(
            "POST",
            "/jdInteractive/task/complete",
            {"itemId": item_id, "taskId": str(task_id)},
        )
        if not isinstance(done, dict) or done.get("success") is not True or str(done.get("taskType") or "") != "assist":
            message = ""
            if isinstance(done, dict):
                message = str(done.get("message") or done.get("msg") or "")
            if any(word in message for word in ("上限", "足够", "次数已", "已达")):
                return "full", message or "助力次数用完啦", 0
            if any(word in message for word in ("已经", "助力过", "已助力")):
                return "done", message or "已帮好友助力过了", 0
            return "fail", message or "助力没有记上", 0
        _beans, energy = reward_split(done.get("rewards"))
        return "ok", "已完成", energy

    def _note_author(self, label: str, status: str, reason: str) -> None:
        if label != "好友":
            return
        from author_tasks import note_author_assist

        note_author_assist("能源工坊", self.profile.pt_pin, status, reason)

    def assist_many(self, pairs: List[Tuple[str, str]]) -> None:
        for label, code in pairs:
            if assist_full(code):
                continue
            if self.open_id and split_code(code)[0] == self.open_id:
                print(f"助力 {label}：是自己，跳过")
                self._note_author(label, "self", "是自己，跳过")
                continue
            try:
                status, message, energy = self.assist_one(code)
            except HotSkip:
                raise
            except ApiError as exc:
                print(f"助力 {label}：{exc}")
                self._note_author(label, "fail", str(exc))
                continue
            if status == "ok":
                note_assisted(code)
                if energy:
                    print(f"助力 {label}：能源 x{energy}")
                else:
                    print(f"助力 {label}：已完成")
                self._note_author(label, "ok", "已完成")
                continue
            if status == "full":
                note_assist_full(code)
            print(f"助力 {label}：{message}")
            self._note_author(label, status, message)

    def prepare(self) -> None:
        self._bridge = EdgeBridge(self.user_agent, PAGE, headless="接口会被判定为失败")
        info = self._read("GET", f"/activity/getActivityInfo?containerId={CONTAINER_ID}", encrypt=False)
        activity = info if isinstance(info, dict) else {}
        self.activity_id = float_int(activity.get("activityId"))
        self.activity_no = str(activity.get("activityNo") or "")
        if not self.activity_id or not self.activity_no:
            raise ApiError("活动信息获取失败")
        code = self._isv_token()
        logged = self._read("POST", "/user/login", self._login_body(code), encrypt=False)
        if not isinstance(logged, dict):
            raise ApiError("登录失败")
        crypto = logged.get("crypto") if isinstance(logged.get("crypto"), dict) else {}
        self.token = str(logged.get("token") or "")
        self.open_id = str(logged.get("openId") or "")
        self.aes_key = str(crypto.get("sessionAesKey") or "")
        self.sign_key = str(crypto.get("sessionSignKey") or "")
        self.key_id = str(crypto.get("keyId") or "")
        if not self.token or not self.open_id or len(self.aes_key) != 16 or not self.sign_key or not self.key_id:
            raise ApiError("登录失败")
        self.close()

    def _login_body(self, code: str) -> Dict[str, Any]:
        model = str(getattr(self, "profile").d_model or "-1")
        device_id = str(self.uuid or "-1")
        device = {
            "model": model,
            "uuid": device_id,
            "client": "h5",
            "clientVersion": "-1",
            "envInfo": "",
            "jsVersion": "-1",
            "referer": PAGE,
        }
        return {
            "activityId": self.activity_id,
            "activityUrlId": 0,
            "activityNo": self.activity_no,
            "code": code,
            "device": compact(device),
            "phoneModel": model,
            "deviceId": device_id,
            "referer": PAGE,
            "envInfo": "",
            "jsVersion": "-1",
        }

    def _isv_token(self) -> str:
        body = json.dumps({"url": ISV_URL, "id": ""}, separators=(",", ":"))
        plain = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": "wh5",
            "clientVersion": "1.0.0",
            "appid": "babelh5",
        }
        token = self._token_from(plain)
        if token:
            return token
        client = "apple"
        version = self.profile.client_version or "10.1.4"
        device = self.uuid or "".join(random.choice("0123456789abcdef") for _ in range(40))
        stamp = str(int(time.time() * 1000))
        raw = "&".join(
            [
                "functionId=isvObfuscator",
                f"body={body}",
                f"uuid={device}",
                f"client={client}",
                f"clientVersion={version}",
                f"st={stamp}",
                "sv=111",
                SIGN_KEY,
            ]
        )
        signed = {
            "functionId": "isvObfuscator",
            "body": body,
            "client": client,
            "clientVersion": version,
            "uuid": device,
            "st": stamp,
            "sv": "111",
            "sign": hashlib.md5(raw.encode("utf-8")).hexdigest(),
        }
        token = self._token_from(signed)
        if token:
            return token
        raise ApiError("登录票获取失败")

    def _token_from(self, form: Dict[str, str]) -> str:
        if self._bridge is None:
            raise ApiError("登录票获取失败")
        posted = pool.attempt(
            lambda: self._bridge.browser_post(
                "https://api.m.jd.com/client.action?functionId=isvObfuscator",
                form,
                self.cookie,
            ),
            watch_hot=True,
        )
        text = str(posted.get("text") or "")
        if int(posted.get("status") or 0) != 200 or not text:
            return ""
        try:
            data = json.loads(text)
        except ValueError:
            return ""
        if not isinstance(data, dict):
            return ""
        token = str(data.get("token") or "")
        nested = data.get("data")
        if not token and isinstance(nested, dict):
            token = str(nested.get("token") or "")
        if token.startswith("AA"):
            return token
        return ""

    def sign_in(self) -> None:
        info = self._read("POST", "/sign/info", {})
        if not isinstance(info, dict):
            raise ApiError("签到查询失败")
        if info.get("todaySigned"):
            print("签到：已完成")
            return
        signed = self._read("POST", "/sign/doSign", {})
        beans, _energy = reward_split(signed.get("rewards") if isinstance(signed, dict) else None)
        self._show("签到", beans, 0)

    def tasks(self) -> None:
        listed = self._read("POST", "/jdInteractive/task/list", {"channelPinned": True})
        groups = listed.get("groups") if isinstance(listed, dict) else None
        if not isinstance(groups, list):
            raise ApiError("任务列表获取失败")
        for group in groups:
            if not isinstance(group, dict):
                continue
            for task in group.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                try:
                    self._one_task(task)
                except HotSkip:
                    raise
                except ApiError as exc:
                    print(exc)

    def _one_task(self, task: Dict[str, Any]) -> None:
        name = str(task.get("taskName") or "任务")
        kind = str(task.get("taskType") or "")
        if task.get("completionFlag"):
            return
        limit = max(float_int(task.get("assignmentTimesLimit")), 1)
        done = float_int(task.get("completionCnt"))
        if done >= limit:
            return
        if kind == "assist":
            print(f"跳过 {name}：需要好友")
            return
        if kind == "online_duration":
            minutes = float_int((task.get("taskOptions") or {}).get("onlineMinutes")) or 30
            print(f"跳过 {name}：需要在线{minutes}分钟")
            return
        if kind == "join_race":
            print(f"跳过 {name}：需要赛车")
            return
        if kind != "browse_channel":
            print(f"跳过 {name}：{kind or '未知类型'}")
            return
        pending = [item for item in task_items(task) if not item_done(item)]
        if not pending:
            print(f"{titled('浏览', name)}：已完成")
            return
        wait = max(float_int((task.get("ext") or {}).get("waitDuration")), 1)
        task_id = float_int(task.get("taskId"))
        for item in pending:
            if done >= limit:
                break
            item_id = str(item.get("itemId") or "")
            label = str(item.get("title") or name)
            title = f"{titled('浏览', label)}({done + 1}/{limit})"
            received = self._read(
                "POST",
                "/jdInteractive/task/receive",
                {"itemId": item_id, "taskId": task_id},
            )
            if not isinstance(received, dict) or received.get("success") is False:
                message = ""
                if isinstance(received, dict):
                    message = str(received.get("message") or "")
                print(f"{title}失败: {message or '领取失败'}")
                continue
            url = str(item.get("url") or "")
            open_venue(url, self.user_agent, self.cookie, PAGE, 20)
            pause(wait + 2, label)
            finished = self._read(
                "POST",
                "/jdInteractive/task/complete",
                {"itemId": item_id, "taskId": task_id},
            )
            if not isinstance(finished, dict) or finished.get("success") is False:
                message = ""
                if isinstance(finished, dict):
                    message = str(finished.get("message") or "")
                print(f"{title}失败: {message or '完成失败'}")
                continue
            beans, energy = reward_split(finished.get("rewards"))
            self._show(title, beans, energy)
            done += 1

    def produce(self) -> None:
        self._claim_parts()
        status = self._read("POST", "/workshop/status", {})
        user = self._read("POST", "/user/getUserInfo", {})
        if not isinstance(status, dict) or not isinstance(user, dict):
            raise ApiError("工坊状态获取失败")
        running = self._running(status)
        if running is not None:
            left = float_int(running.get("remainingSeconds"))
            print(f"造零件：进行中，剩余{left}秒")
            return
        config = status.get("currentLevelConfig") if isinstance(status.get("currentLevelConfig"), dict) else {}
        low_in = float_int(config.get("minProductionInputPoints"))
        high_in = float_int(config.get("maxProductionInputPoints"))
        if high_in <= 0:
            print("造零件：已完成")
            return
        score = float_int(user.get("score"))
        if score < low_in:
            print(f"造零件：能源不足，当前{score}")
            return
        points = min(score, high_in)
        low_parts = float_int(config.get("minProductionOutputParts"))
        high_parts = float_int(config.get("maxProductionOutputParts"))
        low_seconds = 60 * float_int(config.get("minProductionDurationMinutes"))
        high_seconds = 60 * float_int(config.get("maxProductionDurationMinutes"))
        parts = scale(points, low_in, high_in, low_parts, high_parts)
        seconds = scale(points, low_in, high_in, low_seconds, high_seconds)
        usage = status.get("dailyUsage") if isinstance(status.get("dailyUsage"), dict) else {}
        pulse_left = max(
            float_int(usage.get("dailyPulseAcceleratorOutputLimit")) - float_int(usage.get("pulseAcceleratorOutput")),
            0,
        )
        pulse_cap = float_int(config.get("pulseAcceleratorOutput"))
        pulse = pulse_cap if pulse_left >= pulse_cap else pulse_left
        part_left = float_int(usage.get("dailyPartOutputLimit")) - float_int(usage.get("partsOutput"))
        if part_left <= 0:
            print("造零件：已完成")
            return
        started = self._read(
            "POST",
            "/workshop/startProduction",
            {
                "expectedPartsOutput": parts,
                "expectedProductionDurationSeconds": seconds,
                "expectedPulseAcceleratorOutput": pulse,
                "inputPoints": points,
                "productionAccelerator10Count": 0,
                "productionAccelerator5Count": 0,
            },
        )
        made = float_int(started.get("theoreticalPartsOutput")) if isinstance(started, dict) else 0
        if made <= 0:
            made = parts
        print(f"造零件：零件 x{made}")

    def _claim_parts(self) -> None:
        claimed = self._read("POST", "/workshop/productionRewards", {})
        rows = claimed if isinstance(claimed, list) else []
        if isinstance(claimed, dict):
            nested = claimed.get("rewards") or claimed.get("list") or claimed.get("items")
            rows = nested if isinstance(nested, list) else []
        beans, _energy = reward_split(rows)
        parts = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("rewardName") or "") == "零件" or float_int(row.get("rewardType")) == 2:
                parts += float_int(row.get("rewardAmount") or row.get("parts"))
        if beans:
            self._show("领取零件", beans, 0)
        elif parts:
            print(f"领取零件：零件 x{parts}")
        elif rows:
            print("领取零件：已完成")

    def _running(self, status: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for key in ("activeProduction", "latestProduction"):
            row = status.get(key)
            if not isinstance(row, dict):
                continue
            if row.get("finished") is False and float_int(row.get("remainingSeconds")) > 0:
                return row
            if float_int(row.get("status")) == 1 and float_int(row.get("remainingSeconds")) > 0:
                return row
        return None

    def _show(self, title: str, beans: int, energy: int) -> None:
        if beans:
            self.beans += beans
            print(f"{title}：京豆🥔 x{beans}")
            return
        if energy:
            print(f"{title}：能源 x{energy}")
            return
        print(f"{title}：已完成")

    def _headers(self, body: Optional[Dict[str, Any]], encrypt: bool) -> Dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://pro.m.jd.com",
            "Referer": PAGE,
            "Content-Type": "application/json",
        }
        if self.token:
            headers["Authorization"] = self.token
        if encrypt:
            if not self.open_id or not self.sign_key or body is None:
                raise ApiError("登录状态失效")
            headers["X-GM-SIGNATURE"] = signature(body, self.open_id, self.sign_key)
        return headers

    def _seal(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        iv = "".join(secrets.choice(ALPHABET) for _ in range(16))
        nonce = secrets.token_hex(16)
        stamp = int(time.time())
        return {
            "keyId": self.key_id,
            "requestIv": iv,
            "nonce": nonce,
            "timestamp": stamp,
            "key": aes_box(compact(payload), self.aes_key, iv, False),
        }

    def _open(self, data: Dict[str, Any]) -> Any:
        inner = data.get("data")
        if not isinstance(inner, dict):
            return inner
        iv = inner.get("responseIv")
        key = inner.get("key")
        if not isinstance(iv, str) or not isinstance(key, str) or not key:
            return inner
        plain = aes_box(key, self.aes_key, iv, True)
        if not plain:
            return None
        return json.loads(plain)

    def _read(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, encrypt: bool = True) -> Any:
        url = HOST + path
        payload = payload or {}
        for _ in range(6):
            body = self._seal(payload) if encrypt else payload
            headers = self._headers(body if encrypt else None, encrypt)
            raw = compact(body).encode("utf-8") if method != "GET" else b""
            kwargs: Dict[str, Any] = {"headers": headers, "timeout": 20, "plain": True}
            if method != "GET":
                kwargs["data"] = raw
            response = pool.request(method.lower(), url, **kwargs)
            text = getattr(response, "text", "") or ""
            try:
                data = json.loads(text or "{}")
            except ValueError as exc:
                raise ApiError(f"{path}失败: 返回不是 JSON") from exc
            if not isinstance(data, dict):
                raise ApiError(f"{path}失败: 返回不是 JSON")
            try:
                opened = self._open(data) if encrypt else data.get("data")
            except (ApiError, ValueError) as exc:
                raise ApiError(f"{path}解密失败: {exc}") from exc
            shown = compact(opened) if opened is not None else text
            if "火爆" in shown or "火爆" in text:
                self._hot += 1
                print(f"活动火爆（连续 {self._hot}/{HOT_LIMIT}）")
                if self._hot >= HOT_LIMIT:
                    raise HotSkip(f"连续火爆 {HOT_LIMIT} 次，跳过当前账号")
                pool.refresh("活动火爆，更换代理")
                time.sleep(5)
                continue
            self._hot = 0
            code = data.get("code")
            if code not in (200, "200", None):
                message = str(data.get("message") or "失败")
                raise ApiError(f"{path}失败: {message}", code, data)
            return opened if opened is not None else data
        raise ApiError(f"{path}失败")


def main() -> None:
    notify(
        "第一个号助力好友，后面的号助力第一个号",
        "环境变量 NYGF_ASSIST_TIMES：每个助力码最多被助力的次数。不填则 10 次。",
        "环境变量 NYGF_ASSIST_PRIORITY：被助力的 pt_pin，用 & 或逗号分隔。不填则用 JD_ASSIST_PIN。排在好友或第一个号后面。",
        "环境变量 NYGF_ASSIST_CODE：直接指定的助力码，用 & 或逗号分隔。也可以贴带 openId 的分享链接。排在优先 pin 之后。",
    )
    accounts = ready_accounts()
    if not accounts:
        raise NoAccounts()
    warn_missing_priority(assist_priority("NYGF_ASSIST_PRIORITY"), INVITE_CACHE)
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

        pairs = assist_targets(name, index == 1 and author_open("能源工坊", True), first_pin)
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
                lambda cookie=cookie, pairs=pairs: Workshop(cookie).run(pairs),
                retry_reason="准备重试该账号",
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
