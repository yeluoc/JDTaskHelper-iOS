# -*- coding: utf-8 -*-
"""互助活动的邀请码缓存和东东农场助力顺序。导入名是 task_farm。

邀请码按 pt_pin 存在 cache 下的 json，已有的不覆盖。捕鱼助力和种豆得豆先给缺码的账号逐个取码，再排助力顺序。
东东农场不在开头集中取码，每个账号做任务时再写入缓存。
邀请码缓存：jd_mobileFarm.py（cache/farm_invite.json）、jd_jdtjnc.py（cache/jdtjnc_invite.json）、jd_byzl.py（cache/fish_invite.json）、jd_gjdzl.py（cache/ttgjd_invite.json）、jd_zddd.py（cache/plant_invite.json）、jd_jdg.py（cache/jdg_invite.json）、jd_qqg.py（cache/qqg_invite.json）、jd_nygf.py（cache/nygf_invite.json）、jd_jdpm.py（cache/auction_invite.json）、jd_sjg.py（cache/sjg_invite.json）。
农场助力顺序：原来顺序里的前 2 个号先助力好友，再按 FARM_ASSIST_PRIORITY、FARM_ASSIST_CODE，其余随机互助，只给 jd_mobileFarm.py 用。
FARM_ASSIST_PRIORITY 里的号先跑，跑的时候把助力码写入缓存。自己的优先 pin 不填时用 JD_ASSIST_PIN。
每个账号只能助力一次。FARM_ASSIST_TIMES 是每个邀请码被助力次数的上限，到了就换下一个。
捕鱼助力用同样的写法读 FISH_ASSIST_CODE 和 FISH_ASSIST_TIMES，次数自己记。
"""

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import unquote

from proxy_pool import ProxyError, pool
from account_common import DeviceProfile, account_session, check_login, run_account

# 农场每个账号每天只能助力一次，成功一次就停。
# 这个数是每个邀请码最多被助力成功的次数，不填 FARM_ASSIST_TIMES 时用它。好友、优先号和指定助力码同样受限。
DEFAULT_ASSIST_LIMIT = 35
ASSIST_PER_ACCOUNT = 1

# 这次运行里每个邀请码已经被助力成功的次数。
_assisted: Dict[str, int] = {}
# 这次运行里已经打印过助力码的账号。同一号只打印一次，失效后重取再打印。
_stated_invites: set = set()


def load_invite_cache(path: str) -> Dict[str, str]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    codes: Dict[str, str] = {}
    for pin, code in data.items():
        text = str(code or "").strip()
        if text:
            codes[str(pin)] = text
    return codes


def note_invite_code(path: str, pin: str, code: str = "", *, replace: bool = False) -> str:
    """账号运行时登记自己的助力码。缓存里已有就打印，不覆盖。没有就把这次取到的写入。"""
    pin = (pin or "").strip()
    code = (code or "").strip()
    if not pin:
        return ""
    key = (os.path.normcase(os.path.abspath(path)), pin)
    cached = "" if replace else load_invite_cache(path).get(pin, "")
    if cached:
        if key not in _stated_invites:
            print(f"已存在缓存助力码:{cached}")
            _stated_invites.add(key)
        return cached
    if not code:
        return ""
    save_invite_code(path, pin, code)
    print(f"获取助力码:{code},已记录")
    _stated_invites.add(key)
    return code


def save_invite_code(path: str, pin: str, code: str) -> None:
    data = load_invite_cache(path)
    data[pin] = code
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, path)


def split_env_list(name: str) -> List[str]:
    """&、逗号或换行分隔，去重保序。"""
    items: List[str] = []
    for chunk in re.split(r"[&,\r\n]+", os.environ.get(name, "")):
        text = unquote(chunk.strip())
        if text and text not in items:
            items.append(text)
    return items


def assist_priority(name: str) -> List[str]:
    """脚本自己的优先 pin。没填时用统一变量 JD_ASSIST_PIN。"""
    pins = split_env_list(name)
    if pins:
        return pins
    return split_env_list("JD_ASSIST_PIN")


