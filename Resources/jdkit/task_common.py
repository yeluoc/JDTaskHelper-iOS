# -*- coding: utf-8 -*-
"""各活动共用的小工具：数字、任务字段、奖励统计和打印。导入名是 task_common。"""

import hashlib
import hmac
import json
import re
from typing import Any, Dict, Iterable, List, Tuple

import requests

from proxy_pool import HotSkip, ProxyError, pool
from edge_bridge import ApiError

BEAN = "京豆"

# 互动任务 assignmentType
TYPE_BROWSE = 1
TYPE_ADD_CART = 4
TYPE_SIGN = 5
TYPE_MEMBER = 7
TYPE_GAME = 36
TYPE_ENTRY = 10234
TYPE_WIDGET = 10338

# 互动任务 actionType
ACTION_DO = 0
ACTION_START = 1
ACTION_SCRATCH = 100


def compact(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def float_int(value: Any, default: int = 0) -> int:
    """「3.0」这样的数字也能读。"""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def money_text(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def red_amount(name: str, quantity: Any) -> float:
    """红包金额优先读名字里的「N元」，没有再用数量。"""
    matched = re.search(r"(\d+(?:\.\d+)?)\s*元", name)
    if matched:
        return float(matched.group(1))
    try:
        return float(quantity)
    except (TypeError, ValueError):
        return 0.0


def open_venue(url: str, user_agent: str, cookie: str, referer: str, timeout: float) -> None:
    """打开会场地址。打不开只打印，倒计时照等。

    会场页面正文里会嵌楼层自己的「活动太火爆了」，例如拍拍二手打开便宜包邮会场。
    这不是这次浏览接口的火爆，不因此换代理或跳过账号。
    """
    if not url.startswith("http"):
        return
    try:
        pool.get(
            url,
            headers={
                "User-Agent": user_agent,
                "Cookie": cookie,
                "Referer": referer,
            },
            timeout=timeout,
            watch_hot=False,
        )
    except (HotSkip, ProxyError):
        raise
    except requests.RequestException as exc:
        print(f"打开会场失败，继续等倒计时: {exc}")


def plain_eid(token: str) -> str:
    """把 x-api-eid-token 还原成 eid（去掉 jdd03 前缀）。

    已经用抓包核对过：token = "jdd03NKXPOE47WSIB…" 时，
    token[5:] 与真实请求里的 eid 值逐字符一致（interact_pre_executor 那条）。
    注意：只有部分接口带 eid 参数，不是所有接口都需要。
    """
    token = (token or "").strip()
    if token.startswith("jdd03"):
        return token[5:]
    return token


def titled(action: str, name: str) -> str:
    """任务名以动作开头时去掉重复，「浏览页面」打印成「浏览 页面」。"""
    rest = name.strip()
    if rest.startswith(action):
        rest = rest[len(action):].strip()
    return f"{action} {rest}" if rest else action


def js_number(value: Any) -> str:
    """按 JS 的 `"" + value` 规则转字符串。

    差异只在整数值的浮点上：JS 的 1.0 是 "1"，Python 的 str(1.0) 是 "1.0"。
    signStr 要与页面里那份 JS 算出同样的哈希，这里必须对齐。
    """
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def sign_str(body: Dict[str, Any], key: str) -> str:
    """按字段名排序后拼非空值，再用固定密钥做 HMAC-MD5。空字符串不参与，0 要参与。

    算法来自活动页 bundle 里的官方实现（`signStr=Ye(JSON.stringify(body))`）：
      1. 按 key 排序
      2. 只拼"值"，用 & 连接，键名不参与
      3. 嵌套对象/数组先 JSON.stringify
      4. null 跳过；空字符串跳过；0 和 false 要参与
      5. HMAC-MD5(key=appCode 对应的固定串) → 小写 hex
    数字格式化用 js_number()，和 JS 保持一致（1.0 要写成 "1"）。
    """
    parts: List[str] = []
    for name in sorted(body):
        if name == "signStr":
            continue
        value = body[name]
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            value = compact(value)
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, (int, float)):
            text = js_number(value)
        elif value != "":
            text = str(value)
        else:
            continue
        parts.append(text)
    message = "&".join(parts)
    return hmac.new(key.encode(), message.encode(), hashlib.md5).hexdigest()


def print_gain(title: str, beans: int) -> None:
    """单次动作的收益行：有京豆打印数量，没有打印已完成。"""
    print(f"{title}：京豆🥔 x{beans}" if beans else f"{title}：已完成")


# 互动任务 interact_executor 的返回


def biz_of(data: Dict[str, Any]) -> Tuple[int, str]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    return as_int(inner.get("bizCode"), -1), str(inner.get("bizMsg") or data.get("message") or "")


def assignment_of(data: Dict[str, Any]) -> Dict[str, Any]:
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    result = inner.get("result") if isinstance(inner.get("result"), dict) else {}
    found = result.get("assignmentResult")
    return found if isinstance(found, dict) else {}


def completion_count(data: Dict[str, Any], fallback: int) -> int:
    info = assignment_of(data).get("assignmentInfo")
    return as_int(info.get("completionCnt"), fallback) if isinstance(info, dict) else fallback


def ensure_ok(data: Dict[str, Any], label: str) -> None:
    code = str(data.get("code"))
    message = str(data.get("message") or data.get("msg") or "")
    _, biz_msg = biz_of(data)
    if "未登录" in message + biz_msg or code in {"3", "13"}:
        raise ApiError(f"未登录: {message or biz_msg or code}", data.get("code"), data)
    if code != "0":
        raise ApiError(f"{label}失败: {message or code}", data.get("code"), data)


def task_done(task: Dict[str, Any]) -> bool:
    limit = max(as_int(task.get("assignmentTimesLimit"), 1), 1)
    return bool(task.get("completionFlag")) or as_int(task.get("completionCnt")) >= limit


def shopping_items(task: Dict[str, Any]) -> List[Dict[str, Any]]:
    """status=1 是还没浏览，浏览完变成 2。"""
    rows = (task.get("ext") or {}).get("shoppingActivity") or []
    if not isinstance(rows, list):
        return []
    return [
        row
        for row in rows
        if isinstance(row, dict) and row.get("itemId") and as_int(row.get("status"), 1) == 1
    ]


def success_rewards(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """rewardsInfo.successRewards 里的每一条奖励。"""
    rewards = (result.get("rewardsInfo") or {}).get("successRewards") or {}
    rows: List[Dict[str, Any]] = []
    if not isinstance(rewards, dict):
        return rows
    for value in rewards.values():
        for row in value if isinstance(value, list) else [value]:
            if isinstance(row, dict):
                rows.append(row)
    return rows


def bean_total(rows: Iterable[Dict[str, Any]], key: str = "quantity") -> int:
    """只累计 rewardName 正好是京豆的数量。"""
    total = 0
    for row in rows:
        if str(row.get("rewardName") or "") == BEAN:
            total += as_int(row.get(key))
    return total
