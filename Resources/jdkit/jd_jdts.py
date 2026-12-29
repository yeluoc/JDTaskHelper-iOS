# -*- coding: utf-8 -*-
'''
new Env('京东图书');
28 8 * * * jd_jdts.py
版本：20261202
'''
"""
京东图书：回答问题，答对抽取图书卡。

数据来自 Fiddler 抓包 京东图书.har（2026-12-02）。
页面 https://pro.m.jd.com/mall/active/3u1Q7ZjCfQKrRb52c623WNf3Cjz5/index.html
接口 appid=ihub_3c，发到 api.m.jd.com/client.action，不签 h5st。

1. 任务列表  3c_book_getTaskList
   答题在 taskType=10151 的 dateAnswerRecordVos。answerStatus 为 2 是已答。
   未答时题目里已有 correctAnswer，选项 correctTip 为 1 的是同一项。
2. 提交      3c_book_doTaskNoCustom
   itemId 是题目编号，itemContent 是正确选项的 answerId，answerDate 是该题日期。
   extra.answerResult 为 1 才算答对。奖品在 rewardName，这次是图书卡，不计入京豆。

商品组和榜单只是页面内容，不请求。奖池列表这次没有领取请求。
没有正确答案的题不提交。已经选过的不重复交。比今天晚的日期不答。
单题失败继续下一题。请求从活动页面里的浏览器发出。青龙需要 node、chromium、xvfb。
环境变量：JD_COOKIE。浏览器路径用 FARM_BROWSER。
"""

import datetime
from typing import Any, Dict, List, Optional, Tuple

from account_common import (
    apply_device,
    carried_earnings,
    carried_extra,
    keep_extra,
    run_entry,
    run_main,
    save_script_earnings,
)
from edge_bridge import ApiError, EdgeBridge, H5stError, page_send, request_json
from proxy_pool import pool
from task_common import BEAN, as_int, compact, money_text, print_gain

API = "https://api.m.jd.com/client.action"
PAGE_ID = "3u1Q7ZjCfQKrRb52c623WNf3Cjz5"
PAGE = "https://pro.m.jd.com/mall/active/" + PAGE_ID + "/index.html"
APPID = "ihub_3c"
TASK_LIST = "3c_book_getTaskList"
TASK_DO = "3c_book_doTaskNoCustom"
ANSWERED = 2


def result_text(data: Dict[str, Any]) -> str:
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    return str(payload.get("msg") or data.get("msg") or data.get("message") or data.get("code") or "")


def correct_option(question: Dict[str, Any]) -> Tuple[str, str]:
    answers = question.get("answers") if isinstance(question.get("answers"), list) else []
    marked = str(question.get("correctAnswer") or "")
    if marked and marked != "0":
        text = ""
        for item in answers:
            if isinstance(item, dict) and str(item.get("answerId") or "") == marked:
                text = str(item.get("content") or "")
                break
        return marked, text
    for item in answers:
        if isinstance(item, dict) and as_int(item.get("correctTip")) == 1:
            return str(item.get("answerId") or ""), str(item.get("content") or "")
    return "", ""


def question_done(day: Dict[str, Any], question: Dict[str, Any]) -> bool:
    if as_int(day.get("answerStatus")) == ANSWERED:
        return True
    if as_int(question.get("status")) == ANSWERED or as_int(question.get("lastResult")) == 1:
        return True
    return as_int(question.get("lastSelectId")) > 0


