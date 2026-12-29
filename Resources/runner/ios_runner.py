# -*- coding: utf-8 -*-
"""JDTaskHelper iOS 版 Python 桥接入口。

复用 APK 内置 runner.py（Chaquopy 运行器 v2.1）的脚本执行 / Cookie 校验 / 秒停能力，
只把日志和状态改为 iOS 可用的文件 + 内存记录，供 Swift 侧 jdpy_call("ios_runner", fn, arg) 调用。

Swift 侧调用约定：每个 fn_* 接收一个 JSON 字符串参数，返回一个 JSON 字符串（统一经 safe_call 包裹异常）。
"""

import json
import os
import sys
import threading
import time
import traceback
from datetime import datetime

DATA_DIR = os.environ.get("JD_IOS_DATA", "") or "."
LOG_DIR = os.path.join(DATA_DIR, "logs")
KIT_DIR = os.path.join(DATA_DIR, "jdkit")
FILES_DIR = DATA_DIR
LOG_KEEP = 120
DEFAULT_DEVICE = {"brand": "Xiaomi", "model": "M2011K2C", "release": "14"}
SUMMARY_SCRIPT = ["jd_sytj.py", "收益统计"]

os.makedirs(LOG_DIR, exist_ok=True)

import runner  # noqa: E402  (同目录 runner.py)
import creds   # noqa: E402  (同目录 creds.py)

runner.configure(KIT_DIR, FILES_DIR)
try:
    runner._DEVICE_JSON = json.dumps(DEFAULT_DEVICE, ensure_ascii=False)
except Exception:
    pass

_log_lock = threading.Lock()
_log_name = ""
_log_fh = None
_state_lock = threading.Lock()
_state = {
    "busy": False,
    "source": "",
    "title": "",
    "script": "",
    "name": "",
    "index": 0,
    "total": 0,
    "started_at": 0.0,
    "ended_at": 0.0,
    "phase": "idle",
    "log": "",
    "message": "",
}


def _now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _jerr(msg):
    return json.dumps({"ok": False, "error": str(msg)[-2000:]}, ensure_ascii=False)


def _ok(**kw):
    d = {"ok": True}
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


def _write_log_line(line):
    global _log_fh
    text = str(line)
    with _log_lock:
        if _log_fh is not None:
            try:
                _log_fh.write("[" + time.strftime("%H:%M:%S") + "] " + text + "\n")
                _log_fh.flush()
                return
            except Exception:
                pass
    try:
        sys.__stdout__.write(text + "\n")
        sys.__stdout__.flush()
    except Exception:
        pass


def _emit_ios(line, touch_activity=True):
    """替换 runner._emit：保留活跃时间更新，把输出写进当前日志文件。"""
    if touch_activity:
        try:
            runner._LAST_EMIT_TS = time.monotonic()
        except Exception:
            pass
    _write_log_line(line)


runner._emit = _emit_ios


def _open_log(name):
    global _log_fh, _log_name
    path = os.path.join(LOG_DIR, name)
    with _log_lock:
        if _log_fh is not None:
            try:
                _log_fh.close()
            except Exception:
                pass
        _log_fh = open(path, "a", encoding="utf-8", errors="replace")
        _log_name = name
        return path


def _close_log():
    global _log_fh
    with _log_lock:
        if _log_fh is not None:
            try:
                _log_fh.flush()
                _log_fh.close()
            except Exception:
                pass
        _log_fh = None


def _prune_logs():
    try:
        names = [n for n in os.listdir(LOG_DIR) if n.endswith(".log")]
        names.sort()
        for old in names[:-LOG_KEEP]:
            try:
                os.remove(os.path.join(LOG_DIR, old))
            except Exception:
                pass
    except Exception:
        pass


def _log_head(text):
    _write_log_line("================================================")
    _write_log_line("京东任务助手 iOS · " + str(text))
    _write_log_line("时间：" + _now_text())
    _write_log_line("================================================")


def _update_state(**kw):
    with _state_lock:
        _state.update(kw)


def _get_state_dict():
    with _state_lock:
        return dict(_state)


def _set_phase_for_script(file, name, index, total):
    _update_state(busy=True, script=file, name=name, index=index, total=total, phase="running")


def _precheck_cookie(cookie):
    """返回 (ok, message)。空 Cookie 直接拦下；检测异常（网络错误）不拦，交给脚本自己跑。"""
    if not str(cookie or "").strip():
        return False, "未配置 Cookie，请先网页登录抓取或手动粘贴"
    try:
        raw = runner.check_cookie(cookie)
        st = json.loads(raw)
    except Exception as exc:
        return True, "Cookie 预检异常: %s" % exc
    status = str(st.get("status") or "")
    if status == "valid":
        return True, str(st.get("message") or "Cookie 有效")
    if status in ("missing", "empty", "expired"):
        return False, str(st.get("message") or "Cookie 已失效")
    return True, str(st.get("message") or "Cookie 检测网络异常，继续尝试运行")


