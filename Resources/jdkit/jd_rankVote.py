# -*- coding: utf-8 -*-
'''
new Env('排行榜做任务');
35 16 * * * jd_rankVote.py
版本：20261203
'''
"""
排行榜做任务，做完后投票。

数据来自抓包 排行榜.har、排行榜投票2.har。
浏览任务按剩余次数一轮做完。每个商品只能做一次，做完换列表里的下一项。好物是广告任务，用 adTaskLinkList 里的商品、店铺和链接类型，一次只给一个，做完再拉面板。这条广告结束了就换下一条，次数上限只增不减。等待不少于 6.5 秒，页面要求更长时按返回的秒数等，读秒见 utils/task_browse.py。
访问小组件只领一次就会完成。任务面板和领取都走频道页，领取时 Referer 带上任务里的小组件频道。点击榜单卡片先领取，再按上限重复上报。
邀请好友不做。任务做完后按频道页本期 tournamentProducts 投票，这个商品到上限就换下一个。
投票奖品名称正好是京豆才计入。
环境变量：JD_COOKIE、JD_PROXY_API。
"""

import re
import time
from typing import Any, Dict, List, Optional

import requests

from account_common import carried_earnings, current_profile, run_entry, run_main, save_script_earnings
from proxy_pool import HotSkip, ProxyError, pool
from edge_bridge import ApiError
from task_browse import first_text, seconds_in
from task_common import compact, float_int

API = "https://api.m.jd.com/client.action"
REFERER = "https://pro.m.jd.com/mall/active/4JRfHorUDXgL77E9YdNxSCNMKwkJ/index.html"
APPID = "newrank_action"
CHANNEL_PAGE = (
    "https://pro.m.jd.com/mall/active/2AtWT3nUsYKt9uXycPVMG8XAM9fA/index.html"
    "?queryType=1&fromName=phbpd&channelScene=1"
)
RANK_PAGE = (
    "https://pro.m.jd.com/mall/active/4JRfHorUDXgL77E9YdNxSCNMKwkJ/index.html"
    "?queryType=1&sessionOrder={tournament}&rankType=13&pageNum=1"
)

DEFAULT_BROWSE_SECONDS = 6.5
AFTER_RECEIVE_SECONDS = 1
TASK_GAP_SECONDS = 2
CLICK_GAP_SECONDS = 1
VOTE_GAP_SECONDS = 1.5
VOTE_FAST_SECONDS = 2
MAX_PASSES = 3
MAX_VOTES = 200


SECOND_RE = r'"second"\s*:\s*(\d+)'


def post(
    function_id: str,
    body: Dict[str, Any],
    cookie: str,
    slim: bool = False,
    referer: str = "",
) -> Optional[Dict[str, Any]]:
    profile = current_profile()
    if slim:
        form = {
            "functionId": function_id,
            "appid": APPID,
            "body": compact(body),
        }
    else:
        form = {
            "functionId": function_id,
            "appid": APPID,
            "body": compact(body),
            "client": "apple",
            "clientVersion": profile.client_version,
        }
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": profile.user_agent,
        "Referer": referer or REFERER,
        "Cookie": cookie,
    }
    try:
        resp = pool.post(API, data=form, headers=headers, timeout=12)
    except (HotSkip, ProxyError):
        raise
    except requests.RequestException as exc:
        print(f"{function_id} 请求异常：{exc}")
        return None
    try:
        data = resp.json()
    except ValueError:
        print(f"{function_id} 响应不是 JSON")
        return None
    if not isinstance(data, dict):
        print(f"{function_id} 响应格式异常")
        return None
    return data


def fetch_text(url: str) -> str:
    profile = current_profile()
    headers = {
        "User-Agent": profile.user_agent,
        "Referer": REFERER,
        "Cookie": current_cookie(),
    }
    try:
        # 频道页和榜单页正文里会嵌楼层自己的「活动太火爆了」，只用来读场次和商品。
        resp = pool.get(url, headers=headers, timeout=20, watch_hot=False)
    except (HotSkip, ProxyError):
        raise
    except requests.RequestException as exc:
        print(f"打开页面失败：{exc}")
        return ""
    if resp.status_code != 200:
        print(f"打开页面 HTTP {resp.status_code}")
        return ""
    return resp.text or ""


