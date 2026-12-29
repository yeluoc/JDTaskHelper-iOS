#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
import os
# 强制stdout编码，解决ascii编码报错
if sys.version_info[0] == 2:
    reload(sys)
    sys.setdefaultencoding('utf-8')
else:
    sys.stdout.reconfigure(encoding='utf-8')

'''
new Env('豆子7天统计');
6 21 * * * jd_beans_7days_new.py
版本：20261209
'''
import requests

from account_common import account_session, current_profile, disable_expired_account, notify, query_nickname, ready_accounts, run_entry
from proxy_pool import HotSkip, ProxyError, pool
import datetime
import re
import json
import time
from urllib.parse import unquote, quote
from datetime import timedelta
from datetime import timezone

try:
    from prettytable import PrettyTable
except Exception:
    os.system('pip3 install prettytable &> /dev/null')
    from prettytable import PrettyTable

SHA_TZ = timezone(
    timedelta(hours=8),
    name='Asia/Shanghai',
)
requests.adapters.DEFAULT_RETRIES = 3

# ========= 【重要！抓包获取，过期就重新抓包更新这两个】 =========
H5ST_STR = "20260923103830786;2je2jz55ivjz2zz4;35fa0;tk03wa6b91c7918n1CcYinm209cRREqW_EYR0Byj0yJXUskr7PjVemHQhKbUEdsr-nkBVadrNMP5jvGKUix3Cd1aVmeV;5aed8d78897220512ab5872d887904f0a7a4646c83fb6ed25cfc85d4452d9012;5.3;1790131107786;of7ruCLj3DEN5DER1GVe2DER5XFR5jpjxjpPFipjLDrg7L4e0rYf6fYf7H4e6rJdJbEjLrJp-jJWfWXa6KUa_WHRJrJdJbYf2iFjLrJp-bojxjJQIeFjLrJp-jpdKSlSIa4eGm1T0bITGmoe1PodJaFf6b1fImFe2TYS6jpjxjpPl61SJW1OJrpjh7Jj2jVeFKoS1bYf0rIe6LYf1L4e0rYSGGoSHeYeFGod4rIjLDIj4mFO9m1TJrpjh7Jj7jpjxjpe2iFjLrJp-jZe9fIg2T0UG6VRFuWeDipjxjJOJrpjh7Jj3jINVmIOAikeJGFjLDIj_ulS9mFPJrpjh7JjGy1QDqWRJrJdJTlPJrpjh7ZMLrJpJrIT-jIaJrJdJfYf2iFjLrpjLDrg3rJdJnYf2iFjLrpjLDrg3nojxjpf6XETJrpjLrJp-LYgLDIj5nYOJipjLrpjh7JjJuGbybURkaIOBipjxjZQ8aFQKiEjLrpjLDrg7rJdJLYOJipjLrpjh7pfLDIj0XETJrpjLrJp-L4fLDIj1XETJrpjLrJp-rojxjZe2iFjLrpjLDrg7rJdJbYOJipjLrpjh7pd2rJdJfYOJipjLrpjh7Jj2zZf9r4UGaUR-ipjxjZf2iFjLrpjLDrg7rJdJ-1OJrpjLrJp-Xojxj5P-ipjLrpjh7pfLDIj-ipjLrpjh7pfLDIjHOEjLrpjLD7NLDIjHyVS3KUSJrpjh7ZMLrJpJbYd2XVSyXYS0joe7T4UHCFjLDIj6rEjLrpjLD7NLDIj7qEjLrJp-jpVLf2YLfVTeqZSAGlQLX4UznojYunjGy1QDqWRLXmXoq5dGy1QDqWRJrJdJnVO4ipjLD7N;89dd0a1f7a12ae68966d764730708d8acd03ff216cf9943c9e13cfbe5707a151;qbkgHGHQ8GlOIyVOF6ZNHuFT-bVR7qUT"
X_API_EID_TOKEN = "jdd03NKXPOE47WSIBZUHZI65DVZX6AEYTUG4ZH6JTFRHOZQXITY3SHSS53U3HUMVFXJ4EYJNWYDMHQRETPUUOQLDFRIXDDMAAAANAZQNDM3AAAAAACDVUSGGFHHGFJYX"
# =================================================================

def getua():
    return current_profile().user_agent

def printf(text):
    print(text)
    sys.stdout.flush()