def collect_missing_codes(
    accounts: List[DeviceProfile],
    path: str,
    collect: Callable[[DeviceProfile], None],
    **run_options: Any,
) -> None:
    """缓存里没有码的账号逐个登录取码。collect 在账号会话里执行，自己写缓存。"""
    missing = [profile for profile in accounts if profile.pt_pin not in load_invite_cache(path)]
    for index, profile in enumerate(missing, 1):
        name = profile.pt_pin
        cookie = profile.cookie
        print(f"\n======== 获取邀请码 {index}/{len(missing)}：{name} ========")
        try:
            pool.begin_account()
        except ProxyError as exc:
            print(exc)
            continue
        with account_session(profile):
            if not check_login(cookie, index, name):
                continue
            run_account(name, lambda profile=profile: collect(profile), **run_options)


def warn_missing_priority(pins: List[str], path: str) -> None:
    for pin in pins:
        if pin not in load_invite_cache(path):
            print(f"优先助力 {pin} 没有邀请码，跳过")


def assist_limit(name: str = "FARM_ASSIST_TIMES", default: int = DEFAULT_ASSIST_LIMIT) -> int:
    """每个邀请码被助力次数的上限。捕鱼助力传自己的变量名和默认值。"""
    raw = os.environ.get(name, "").strip()
    if not raw:
        value = default
    else:
        try:
            value = int(raw)
        except ValueError:
            print(f"{name}={raw} 无法识别，按 {default} 次")
            value = default
        if value < 0:
            print(f"{name}={value} 小于 0，按 {default} 次")
            value = default
    return value


def assist_full(code: str, limit: Optional[int] = None) -> bool:
    """这个邀请码被助力的次数到上限了。limit 不传就用东东农场的 FARM_ASSIST_TIMES。"""
    cap = assist_limit() if limit is None else limit
    return _assisted.get(code, 0) >= cap


def note_assisted(code: str) -> None:
    _assisted[code] = _assisted.get(code, 0) + 1


def note_assist_full(code: str, limit: Optional[int] = None) -> None:
    """接口说 TA 已经获得足够助力，后面的账号不再试。"""
    cap = assist_limit() if limit is None else limit
    _assisted[code] = max(_assisted.get(code, 0), cap)


def direct_assist_codes(name: str = "FARM_ASSIST_CODE") -> List[str]:
    """裸助力码用 &、逗号或换行分隔。分享链接先取出 inviteCode，避免链接里的 & 被拆开。"""
    raw = os.environ.get(name, "")
    codes: List[str] = []

    def add(code: str) -> None:
        text = unquote(code).strip()
        if text and text not in codes:
            codes.append(text)

    for matched in re.finditer(r"inviteCode=([^&#\s]+)", raw, re.I):
        add(matched.group(1))
    leftover = re.sub(r"https?://\S+", " ", raw, flags=re.I)
    for chunk in re.split(r"[&,\r\n]+", leftover):
        text = chunk.strip()
        if text and "inviteCode=" not in text:
            add(text)
    return codes


def assist_labels(path: str, codes: List[str]) -> Dict[str, str]:
    cache = load_invite_cache(path)
    by_code = {code: pin for pin, code in cache.items()}
    labels: Dict[str, str] = {}
    from author_tasks import author_code

    owner = author_code()
    for code in codes:
        if owner and code == owner:
            labels[code] = "好友"
        else:
            labels[code] = by_code.get(code, code)
    return labels


def plan_assist_codes(path: str, pin: str, help_author: bool, order: List[str], author_code: str = "") -> List[str]:
    """好友、优先号、指定助力码，再按随机顺序互相助力。被助力次数到上限的码不排进去。"""
    cache = load_invite_cache(path)
    chosen: List[str] = []

    def add(code: str) -> None:
        code = (code or "").strip()
        if not code or code in chosen or assist_full(code):
            return
        own = cache.get(pin, "")
        if own and code == own:
            return
        chosen.append(code)

    if help_author:
        add(author_code)
    for priority in assist_priority("FARM_ASSIST_PRIORITY"):
        if priority == pin:
            continue
        add(cache.get(priority, ""))
    for code in direct_assist_codes():
        add(code)
    if pin in order:
        start = order.index(pin)
        ring = order[start + 1 :] + order[:start]
    else:
        ring = [item for item in order if item != pin]
    for other in ring:
        add(cache.get(other, ""))
    return chosen
