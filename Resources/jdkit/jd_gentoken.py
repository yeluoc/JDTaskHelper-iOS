"""京东「换票」：tokenKey/wjmpkey -> appjmp -> pt_key

抓包证据（你的 抓包/切号.har 第 310 条）：
    GET https://un.m.jd.com/cgi-bin/app/appjmp?tokenKey=AAEAMJlp9p9YoA8d-...&to=https%3A%2F%2F...
    -> 302  Set-Cookie: pt_key=app_openAAJq8rDqADBs5VMAo94vmPhQjeQq-...
                        pt_pin=jd_60427e59ee594; pwdt_id=...; sid=...
                        thor1=; wq_skey=;      # 顺手清掉旧体系 cookie

票（tokenKey）的来源，APK 侧代码证据：
    Lcom/jingdong/common/web/util/JDWebCookieHelper;->queryBrowserUrl(String,D)V
        setHost(Configuration.getPortalHost())      # api.m.jd.com
        setFunctionId("genToken")                   # pc 0x49
        gentokenBlankUrl 配置默认
        "https://plogin.m.jd.com/jd-mlogin/static/html/appjmp_blank.html"
    Lcom/jingdong/common/web/util/JDWebCookieHelper$2;->onEnd(HttpResponse)V
        json.getString("tokenKey")                  # pc 0x12
        json.getString("url")                       # pc 0x27
        map{ "tokenKey": tokenKey, "to": blankUrl }
        HttpGroup.mergerUrlAndParams(url, map)      # 拼出 appjmp 地址

结论：
    * 第 2 步（appjmp 换 cookie）**不需要任何签名**，只要票据有效。
    * 第 1 步（genToken）是 App 自有签名请求，脚本里要复用你的 signer；拿不到签名就
      用“抓包拿到 tokenKey 再本地换”的混合模式（--token-key / --har）。

用法：
    # A. 已有 tokenKey（自己从 addon 或 HAR 里取）
    python utils/jd_gentoken.py --token-key AAEAMJlp9p9YoA8d-... --update-cache

    # B. 从 HAR 里找最近一次 appjmp 的票据，换一张新的
    python utils/jd_gentoken.py --har "抓包/切号.har" --update-cache

    # C. 只打印拼好的 URL，不联网
    python utils/jd_gentoken.py --token-key XXX --dry-run
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
from typing import Dict, List, Optional, Tuple

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

APPJMP_HOST = "https://un.m.jd.com"
APPJMP_PATH = "/cgi-bin/app/appjmp"
BLANK_URL = "https://plogin.m.jd.com/jd-mlogin/static/html/appjmp_blank.html"
GEN_TOKEN_HOST = "https://api.m.jd.com"
GEN_TOKEN_FID = "genToken"
DEFAULT_UA = "jdapp;iPhone;16.1.50;;;M/5.0;appBuild/171135;lang/zh_CN"

WANT_COOKIES = ("pt_key", "pt_pin", "pwdt_id", "sid")


def build_appjmp_url(ticket: str, to: str = BLANK_URL,
                     ticket_name: str = "tokenKey") -> str:
    """按 APK 里的 mergerUrlAndParams 拼 URL：tokenKey + to（to 要二次编码）。"""
    query = urllib.parse.urlencode({ticket_name: ticket, "to": to}, quote_via=urllib.parse.quote)
    return "%s%s?%s" % (APPJMP_HOST, APPJMP_PATH, query)


def parse_set_cookie(headers: List[str]) -> Dict[str, str]:
    """从若干条 Set-Cookie 里挑出 pt_key / pt_pin 等，值不带属性。"""
    out: Dict[str, str] = {}
    for raw in headers:
        first = raw.split(";", 1)[0]
        name, sep, value = first.partition("=")
        if not sep:
            continue
        name = name.strip()
        if name in WANT_COOKIES or name in ("guid",):
            out[name] = value.strip()
        if name == "pt_key":
            # EXPIRES 只用于提示有效期
            for attr in raw.split(";")[1:]:
                attr = attr.strip()
                if attr.upper().startswith("EXPIRES="):
                    out["_pt_key_expires"] = attr.split("=", 1)[1]
    return out


def exchange(ticket: str, to: str = BLANK_URL, user_agent: str = DEFAULT_UA,
             ticket_name: str = "tokenKey", proxies: Optional[dict] = None,
             timeout: int = 15) -> Dict[str, str]:
    """第 2 步：拿票换 pt_key。返回 {'pt_key','pt_pin',...}。"""
    import requests  # 延迟导入，方便无网环境只做单元测试

    url = build_appjmp_url(ticket, to, ticket_name)
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    session = requests.Session()
    resp = session.get(url, headers=headers, allow_redirects=False,
                       timeout=timeout, proxies=proxies)
    cookies = parse_set_cookie(resp.headers.get("Set-Cookie", "").split("\n"))
    # requests 会把多条 Set-Cookie 合并成一条逗号分隔的怪串，兜底再解一次
    if "pt_key" not in cookies:
        for item in resp.raw.headers.getlist("Set-Cookie") if hasattr(resp.raw, "headers") else []:
            cookies.update({k: v for k, v in parse_set_cookie([item]).items() if k not in cookies})
    cookies["_status"] = str(resp.status_code)
    cookies["_location"] = resp.headers.get("Location", "")
    return cookies


def tickets_from_har(path: str) -> List[Tuple[str, str]]:
    """从 HAR 里捞 (票据类型, 票据值)，按出现顺序返回，新的在后。"""
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        entries = json.load(fh)["log"]["entries"]
    found: List[Tuple[str, str]] = []
    for entry in entries:
        url = entry.get("request", {}).get("url", "")
        if "/cgi-bin/app/" not in url:
            continue
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        for key in ("tokenKey", "wjmpkey"):
            for value in query.get(key, []):
                if value and (key, value) not in found:
                    found.append((key, value))
    return found


def gen_token(pt_key: str, pt_pin: str, signer=None, body: Optional[dict] = None,
              user_agent: str = DEFAULT_UA) -> Optional[str]:
    """第 1 步：调 functionId=genToken 拿 tokenKey。

    注意：这是 App 自有签名接口（HttpSetting 会注入 sign/st/sv 等），必须由调用方提供
    signer(payload)->params 才能成型。没有签名器时请用 --token-key / --har 的混合模式。
    """
    if signer is None:
        return None
    import requests

    payload = {
        "functionId": GEN_TOKEN_FID,
        "appid": "jd-cphdeveloper-m",
        "client": "apple",
        "clientVersion": "16.1.50",
        "body": json.dumps(body or {}, separators=(",", ":")),
    }
    payload.update(signer(payload) or {})
    headers = {"User-Agent": user_agent, "Cookie": "pt_key=%s;pt_pin=%s;" % (pt_key, pt_pin)}
    resp = requests.get(GEN_TOKEN_HOST + "/client.action", params=payload, headers=headers, timeout=15)
    data = resp.json()
    return data.get("tokenKey")


def _update_cache(pt_key: str, pt_pin: str) -> str:
    try:
        import account_common as ac
    except Exception as exc:
        raise SystemExit("更新缓存需要 account_common：%s" % exc)
    profile = ac.load_profile(pt_pin) or ac.DeviceProfile.from_dict({"pt_pin": pt_pin})
    profile.pt_key = pt_key
    return ac.save_profile(profile)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="京东换票：tokenKey/wjmpkey -> pt_key")
    parser.add_argument("--token-key", help="appjmp 的票据（tokenKey 或 wjmpkey 的值）")
    parser.add_argument("--ticket-name", default="tokenKey", choices=["tokenKey", "wjmpkey"])
    parser.add_argument("--har", help="从 HAR 里自动找最近的票据")
    parser.add_argument("--to", default=BLANK_URL, help="appjmp 的 to 参数")
    parser.add_argument("--user-agent", default=DEFAULT_UA)
    parser.add_argument("--update-cache", action="store_true", help="换到后写回 cache/accounts")
    parser.add_argument("--dry-run", action="store_true", help="只打印 URL，不发请求")
    args = parser.parse_args(argv)

    ticket, ticket_name = args.token_key, args.ticket_name
    if not ticket and args.har:
        pairs = tickets_from_har(args.har)
        if not pairs:
            print("HAR 里没找到 tokenKey / wjmpkey")
            return 2
        ticket_name, ticket = pairs[-1]
        print("从 HAR 取到票据：%s…（类型 %s）" % (ticket[:24], ticket_name))
    if not ticket:
        parser.print_help()
        return 2

    url = build_appjmp_url(ticket, args.to, ticket_name)
    print("appjmp URL：", url)
    if args.dry_run:
        return 0

    result = exchange(ticket, args.to, args.user_agent, ticket_name)
    if not result.get("pt_key"):
        print("没换到 pt_key，状态码：", result.get("_status"), "Location:", result.get("_location"))
        return 1
    print("pt_key  :", result["pt_key"])
    print("pt_pin  :", result.get("pt_pin"))
    print("sid     :", result.get("sid"))
    print("有效期  :", result.get("_pt_key_expires"))
    print("跳转    :", result.get("_location"))
    if args.update_cache and result.get("pt_pin"):
        path = _update_cache(result["pt_key"], result["pt_pin"])
        print("已写回缓存：", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