class getJDCookie(object):
    def getCookie(self):
        global cookies
        cookies = []
        try:
            if "JD_COOKIE" in os.environ:
                if len(os.environ["JD_COOKIE"]) > 10:
                    cookies = os.environ["JD_COOKIE"]
                    printf("\n当前从环境变量获取CK\n")
                    return
        except Exception as e:
            printf(f"【getCookie Error】{e}")

    def getUserInfo(self, ck, pinName, userNum):
        try:
            nickname = query_nickname(ck)
        except (HotSkip, ProxyError):
            raise
        except Exception:
            printf(f"账号{userNum}【{pinName}】Cookie 已失效！请重新获取\n")
            return ck, False
        if nickname is None:
            printf(f"账号{userNum}【{pinName}】Cookie 已失效！请重新获取\n")
            return ck, False
        return ck, nickname

    def iscookie(self):
        cookiesList = []
        userNameList = []
        pinNameList = []
        if 'pt_key=' in cookies and 'pt_pin=' in cookies:
            r = re.compile(r"pt_key=.*?pt_pin=.*?;", re.M | re.S | re.I)
            result = r.findall(cookies)
            if len(result) >= 1:
                u = 1
                for i in result:
                    r = re.compile(r"pt_pin=(.*?);")
                    pinName = r.findall(i)
                    pinName = unquote(pinName[0])
                    try:
                        pool.begin_account()
                        ck, nickname = self.getUserInfo(i, pinName, u)
                    except ProxyError as exc:
                        printf(exc)
                        u += 1
                        continue
                    except HotSkip as exc:
                        printf(exc)
                        u += 1
                        continue
                    if nickname:
                        cookiesList.append(ck)
                        userNameList.append(nickname)
                        pinNameList.append(pinName)
                    u +=1
                if len(cookiesList) >0:
                    return cookiesList, userNameList, pinNameList
                else:
                    printf("没有可用CK，已退出\n")
                    exit(3)
            else:
                printf("CK格式错误！...本次运行退出\n")
                exit(4)
        else:
            printf("CK格式错误或无CK！...请检查\n")
            exit(4)

getCk = getJDCookie()


def fetch_bean_page(ck, req_type, days_set):
    """
    请求京豆流水
    req_type: 0=全部（收入和消耗混在一起，消耗是负数），2=消耗
    days_set: 7天日期集合
    type=0 只累计正数，得到收入。type=2 按绝对值累计，得到消耗。
    """
    pageNo = 1
    hasNext = True
    headers = {
        "User-Agent": getua(),
        "Content-Type": "application/x-www-form-urlencoded",
        "Cookie": ck,
        "Referer":"https://pro.m.jd.com/mall/active/489nMDh5uCXJqx5B3VbQTKTz5bpr/index.html",
        "Origin":"https://pro.m.jd.com",
        "x-api-eid-token": current_profile().eid_token
    }
    temp_dict = {d:0 for d in days_set}

    while hasNext:
        t_stamp = int(time.time()*1000)
        body_json = json.dumps({"scene":"beanTransactions","type":str(req_type),"pageNo":str(pageNo),"pageSize":"20"})
        post_data = {
            "appid":"plus_business",
            "functionId":"bff_rightsCenter_bean",
            "body":body_json,
            "loginType":"2",
            "t": t_stamp,
            "h5st": H5ST_STR,
            "x-api-eid-token": current_profile().eid_token,
            "xAPIClientLanguage":"zh_CN",
            "xAPIRegion":"CN",
            "xAPICurrency":"CNY"
        }
        try:
            resp = pool.post("https://api.m.jd.com/api", headers=headers, data=post_data, timeout=30)
            res = resp.json()
        except HotSkip:
            raise
        except Exception as e:
            printf(f"请求type={req_type} 异常:{str(e)}")
            break

        if res.get("code") != "1711000":
            printf(f"type={req_type}接口返回异常 {res}")
            break

        trans_list = res["rs"]["beanTransactions"]["beanTransactionsDetail"]["transactions"]
        hasNext = res["rs"]["beanTransactions"]["beanTransactionsDetail"]["hasNextPage"]

        for item in trans_list:
            num = int(item["num"])
            trans_time = item["transactionTime"]
            trans_date = trans_time.split(" ")[0]
            if trans_date not in days_set:
                continue
            if req_type == 2:
                temp_dict[trans_date] += abs(num)
            elif num > 0:
                temp_dict[trans_date] += num

        # 超出7天直接停止翻页
        if trans_list:
            last_date = trans_list[-1]["transactionTime"].split(" ")[0]
            if last_date not in days_set:
                hasNext = False

        pageNo +=1
        time.sleep(1)
    return temp_dict


def get_beans_7days(ck):
    try:
        days = []
        for i in range(0,7):
            days.append((datetime.date.today()-timedelta(days=i)).strftime("%Y-%m-%d"))
        days_set = set(days)
        # type0 里取正数算收入，type2 算消耗
        beans_in_dict = fetch_bean_page(ck, req_type=0, days_set=days_set)
        beans_out_dict = fetch_bean_page(ck, req_type=2, days_set=days_set)
        return {"code":200,"data":[beans_in_dict, beans_out_dict, days]}
    except HotSkip:
        raise
    except Exception as e:
        printf(f"get_beans_7days exception: {str(e)}")
        return {"code":400,"data":str(e)}