def pending_questions(tasks: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    today = datetime.date.today().isoformat()
    found: List[Dict[str, str]] = []
    for task in tasks:
        rows = task.get("dateAnswerRecordVos") if isinstance(task.get("dateAnswerRecordVos"), list) else []
        for day in rows:
            if not isinstance(day, dict):
                continue
            date = str(day.get("answerDate") or "")
            if date and date > today:
                continue
            infos = day.get("answerInfoVos") if isinstance(day.get("answerInfoVos"), list) else []
            for question in infos:
                if not isinstance(question, dict) or question_done(day, question):
                    continue
                answer_id, answer_text = correct_option(question)
                found.append(
                    {
                        "date": date,
                        "itemId": str(question.get("itemId") or question.get("topicId") or ""),
                        "name": str(question.get("name") or "答题"),
                        "answerId": answer_id,
                        "answerText": answer_text,
                    }
                )
    found.sort(key=lambda item: item["date"], reverse=True)
    return found


def progress_text(tasks: List[Dict[str, Any]]) -> str:
    for task in tasks:
        if isinstance(task.get("dateAnswerRecordVos"), list):
            return f"{as_int(task.get('finishNum'))}/{as_int(task.get('totalNum'))}"
    return ""


class BookActivity:
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        cookie = (cookie or "").strip()
        if not cookie or "pt_key=" not in cookie:
            raise ValueError("JD_COOKIE 为空，或里面没有 pt_key")
        self.cookie = cookie
        apply_device(self, user_agent)
        self.retries = max(1, retries)
        self.beans, _, _, _ = carried_earnings()
        self.cards = float(carried_extra("book_card", 0) or 0)
        self._bridge = EdgeBridge(self.user_agent, PAGE)

    def close(self) -> None:
        self._bridge.close()

    def call(self, function_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        def send(_attempt: int):
            form = {
                "appid": APPID,
                "functionId": function_id,
                "body": compact(fields),
            }
            return page_send(self._bridge, f"{API}?functionId={function_id}", form, self.cookie)

        def check(data: Dict[str, Any], _attempt: int) -> Optional[str]:
            text = result_text(data)
            if str(data.get("code")) == "13" or "未登录" in text:
                raise ApiError("未登录", 13, data)
            raw = compact(data)
            if "火爆" in raw:
                if pool.watch(raw):
                    return text or "活动火爆"
            return None

        return request_json(function_id, send, self.retries, network_retry=False, check=check)

    def task_list(self) -> List[Dict[str, Any]]:
        data = self.call(TASK_LIST, {})
        if str(data.get("code")) != "0":
            print(f"任务列表：{result_text(data)}")
            return []
        rows = data.get("data")
        return [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []

    def submit(self, question: Dict[str, str]) -> None:
        name = question["name"]
        if not question["itemId"] or not question["answerId"]:
            print(f"答题 {name}：没有正确答案")
            return
        data = self.call(
            TASK_DO,
            {
                "itemId": question["itemId"],
                "itemContent": question["answerId"],
                "answerDate": question["date"],
            },
        )
        if str(data.get("code")) != "0":
            print(f"答题 {name}：{result_text(data)}")
            return
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
        result = extra.get("answerResult")
        if result not in (None, 1, "1"):
            print(f"答题 {name}：{result_text(data) or '未答对'}")
            return
        reward = str(payload.get("rewardName") or "")
        title = f"答题 {name}"
        if reward == BEAN:
            got = as_int(payload.get("quantity")) or as_int(payload.get("discount"))
            self.beans += got
            print_gain(title, got)
            return
        if "图书卡" in reward:
            try:
                self.cards = round(self.cards + float(payload.get("discount") or 0), 2)
            except (TypeError, ValueError):
                pass
            keep_extra("book_card", self.cards)
        if reward:
            print(f"{title}：{reward}")
            return
        print_gain(title, 0)

    def run(self) -> None:
        try:
            tasks = self.task_list()
            if not tasks:
                return
            for task in tasks:
                if isinstance(task.get("dateAnswerRecordVos"), list):
                    continue
                kind = str(task.get("taskType") or task.get("taskName") or "任务")
                print(f"任务 {kind}：这次抓包没有提交，跳过")
            pending = pending_questions(tasks)
            done = progress_text(tasks)
            if not pending:
                print(f"答题：已完成 {done}".rstrip())
                return
            for question in pending:
                try:
                    self.submit(question)
                except (ApiError, H5stError) as exc:
                    if "火爆" in str(exc):
                        raise
                    print(f"答题 {question['name']}：{exc}")
        finally:
            print(f"账号收益：京豆🥔 x{self.beans}")
            if self.cards:
                print(f"账号收益：图书卡 x{money_text(self.cards)}")
            keep_extra("book_card", self.cards)
            save_script_earnings(self.cookie, self.beans)
            self.close()


def main() -> None:
    run_main(
        lambda cookie: BookActivity(cookie).run(),
        retry_reason="准备重试该账号",
        errors=(ValueError, ApiError, H5stError),
        fail_type=ApiError,
    )


if __name__ == "__main__":
    run_entry(main, errors=(ValueError, ApiError, H5stError))
