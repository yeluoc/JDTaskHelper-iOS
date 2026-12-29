# -*- coding: utf-8 -*-
"""wskey 通道探测：验证一份 wskey 能打到哪些接口。

背景（来自抓包实测，2026-11-11 修订）：
    wskey 通道的请求长这样 ——
        POST https://api.m.jd.com/client.action?functionId=widgetConfig&appid=JD_Widget
        User-Agent: JDWidgetExtension/16.1.50 CFNetwork/...
        Cookie: pin=...; wskey=...; whwswswws=...; unionwsws=...; x-rp-evtoken=...
        Content-Length: 685        ← body 是加密/签名体，HAR 里没存明文

    也就是说：query 只有 functionId + appid，签名全在 body 里（685 字节）。
    直接发空 body 会返回 {"code":"1","echo":"invalid signature"} —— 这是预期结果，
    不是脚本写错。要真正调通，得先解出那个 685 字节 body 的结构。

    实测结论：
      * 组件通道（appid=JD_Widget）：空 body → invalid signature
      * 活动通道（appid=signed_wh5 等）：wskey 直接 403 cross-origin，越不过去

用法：
    py utils/jd_wskey_probe.py --cookie "pin=jd_xxx;wskey=AAJ...;whwswswws=...;unionwsws=...;x-rp-evtoken=..."
    py utils/jd_wskey_probe.py --har "抓包/东东农场.har"      # 从抓包里取样（注意可能取到游客态）
"""

import argparse
import json
import os
import sys
import urllib.parse
from typing import Dict, List, Optional

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.m.jd.com/client.action"
WIDGET_UA = "JDWidgetExtension/16.1.50 CFNetwork/3826.500.131 Darwin/24.5.0"

# 组件通道的接口（wskey 体系，实测存在）
WIDGET_IDS = [
    ("widgetConfig", "JD_Widget"),
    ("universalWidgetData", "JD_Widget"),
    ("orderWidget", "JD_Widget"),
    ("newAppCenterJudge", ""),
    ("luban_executeWorkflow", "JD_Widget"),
    ("polcenter_widget_api", "JD_Widget"),
]

# 活动通道的接口（pt_key 体系，用来验证 wskey 能不能越界访问）
ACTIVITY_IDS = [
    ("findBeanSceneNew", "signed_wh5_ihub"),
    ("bff_rightsCenter_interaction", "signed_wh5"),
]


def parse_cookie(text: str) -> Dict[str, str]:
    out = {}
    for part in (text or "").split(";"):
        name, sep, value = part.partition("=")
        if sep and name.strip():
            out[name.strip()] = value.strip()
    return out


def wskey_from_har(path: str) -> Optional[str]:
    """从 HAR 里捞一条带 wskey 的 Cookie。"""
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        entries = json.load(handle)["log"]["entries"]
    for entry in entries:
        for header in entry.get("request", {}).get("headers", []):
            if header.get("name", "").lower() == "cookie":
                value = str(header.get("value") or "")
                if "wskey=" in value:
                    return value
    return None


def call(function_id: str, appid: str, cookie: str, body: str = "{}") -> str:
    import requests

    params = {"functionId": function_id}
    if appid:
        params["appid"] = appid
    headers = {
        "User-Agent": WIDGET_UA,
        "Cookie": cookie,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "*/*",
    }
    try:
        resp = requests.post(API, params=params, data={"body": body},
                             headers=headers, timeout=20)
        text = (resp.text or "").strip().replace("\n", " ")
        return "HTTP %s %s" % (resp.status_code, text[:160])
    except Exception as exc:
        return "异常 %s: %s" % (type(exc).__name__, exc)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="wskey 通道探测")
    parser.add_argument("--cookie", default="", help="pin/wskey/whwswswws/... 整段 Cookie")
    parser.add_argument("--har", default="", help="从 HAR 里取样")
    parser.add_argument("--only-widget", action="store_true", help="只测组件通道")
    args = parser.parse_args(argv)

    cookie = args.cookie
    if not cookie and args.har:
        cookie = wskey_from_har(args.har) or ""
    if not cookie:
        parser.print_help()
        print("\n缺少 --cookie 或 --har")
        return 2

    fields = parse_cookie(cookie)
    print("Cookie 键:", ", ".join(fields.keys()))
    missing = [k for k in ("pin", "wskey") if not fields.get(k)]
    if missing:
        print("缺少必需键:", ", ".join(missing))
        return 2

    print("\n== 组件通道（wskey 体系）==")
    for function_id, appid in WIDGET_IDS:
        print("  %-26s %s" % (function_id, call(function_id, appid, cookie)))

    if not args.only_widget:
        print("\n== 活动通道（pt_key 体系，测 wskey 能否越界）==")
        for function_id, appid in ACTIVITY_IDS:
            print("  %-26s %s" % (function_id, call(function_id, appid, cookie)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