def task_panel() -> Optional[Dict[str, Any]]:
    # 金榜页的面板不带小组件。频道页 babelChannel=ttt1 的面板里，小组件在第一条。
    data = post(
        "query_TaskPanelList",
        {"callerApp": "noteRanking", "channel": "noteRanking", "queryType": "1"},
        current_cookie(),
        referer=CHANNEL_PAGE + "&babelChannel=ttt1",
    )
    if not data or not data.get("success") or not isinstance(data.get("result"), dict):
        return None
    result = data["result"]
    tasks = result.get("taskList") or []
    if not isinstance(tasks, list):
        tasks = []
    return {
        "remainVotes": float_int(result.get("userRemainVotes")),
        "taskList": [task for task in tasks if isinstance(task, dict)],
    }


def task_name(task: Dict[str, Any]) -> str:
    return first_text(task, "taskName", default="任务").strip()


def task_id(task: Dict[str, Any]) -> str:
    return str(task.get("encryptAssignmentId") or "")


def result_of(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not data or not data.get("success"):
        return {}
    result = data.get("result")
    return result if isinstance(result, dict) else {}


def result_code(data: Optional[Dict[str, Any]]) -> str:
    code = result_of(data).get("code")
    if code is None:
        return ""
    return str(code)


def task_message(data: Optional[Dict[str, Any]]) -> str:
    if not isinstance(data, dict):
        return ""
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    return str(result.get("msg") or data.get("message") or data.get("msg") or "")


def already_done(data: Optional[Dict[str, Any]]) -> bool:
    message = task_message(data)
    return "已经做过" in message or "任务已结束" in message


def browse_pair(task: Dict[str, Any], index: int) -> Optional[tuple]:
    """同一个下标的商品和跳转。跳转只有一条时，后面的商品继续用这一条。"""
    items = task.get("itemIdList")
    if not isinstance(items, list) or index >= len(items):
        return None
    item_id = str(items[index] or "")
    jumps = task.get("jumpUrlList")
    jump_url = ""
    if isinstance(jumps, list) and jumps:
        if index < len(jumps):
            jump_url = str(jumps[index] or "")
        elif len(jumps) == 1:
            jump_url = str(jumps[0] or "")
    return item_id, jump_url


def task_by_id(assignment_id: str) -> Optional[Dict[str, Any]]:
    """重新拉面板里的这一条。面板失败返回 None，列表里没有返回空字典。"""
    panel = task_panel()
    if panel is None:
        return None
    for task in panel["taskList"]:
        if task_id(task) == assignment_id:
            return task
    return {}


def ad_extra(link: Dict[str, Any]) -> Dict[str, Any]:
    extra: Dict[str, Any] = {"adTask": True}
    for key in ("linkType", "shopId", "skuId"):
        if link.get(key) not in (None, ""):
            extra[key] = link.get(key)
    return extra


def task_link(task: Dict[str, Any], index: int) -> Optional[tuple]:
    """广告任务用 adTaskLinkList。普通浏览仍用 itemIdList 和 jumpUrlList。"""
    links = task.get("adTaskLinkList") if task.get("adTask") else None
    if isinstance(links, list) and index < len(links) and isinstance(links[index], dict):
        link = links[index]
        return str(link.get("itemId") or ""), str(link.get("jumpUrl") or ""), ad_extra(link)
    pair = browse_pair(task, index)
    if pair is None:
        return None
    return pair[0], pair[1], {}


def unseen_pair(task: Dict[str, Any], seen: set) -> Optional[tuple]:
    count = 0
    links = task.get("adTaskLinkList") if task.get("adTask") else None
    if isinstance(links, list):
        count = len(links)
    items = task.get("itemIdList")
    if isinstance(items, list):
        count = max(count, len(items))
    for index in range(count):
        link = task_link(task, index)
        if link is not None and (link[0], link[1]) not in seen:
            return link
    return None


def browse_seconds(data: Optional[Dict[str, Any]]) -> float:
    """页面给的秒数。6 秒任务以前固定等 6.5 秒才能上报成功，这里不少于这个数。"""
    info = result_of(data).get("doTaskInfo") or {}
    text = first_text(info, "toUrl")
    return float(seconds_in(text, DEFAULT_BROWSE_SECONDS, SECOND_RE, least=DEFAULT_BROWSE_SECONDS))


def do_task(
    task: Dict[str, Any],
    action_type: str,
    item_id: str = "",
    jump_url: str = "",
    with_task_type: bool = False,
    extra: Optional[Dict[str, Any]] = None,
    referer: str = "",
) -> Optional[Dict[str, Any]]:
    body = {
        "callerApp": "noteRanking",
        "channel": "noteRanking",
        "encryptAssignmentId": task.get("encryptAssignmentId"),
        "itemId": item_id,
        "jumpUrl": jump_url,
        "actionType": action_type,
    }
    if extra:
        body.update(extra)
    # 浏览任务领取和上报都带 taskType，和原先能上报成功的请求一致。
    if with_task_type or action_type == "0":
        body["taskType"] = str(task.get("taskType") if task.get("taskType") is not None else "0")
    return post("do_Task", body, current_cookie(), referer=referer)


def widget_referer(task: Dict[str, Any]) -> str:
    """从小组件进入时页面带 ttt173 这类频道。接口按这个频道才记完成。"""
    channels = task.get("widgetBabelChannel")
    channel = ""
    if isinstance(channels, list):
        for item in channels:
            text = str(item or "").strip()
            if text:
                channel = text
                break
    if not channel:
        channel = "ttt173"
    return CHANNEL_PAGE + "&babelChannel=" + channel


def unfinished(task: Dict[str, Any]) -> bool:
    if not task_id(task):
        return False
    if str(task.get("taskType")) == "2":
        return False
    return float_int(task.get("completionCnt")) < float_int(task.get("taskTimesLimit"))


def complete_widget(task: Dict[str, Any]) -> bool:
    name = task_name(task)
    data = do_task(task, "1", referer=widget_referer(task))
    code = result_code(data)
    info = result_of(data).get("doTaskInfo") or {}
    if code == "0" or float_int(info.get("completionCnt")) >= 1:
        print(f"小组件 {name}：已完成")
        return True
    print(f"小组件 {name}：领取失败")
    return False


def complete_clicks(task: Dict[str, Any]) -> bool:
    name = task_name(task)
    limit = float_int(task.get("taskTimesLimit"))
    done = float_int(task.get("completionCnt"))
    started = do_task(task, "1")
    if not result_of(started) and not (started or {}).get("success"):
        print(f"点击 {name}({done}/{limit})：领取失败")
        return False
    for _ in range(max(limit - done, 0)):
        time.sleep(CLICK_GAP_SECONDS)
        data = do_task(task, "0")
        info = result_of(data).get("doTaskInfo") or {}
        if result_code(data) != "0":
            print(f"点击 {name}({done}/{limit})：上报失败")
            return False
        done = float_int(info.get("completionCnt"), done + 1)
        print(f"点击 {name}({done}/{limit})：已完成")
        if done >= limit:
            break
    return done >= limit


def complete_browse(task: Dict[str, Any]) -> bool:
    """多次任务一轮做完。做完一个商品就换下一个。当前列表用完再拉面板，好物任务一次只给一个。"""
    name = task_name(task)
    assignment = task_id(task)
    limit = float_int(task.get("taskTimesLimit"))
    done = float_int(task.get("completionCnt"))
    seen: set = set()
    empty_reloads = 0
    while done < limit:
        pair = unseen_pair(task, seen)
        if pair is None:
            if empty_reloads >= 2:
                print(f"浏览 {name}({done}/{limit})：没有更多商品")
                return False
            if empty_reloads:
                time.sleep(TASK_GAP_SECONDS)
            empty_reloads += 1
            latest = task_by_id(assignment)
            if latest is None:
                print(f"浏览 {name}({done}/{limit})：获取任务面板失败")
                return False
            if not latest:
                print(f"浏览 {name}({done}/{limit})：没有更多商品")
                return False
            task = latest
            fresh_limit = float_int(task.get("taskTimesLimit"), limit)
            if fresh_limit > limit:
                limit = fresh_limit
            done = max(done, float_int(task.get("completionCnt"), done))
            continue
        empty_reloads = 0
        item_id, jump_url, extra = pair
        seen.add((item_id, jump_url))
        received = do_task(task, "1", item_id, jump_url, with_task_type=True, extra=extra)
        if already_done(received):
            print(f"浏览 {name}：{task_message(received) or '这个商品做过了'}，换下一个")
            continue
        code = result_code(received)
        if code == "0":
            info = result_of(received).get("doTaskInfo") or {}
            reported = float_int(info.get("completionCnt"), done + 1)
            done = reported if reported > done else done + 1
            print(f"浏览 {name}({done}/{limit})：已完成")
            time.sleep(TASK_GAP_SECONDS)
            continue
        if code != "1":
            print(f"浏览 {name}({done}/{limit})：领取失败 {task_message(received)}".rstrip())
            return False
        time.sleep(AFTER_RECEIVE_SECONDS)
        wait = browse_seconds(received)
        print(f"浏览 {name}：等待{wait:g}秒")
        time.sleep(wait)
        finished = do_task(task, "0", item_id, jump_url, with_task_type=True, extra=extra)
        if already_done(finished):
            print(f"浏览 {name}：{task_message(finished) or '这个商品做过了'}，换下一个")
            continue
        info = result_of(finished).get("doTaskInfo") or {}
        if result_code(finished) != "0":
            print(f"浏览 {name}({done}/{limit})：上报失败 {task_message(finished)}".rstrip())
            return False
        reported = float_int(info.get("completionCnt"), done + 1)
        done = reported if reported > done else done + 1
        print(f"浏览 {name}({done}/{limit})：已完成")
        time.sleep(TASK_GAP_SECONDS)
    return done >= limit


def complete_task(task: Dict[str, Any]) -> bool:
    name = task_name(task)
    custom = str(task.get("customTaskType") or "")
    task_type = str(task.get("taskType") or "")
    if "小组件" in name or custom == "1":
        return complete_widget(task)
    if custom == "2" or task_type == "0":
        return complete_clicks(task)
    if task_type == "1":
        return complete_browse(task)
    print(f"{name}：已跳过")
    return True


def tournament_id(text: str) -> str:
    """本期场次写在频道页 tournamentProducts 前面。往期落地页的场次不能拿来投。"""
    pos = text.find('"tournamentProducts"')
    window = text[max(0, pos - 3000):pos] if pos >= 0 else text
    matched = re.search(r'"tournamentId"\s*:\s*"(\d+)"', window)
    if matched:
        return matched.group(1)
    matched = re.search(r'"tournamentId"\s*:\s*"(\d+)"', text)
    return matched.group(1) if matched else ""


def vote_skus(text: str) -> List[str]:
    """频道页本期商品是 skuId。金榜页旧字段 mainSkuId 只作兜底。"""
    found: List[str] = []
    pos = text.find('"tournamentProducts"')
    block = ""
    if pos >= 0:
        start = text.find("[", pos)
        if start >= 0:
            depth = 0
            end = start
            for index, char in enumerate(text[start:], start):
                if char == "[":
                    depth += 1
                elif char == "]":
                    depth -= 1
                    if depth == 0:
                        end = index
                        break
            block = text[start:end + 1]
    for sku in re.findall(r'"skuId"\s*:\s*"(\d+)"', block):
        if sku not in found:
            found.append(sku)
    if found:
        return found
    for sku in re.findall(r'"mainSkuId"\s*:\s*"?(\d+)"?', text):
        if sku not in found:
            found.append(sku)
    return found


def note_vote_award(award: Dict[str, Any]) -> None:
    global _beans
    desc = str(award.get("rewardDesc") or "")
    amount = float_int(award.get("rewardValue"))
    if desc == "京豆" and amount:
        _beans += amount
        print(f"投票：京豆🥔 x{amount}")
        return
    print("投票：已完成")


def vote_all(remain: int) -> None:
    if remain <= 0:
        print("没有剩余投票")
        return
    text = fetch_text(CHANNEL_PAGE)
    tournament = tournament_id(text)
    if not tournament:
        print("没有读到投票场次")
        return
    print(f"场次：{tournament}")
    skus = vote_skus(text)
    if not skus:
        skus = vote_skus(fetch_text(RANK_PAGE.format(tournament=tournament)))
    if not skus:
        print("没有读到投票商品")
        return
    print(f"开始投票，剩余{remain}，商品{len(skus)}个")
    left = remain
    voted = 0
    for sku in skus:
        if left <= 0 or voted >= MAX_VOTES:
            break
        stalled = 0
        sku_votes = 0
        while left > 0 and stalled < 5 and sku_votes < 30 and voted < MAX_VOTES:
            data = post(
                "voteForGoldPkSku",
                {"voteSku": sku, "tournamentId": tournament},
                current_cookie(),
                slim=True,
                referer=CHANNEL_PAGE,
            )
            if data is None:
                return
            if not data.get("success"):
                code = float_int(data.get("code"), -1)
                message = str(data.get("message") or "")
                if code == 700:
                    stalled += 1
                    print("投票请求过快，稍后重试")
                    time.sleep(VOTE_FAST_SECONDS)
                    continue
                if code == 702:
                    print("这个商品投票已到上限")
                    break
                if "互动参数无效" in message:
                    print("互动参数无效，跳过该账号")
                    return
                print(f"投票失败：{message or code}")
                break
            result = data.get("result") if isinstance(data.get("result"), dict) else {}
            award = result.get("awardInfo") if isinstance(result.get("awardInfo"), dict) else {}
            note_vote_award(award)
            voted += 1
            sku_votes += 1
            new_left = float_int(result.get("userRemainVotes"), left - 1)
            stalled = 0
            if str(result.get("userVotingStatus")) == "0" or new_left <= 0:
                left = new_left
                break
            if new_left >= left:
                break
            left = new_left
            time.sleep(VOTE_GAP_SECONDS)
    print(f"投票结束，剩余{left}")


_cookie = ""
_beans = 0


def current_cookie() -> str:
    return _cookie


def run(cookie: str) -> None:
    global _cookie, _beans
    _cookie = cookie
    _beans = carried_earnings()[0]
    try:
        _run()
    finally:
        save_script_earnings(cookie, _beans)


def _run() -> None:
    failed: set = set()
    tasks: List[Dict[str, Any]] = []
    remain = 0
    for index in range(1, MAX_PASSES + 1):
        panel = task_panel()
        if panel is None:
            print("获取任务面板失败")
            break
        remain = panel["remainVotes"]
        tasks = panel["taskList"]
        pending = [
            task for task in tasks
            if unfinished(task) and task_id(task) not in failed
        ]
        if not pending:
            left = [task for task in tasks if unfinished(task)]
            if left:
                print(f"还有{len(left)}个任务没做完")
            else:
                print("任务已完成")
            break
        print(f"\n-----第{index}轮，待做{len(pending)}个，剩余投票{remain}-----")
        for task in pending:
            done = float_int(task.get("completionCnt"))
            limit = float_int(task.get("taskTimesLimit"))
            print(f"\n----{task_name(task)} {done}/{limit}")
            if not complete_task(task):
                failed.add(task_id(task))
    panel = task_panel()
    if panel is not None:
        remain = panel["remainVotes"]
        tasks = panel["taskList"]
    vote_all(remain)
    print(f"账号收益：京豆🥔 x{_beans}")


if __name__ == "__main__":
    run_entry(lambda: run_main(run, errors=(ApiError, requests.RequestException)))