def get_total_beans(ck):
    """京豆余额。个人中心接口现在回未登录，改查权益中心 userInfo 的 jingBeans。"""
    from edge_bridge import EdgeBridge, page_send
    from task_common import compact

    page = "https://pro.m.jd.com/mall/active/4E1fFrgX1eGtWTc5KBNFzXMrh6xn/index.html?babelChannel=ttt1"
    profile = current_profile()
    bridge = None
    try:
        bridge = EdgeBridge(profile.user_agent, page, cookie=ck, headless="接口会被判定为 403")
        body = compact({"scene": "userInfo", "contentType": "28_29"})
        stamp = str(int(time.time() * 1000))
        h5st = bridge.sign("bff_rightsCenter_userInfo", body, "35fa0", "plus_business", t=stamp)
        form = {
            "appid": "plus_business",
            "functionId": "bff_rightsCenter_userInfo",
            "body": body,
            "loginType": "2",
            "loginWQBiz": "",
            "xAPIClientLanguage": "zh_CN",
            "scval": "undefined",
            "t": stamp,
            "h5st": h5st,
            "x-api-eid-token": profile.eid_token,
        }
        status, text, _wl = page_send(
            bridge,
            "https://api.m.jd.com/api?functionId=bff_rightsCenter_userInfo&scene=userInfo",
            form,
            ck,
        )
        if status != 200:
            printf(f"查询京豆余额失败: HTTP {status}")
            return 0
        data = json.loads(text)
        if str(data.get("code")) != "1711000":
            printf(f"查询京豆余额失败: code={data.get('code')} msg={data.get('msg')}")
            return 0
        return int((data.get("rs") or {}).get("jingBeans") or 0)
    except HotSkip:
        raise
    except Exception as exc:
        printf(f"get_total_beans err {exc}")
        return 0
    finally:
        if bridge is not None:
            bridge.close()


def creat_bean_count(date, beansin, beansout, beanstotal):
    tb = PrettyTable()
    tb.field_names = ['DATE', 'BEANSIN(收入)', 'BEANSOUT(消耗)', 'TOTAL(当日估算剩余)']
    # 限制列最大宽度，解决表格输出崩坏，超长自动截断
    tb.max_width['DATE'] = 12
    tb.max_width['BEANSIN(收入)'] = 14
    tb.max_width['BEANSOUT(消耗)'] = 14
    tb.max_width['TOTAL(当日估算剩余)'] = 18
    tb.align = "r"
    for d, bi, bo, bt in zip(date, beansin, beansout, beanstotal):
        tb.add_row([d, bi, bo, bt])
    printf(tb)


def get_bean_data(ck):
    beans_res = get_beans_7days(ck)
    beantotal = get_total_beans(ck)
    if beans_res['code'] !=200:
        return beans_res
    beans_in_dict, beans_out_dict, days = beans_res['data']
    beans_in = []
    beans_out_abs = []
    beanstotal_arr = [beantotal]

    for d in days:
        inc = beans_in_dict[d]
        dec = beans_out_dict[d]
        # 往前倒推：前一天的余额 = 当天余额 - 当天收入 + 当天消耗
        beantotal = beantotal - inc + dec
        beans_in.append(inc)
        beans_out_abs.append(dec)
        beanstotal_arr.append(beantotal)

    return {"code":200,"data":[beans_in[::-1], beans_out_abs[::-1], beanstotal_arr[::-1], days[::-1]]}


def query():
    notify()
    accounts = ready_accounts()
    if not accounts:
        printf("没有可用CK，已退出\n")
        exit(3)
    for idx, profile in enumerate(accounts, 1):
        pin = profile.pt_pin
        printf(f"\n****** [账号{idx}] pin:{pin} ******")
        try:
            pool.begin_account()
            with account_session(profile):
                nickname = query_nickname(profile.cookie)
        except ProxyError as exc:
            printf(exc)
            continue
        except HotSkip as exc:
            printf(exc)
            continue
        if nickname is None:
            printf(f"账号{idx}【{pin}】Cookie 已失效！请重新获取\n")
            disable_expired_account(pin)
            continue
        printf(f"账号{idx}【{pin}】登录有效，昵称: {nickname or pin}")
        try:
            with account_session(profile):
                res = get_bean_data(profile.cookie)
        except ProxyError as exc:
            printf(exc)
            continue
        except HotSkip as exc:
            printf(exc)
            continue
        if res["code"] !=200:
            printf(res["data"])
            continue
        creat_bean_count(res["data"][3], res["data"][0], res["data"][1], res["data"][2][1:])
        time.sleep(2)

if __name__ == "__main__":
    run_entry(query)