# ---------------------------------------------------------------------------
# 对外函数：Swift -> safe_call("fn", arg_json)
# ---------------------------------------------------------------------------

def fn_init(arg):
    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(KIT_DIR, exist_ok=True)
    return _ok(version=sys.version, kit=KIT_DIR, data=DATA_DIR)


def fn_selftest(arg):
    info = {"python": sys.version, "kit": KIT_DIR, "data": DATA_DIR, "logs": LOG_DIR, "imports": {}}
    for name in ("requests", "urllib3", "certifi", "prettytable", "sqlite3", "threading"):
        try:
            __import__(name)
            info["imports"][name] = True
        except Exception as exc:
            info["imports"][name] = False
    info["kit_files"] = len([n for n in os.listdir(KIT_DIR) if n.endswith(".py")]) if os.path.isdir(KIT_DIR) else 0
    return json.dumps({"ok": True, "info": info}, ensure_ascii=False)


def fn_check_cookie(arg):
    cookie = str(arg or "")
    if cookie.startswith("{"):
        try:
            cookie = str(json.loads(cookie).get("cookie") or "")
        except Exception:
            pass
    return runner.check_cookie(cookie)


def fn_merge_web_cookie(arg):
    a = json.loads(arg or "{}")
    existing = str(a.get("existing") or "")
    raw = str(a.get("raw") or "")
    wg = str(a.get("wg") or "").strip()
    device = json.dumps(a.get("device") or DEFAULT_DEVICE, ensure_ascii=False)
    merged = json.loads(creds.merge_manual_webview_cookie(existing, raw, "", device))
    cookie = str(merged.get("jd_cookie") or "")
    if wg and not merged.get("wg"):
        cookie = creds.merge_cookie(cookie, "", wg, device)
        merged["wg"] = wg
    merged["jd_cookie"] = cookie
    merged["ok"] = True
    return json.dumps(merged, ensure_ascii=False)


def fn_fix_cookie(arg):
    a = json.loads(arg or "{}")
    cookie = str(a.get("cookie") or "")
    wg = str(a.get("wg") or "").strip()
    device = json.dumps(a.get("device") or DEFAULT_DEVICE, ensure_ascii=False)
    fixed = creds.build_cookie(cookie, wg, device)
    return json.dumps({"ok": True, "jd_cookie": fixed}, ensure_ascii=False)


