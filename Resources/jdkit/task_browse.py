# -*- coding: utf-8 -*-
"""「浏览 N 秒后领奖」一类任务的共用步骤。导入名是 task_browse。

这类任务都是三步：开始或登记 → 停留页面要求的秒数 → 完成或领取。
秒数写在任务说明里（「浏览6秒」「浏览 10s」），或在开始接口返回的跳转参数里（"second":8）。
请求成功后会再等 JD_REQUEST_GAP 秒，不填则 3 秒。倒计时只补上不够的部分。

- 网页签到中心 jd_wyqdzx.py：pc_interact_doInteractiveAssignment actionType 1 开始、0 领取
- 赚话费 jd_zhf.py：dwapp_task_dwRecord 登记、dwapp_task_dwReceive 领取
- 快乐红包 jd_klhb.py：apStartTiming 开始后停留，再查任务列表交任务
- 排行榜 jd_rankVote.py：do_Task actionType 1 领取、0 上报，秒数取开始返回的 toUrl
- 摇一摇 jd_yyy.py：没有浏览任务，只用这里的返回文字
"""

import re
from typing import Any, Callable, Dict, Optional, TypeVar, Union

from account_common import pause
from edge_bridge import REQUEST_GAP_SECONDS
from task_common import bean_total

SECONDS_RE = r"(\d+)\s*秒"

Result = TypeVar("Result")


def first_text(row: Dict[str, Any], *keys: str, default: str = "") -> str:
    """按顺序取第一个非空字段转成文字，都为空时返回 default。"""
    for key in keys:
        value = row.get(key)
        if value:
            return str(value)
    return default


def seconds_in(
    text: str,
    default: Union[int, float],
    pattern: str = SECONDS_RE,
    flags: int = 0,
    least: Optional[Union[int, float]] = None,
    positive: bool = False,
) -> Union[int, float]:
    """从说明里读浏览秒数。没写用 default，positive 为真时 0 也用 default，least 是下限。"""
    matched = re.search(pattern, text or "", flags)
    seconds: Union[int, float] = int(matched.group(1)) if matched else default
    if positive and seconds <= 0:
        seconds = default
    if least is not None:
        seconds = max(seconds, least)
    return seconds


def browse_wait(seconds: int, reason: str, gap: int = REQUEST_GAP_SECONDS) -> None:
    """开始请求后已经停了 gap 秒，这里只等剩下的。"""
    extra = seconds - gap
    if extra > 0:
        pause(extra, reason)


def timed_browse(
    start: Callable[[], bool],
    seconds: int,
    finish: Callable[[], Result],
    reason: str,
    gap: int = REQUEST_GAP_SECONDS,
) -> Optional[Result]:
    """start 返回假时不等也不领，返回 None。否则等够秒数后返回 finish 的结果。"""
    if not start():
        return None
    browse_wait(seconds, reason, gap)
    return finish()


def listed_beans(rows: Any, key: str = "quantity") -> int:
    """奖励列表里 rewardName 正好是京豆的数量。不是列表或不是对象的行不计。"""
    if not isinstance(rows, list):
        return 0
    return bean_total((row for row in rows if isinstance(row, dict)), key)
