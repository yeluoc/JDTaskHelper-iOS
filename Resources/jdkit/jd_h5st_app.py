# -*- coding: utf-8 -*-
"""App 版 h5st（5.3 / tk03）生成器：把 utils/h5st_5_3.js 包成函数。

为什么需要它：
    抓包统计显示，iPhone App 原生请求（jdapp; UA）带的是 h5st，不是 sign/st/sv。
    真实 h5st 长这样（10 段）：
        20261028101715254 ; j2y2p21v7jjyie25 ; 730a6 ;
        tk03w84381b8618nG5bz9F0aJxmbqxh... ; 0bff1a59... ; 5.3 ;
        1793153832254 ; pjbMhjZe5XVRyCFR0TUf5rEfyiIR... ; 6ac4c6bf... ; qbkgHGHQ...
    第 4 段的 tk03 是由 js_security_v3_main_0.1.8.js 向 cactus.jd.com/request_algo
    换出来的正式令牌（本地版是 tk06，会被网关 403）。

用法：
    from jd_h5st_app import H5stApp
    h5st = H5stApp().sign(function_id="genToken", body="{}", appid="wh5")

    # 命令行
    python utils/jd_h5st_app.py --functionId genToken --body "{}" --appid wh5
"""

import argparse
import json
import os
import subprocess
import sys
from typing import Optional

def find_h5st_script():
    """明文在 utils 旁边。加密加载时 __file__ 被记在仓库根目录，脚本在根目录的 utils 里。"""
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    candidates = (
        os.path.join(here, "h5st_5_3.js"),
        os.path.join(here, "utils", "h5st_5_3.js"),
        os.path.join(parent, "utils", "h5st_5_3.js"),
    )
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[1]


DEFAULT_JS = find_h5st_script()
# 抓包里出现最多的 App 侧 h5st appId（网页版是 ed9a2 这类 5 位，不能混用）
DEFAULT_APP_ID = "j2y2p21v7jjyie25"
DEFAULT_PAGE = "https://pro.m.jd.com/mall/active/Md9FMi1pJXg2q7qc8CmE9FNYDS4/index.html"


class H5stError(RuntimeError):
    """h5st 生成失败。"""


class H5stApp:
    def __init__(self, script: str = DEFAULT_JS, node: str = "node", timeout: int = 90):
        self.script = script
        self.node = node
        self.timeout = timeout

    def sign(self, function_id: str, body: str = "{}", appid: str = "wh5",
             app_id: str = DEFAULT_APP_ID, client: str = "apple",
             client_version: str = "16.1.50", page_url: str = DEFAULT_PAGE,
             token: bool = True) -> str:
        if not os.path.isfile(self.script):
            raise H5stError("找不到 h5st 脚本：%s" % self.script)
        payload = {
            "functionId": function_id,
            "appId": app_id,
            "appid": appid,
            "body": body,
            "client": client,
            "clientVersion": client_version,
            "token": token,
            "pageUrl": page_url,
        }
        try:
            proc = subprocess.run([self.node, self.script], input=json.dumps(payload),
                                  capture_output=True, text=True, encoding="utf-8",
                                  timeout=self.timeout)
        except FileNotFoundError as exc:
            raise H5stError("没有 node 可执行文件：%s" % exc) from exc
        except subprocess.TimeoutExpired as exc:
            raise H5stError("h5st 生成超时（%ds）" % self.timeout) from exc
        out = (proc.stdout or "").strip()
        if not out:
            raise H5stError("h5st 生成失败：%s" % ((proc.stderr or "").strip()[:300]))
        return out

    @staticmethod
    def describe(h5st: str) -> str:
        parts = h5st.split(";")
        names = ["时间戳", "appId", "随机", "tk 令牌", "hash", "版本", "毫秒", "签名体", "哈希", "尾签"]
        lines = ["段数: %d  总长: %d" % (len(parts), len(h5st))]
        for i, seg in enumerate(parts):
            name = names[i] if i < len(names) else "?"
            lines.append("  [%d] %-6s len=%-4d %s" % (i, name, len(seg), seg[:70]))
        return "\n".join(lines)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="生成 App 版 h5st（5.3 / tk03）")
    parser.add_argument("--functionId", required=True)
    parser.add_argument("--body", default="{}")
    parser.add_argument("--appid", default="wh5")
    parser.add_argument("--appId", dest="app_id", default=DEFAULT_APP_ID,
                        help="h5st 内部的 appId（App 版 16 位，默认 %s）" % DEFAULT_APP_ID)
    parser.add_argument("--client", default="apple")
    parser.add_argument("--clientVersion", default="16.1.50")
    parser.add_argument("--pageUrl", default=DEFAULT_PAGE)
    parser.add_argument("--no-token", action="store_true", help="用本地 tk06（多数网关会 403）")
    parser.add_argument("--describe", action="store_true", help="打印分段说明")
    args = parser.parse_args(argv)

    app = H5stApp()
    try:
        h5st = app.sign(args.functionId, args.body, args.appid, args.app_id,
                        args.client, args.clientVersion, args.pageUrl,
                        token=not args.no_token)
    except H5stError as exc:
        print("错误:", exc)
        return 1
    if args.describe:
        print(app.describe(h5st))
    print(h5st)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