def fn_start_run(arg):
    """同步执行一轮脚本（Swift 在后台线程调用）。参数见 Swift AppModel.buildRunArg。"""
    a = json.loads(arg or "{}")
    scripts = a.get("scripts") or []
    cookie = str(a.get("cookie") or "")
    port = int(a.get("port") or 0)
    source = str(a.get("source") or "manual")
    title = str(a.get("title") or "")
    extra = a.get("extra") or {}
    do_check = bool(a.get("check_cookie", False))
    do_summary = bool(a.get("summary", False))
    try:
        idle_limit = int(a.get("idle_timeout", 120) or 0)
    except Exception:
        idle_limit = 120
    try:
        max_limit = int(a.get("max_timeout", 0) or 0)
    except Exception:
        max_limit = 0

    runner.clear_stop()
    _prune_logs()
    log_name = time.strftime("%Y%m%d-%H%M%S") + "-" + source + ".log"
    _open_log(log_name)
    _update_state(
        busy=True, source=source, title=title, script="", name="", index=0,
        total=len(scripts), started_at=time.time(), ended_at=0.0, phase="starting",
        log=log_name, message="",
    )

    stopped = False
    rc_last = 0
    try:
        _log_head(title or source)
        if cookie_text_summary(cookie):
            _write_log_line("Cookie：" + cookie_text_summary(cookie))

        if scripts and port <= 0:
            msg = "签名桥端口无效（BridgeServer 未启动），无法运行任务"
            _write_log_line(msg)
            _update_state(busy=False, phase="error", message=msg, ended_at=time.time())
            _close_log()
            return json.dumps({"ok": False, "error": msg, "log": log_name}, ensure_ascii=False)

        need_cookie = any(
            str(item.get("file")) not in ("jd_sytj.py", "jd_beans_7days_new.py")
            for item in scripts if isinstance(item, dict)
        )
        if scripts and need_cookie and not str(cookie or "").strip():
            msg = "未配置 Cookie，请先网页登录抓取或手动粘贴"
            _write_log_line("Cookie 预检：" + msg)
            _update_state(busy=False, phase="need_login", message=msg, ended_at=time.time(), log=log_name)
            _close_log()
            return json.dumps({"ok": False, "need_login": True, "message": msg, "log": log_name}, ensure_ascii=False)

        if do_check and scripts and need_cookie:
            ok, msg = _precheck_cookie(cookie)
            _write_log_line("Cookie 预检：" + msg)
            if not ok:
                _update_state(busy=False, phase="need_login", message=msg, ended_at=time.time(), log=log_name)
                _close_log()
                return json.dumps({"ok": False, "need_login": True, "message": msg, "log": log_name}, ensure_ascii=False)

        if not scripts:
            _write_log_line("没有启用的任务，已结束")
            _update_state(busy=False, phase="idle", ended_at=time.time())
            _close_log()
            return _ok(log=log_name, ran=0)

        extra_json = json.dumps({
            "JD_REQUEST_GAP": str(extra.get("JD_REQUEST_GAP") or ""),
            "JD_PROXY_API": str(extra.get("JD_PROXY_API") or ""),
            "JD_IDLE_TIMEOUT": idle_limit,
            "JD_MAX_TIMEOUT": max_limit,
            "JD_ONLY_PINS": str(extra.get("JD_ONLY_PINS") or ""),
            "JD_SINGLE_THREAD": str(extra.get("JD_SINGLE_THREAD") or ""),
            "JD_UA": str(extra.get("JD_UA") or ""),
        }, ensure_ascii=False)

        total = len(scripts)
        ran = 0
        for i, item in enumerate(scripts):
            file = str(item.get("file") or "")
            name = str(item.get("name") or file)
            if runner._STOP_EVENT.is_set():
                stopped = True
                break
            _set_phase_for_script(file, name, i + 1, total)
            _write_log_line("")
            _write_log_line("▶ [%d/%d] %s (%s)" % (i + 1, total, name, file))
            rc = runner.run_script(file, cookie, port, extra_json)
            rc_last = rc
            ran += 1
            _write_log_line("◀ [%d/%d] %s 结束 退出码=%s" % (i + 1, total, name, rc))
            if runner._STOP_EVENT.is_set():
                stopped = True
                break

        if do_summary and not stopped and not runner._STOP_EVENT.is_set():
            if not any(str(s.get("file")) == SUMMARY_SCRIPT[0] for s in scripts if isinstance(s, dict)):
                _set_phase_for_script(SUMMARY_SCRIPT[0], SUMMARY_SCRIPT[1], total + 1, total + 1)
                _write_log_line("")
                _write_log_line("▶ [汇总] 收益统计")
                runner.run_script(SUMMARY_SCRIPT[0], cookie, port, extra_json)
                _write_log_line("◀ [汇总] 收益统计 结束")

        if runner._STOP_EVENT.is_set():
            stopped = True
            _write_log_line("■ 任务已被手动停止")
        _write_log_line("")
        _write_log_line("======== 本轮结束 " + _now_text() + " 共运行 " + str(ran) + " 个脚本 ========")
        _update_state(busy=False, phase="stopped" if stopped else "idle", ended_at=time.time(), message="")
        return json.dumps({"ok": True, "stopped": stopped, "ran": ran, "rc": rc_last, "log": log_name}, ensure_ascii=False)
    except BaseException as exc:
        try:
            _write_log_line("[ios_runner] 异常: " + repr(exc))
            _write_log_line(traceback.format_exc()[-2000:])
        except Exception:
            pass
        _update_state(busy=False, phase="error", message=str(exc), ended_at=time.time())
        return json.dumps({"ok": False, "error": str(exc), "log": log_name}, ensure_ascii=False)
    finally:
        _close_log()


def cookie_text_summary(cookie):
    try:
        fields = creds.parse_device_fields(cookie)
        pin = fields.get("pt_pin") or ""
        ua = fields.get("User-Agent") or ""
        plat = creds._ua_platform(ua) or "UA异常"
        if not pin:
            return ""
        return "账号=%s · 平台=%s · wg=%s" % (pin, plat, "有" if len(fields.get("wg-sdk-token") or "") >= 80 else "缺")
    except Exception:
        return ""


def fn_stop(arg):
    try:
        runner.request_stop()
    except Exception:
        pass
    return _ok()


def fn_skip(arg):
    try:
        runner.skip_current("手动跳过")
    except Exception:
        pass
    return _ok()


def fn_get_state(arg):
    st = _get_state_dict()
    try:
        st["activity"] = json.loads(runner.get_activity_json())
    except Exception:
        st["activity"] = {}
    return json.dumps(st, ensure_ascii=False)


# ---------------------------------------------------------------------------

_FUNCS = {
    "init": fn_init,
    "selftest": fn_selftest,
    "check_cookie": fn_check_cookie,
    "merge_web_cookie": fn_merge_web_cookie,
    "fix_cookie": fn_fix_cookie,
    "start_run": fn_start_run,
    "stop": fn_stop,
    "skip": fn_skip,
    "get_state": fn_get_state,
}


def safe_call(func, arg=""):
    fn = _FUNCS.get(str(func or ""))
    if fn is None:
        return _jerr("unknown function: %s" % func)
    try:
        res = fn(arg if arg else "{}")
        if not isinstance(res, str):
            res = json.dumps(res, ensure_ascii=False)
        return res
    except BaseException:
        return _jerr(traceback.format_exc()[-2000:])