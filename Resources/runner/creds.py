# -*- coding: utf-8 -*-
"""从手机京东 App 的 Cookie 数据库 / hybrid.xml / 内存扫描结果 / 手动网页登录里拼出完整 JD_COOKIE。

关键修复（v2.1）：
  - 与 account_common.py 完全一致，使用已知字段正则 _DEVICE_KEY_RE 切分 JD_COOKIE，
    绝不用简单 split(';') 破坏 User-Agent=jdapp;android;16.2.86;... 中间的分号！
  - 修复 SQLite WAL 模式读取：存在 Cookies-wal 时以读写打开本地副本自动回放 WAL。
  - 若 hybrid.xml 缺失 UA，自动根据本机品牌/型号/Android 版本合成合法 jdapp;android UA。
  - merge_cookie / merge_manual_webview_cookie 刷新 pt_key 时完整保留原设备参数与完整 UA。
"""

import html
import json
import os
import re
import sqlite3
from urllib.parse import quote

_COOKIE_NAMES = (
    "pt_key",
    "pt_pin",
    "3AB9D23F7A4B3CSS",
    "3AB9D23F7A4B3C9B",
    "shshshfpa",
)
_UUID_RE = re.compile(
    r"^(?:[0-9a-fA-F]{32,40}|\d{8,24}-\d{8,24}|[A-Za-z0-9+/]{20,28}={0,2})$"
)

# 与 account_common._DEVICE_KEY_RE 一致并补全 client：允许 User-Agent 内部包含分号，其余字段严格按首分号截断
_DEVICE_KEY_RE = re.compile(
    r"(?:^|;)\s*(x-api-eid-token|wg-sdk-token|clientversion|client_version|user-agent|client|"
    r"osversion|os_version|openudid|d_brand|d_model|pt_key|pt_pin|eid_token|screen|build|uuid|ua|"
    r"area|gps_area|un_area|longitude|latitude|lng|lat|tttparams|partner|unionid|union_id)=",
    flags=re.I,
)

_TRAILING_UA_COOKIE_RE = re.compile(
    r";\s*(?:pwdt_id|whwswswws|wskey|shshshfp[a-z]?|3AB9D23F7A4B3C[A-Z0-9]+|__jd[a-z]|mba_muid|unionwsws|sid|client)=.*$",
    flags=re.I,
)

_CANON_KEYS = {
    "pt_key": "pt_key",
    "pt_pin": "pt_pin",
    "user-agent": "User-Agent",
    "ua": "User-Agent",
    "client": "client",
    "uuid": "uuid",
    "openudid": "openudid",
    "x-api-eid-token": "x-api-eid-token",
    "eid_token": "x-api-eid-token",
    "d_brand": "d_brand",
    "d_model": "d_model",
    "osversion": "osVersion",
    "os_version": "osVersion",
    "build": "build",
    "clientversion": "clientVersion",
    "client_version": "clientVersion",
    "screen": "screen",
    "wg-sdk-token": "wg-sdk-token",
    "area": "area",
    "gps_area": "gps_area",
    "un_area": "un_area",
    "longitude": "longitude",
    "latitude": "latitude",
    "lng": "lng",
    "lat": "lat",
    "tttparams": "tttparams",
    "partner": "partner",
    "unionid": "unionid",
    "union_id": "union_id",
}

_PRIORITY_ORDER = (
    "pt_key",
    "pt_pin",
    "User-Agent",
    "uuid",
    "openudid",
    "x-api-eid-token",
    "d_brand",
    "d_model",
    "osVersion",
    "build",
    "clientVersion",
    "screen",
    "wg-sdk-token",
)


def _normalize_pt_pin(pin):
    s = str(pin or "").strip()
    if not s:
        return ""
    if not s.isascii():
        return quote(s, safe="")
    return s


def parse_device_fields(cookie_str):
    """按已知字段名边界切分 JD_COOKIE，100% 完整保留 User-Agent 内部所有分号，其余字段绝不吞入未知尾随 Cookie。"""
    text = str(cookie_str or "").strip()
    if not text:
        return {}
    found = list(_DEVICE_KEY_RE.finditer(text))
    if not found:
        return {}
    out = {}
    for idx, match in enumerate(found):
        start = match.end()
        end = found[idx + 1].start() if idx + 1 < len(found) else len(text)
        raw_key = match.group(1).lower()
        canon = _CANON_KEYS.get(raw_key, match.group(1))
        val = text[start:end].strip()
        if canon == "User-Agent":
            val = _TRAILING_UA_COOKIE_RE.sub("", val).rstrip(";").strip()
        else:
            val = val.split(";", 1)[0].strip()
        if canon == "pt_pin":
            val = _normalize_pt_pin(val)
        if val:
            out[canon] = val
    return out


def format_ordered_cookie(kv_map):
    """输出规范顺序的 JD_COOKIE 串：pt_key、pt_pin 在前，User-Agent 完整保留内部分号。"""
    parts = []
    used = set()
    for key in _PRIORITY_ORDER:
        val = str(kv_map.get(key) or "").strip().rstrip(";")
        if key == "pt_pin" and val:
            val = _normalize_pt_pin(val)
        if val:
            parts.append(f"{key}={val}")
            used.add(key)
    for key, val in kv_map.items():
        if key in used:
            continue
        v = str(val or "").strip().rstrip(";")
        if v:
            parts.append(f"{key}={v}")
    if not parts:
        return ""
    return ";".join(parts) + ";"


def _fallback_android_ua(release, model, client_version="16.2.86", build="101280"):
    os_ver = str(release or "14").split(".", 1)[0].strip() or "14"
    try:
        iv = int(os_ver)
        if iv < 10 or iv > 17:
            os_ver = "14"
    except Exception:
        os_ver = "14"
    mdl = str(model or "M2011K2C").strip() or "M2011K2C"
    cv = str(client_version or "16.2.86").strip() or "16.2.86"
    bld = str(build or "101280").strip() or "101280"
    return (
        f"jdapp;android;{cv};;;M/5.0;appBuild/{bld};ef/1;ep/%7B%7D;"
        f"Mozilla/5.0 (Linux; Android {os_ver}; {mdl} Build/UKQ1.230804.001; wv) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/120.0.0.0 Mobile Safari/537.36"
    )


def _ua_platform(ua):
    s = str(ua or "").strip()
    if len(s) < 40 or not s.lower().startswith("jdapp;"):
        return ""
    parts = [p.strip() for p in s.split(";")]
    if len(parts) < 4:
        return ""
    plat = parts[1].lower()
    if plat not in ("android", "iphone", "ios"):
        return ""
    if not re.match(r"^\d+(?:\.\d+)+$", parts[2]):
        return ""
    sl = s.lower()
    if "m/5.0" not in sl and "mozilla/" not in sl:
        return ""
    return "iPhone" if plat in ("iphone", "ios") else "Android"


def _valid_jd_ua(ua):
    return bool(_ua_platform(ua))


def _read_cookies(db_path):
    out = {}
    if not db_path or not os.path.isfile(db_path):
        return out
    conn = None
    try:
        if os.path.isfile(db_path + "-wal"):
            # 删除热拷贝可能失配的旧 -shm，让 SQLite 从 -wal 重建完整索引
            shm_path = db_path + "-shm"
            if os.path.isfile(shm_path):
                try:
                    os.remove(shm_path)
                except Exception:
                    pass
            conn = sqlite3.connect(db_path, timeout=5)
        else:
            uri_path = quote(os.path.abspath(db_path), safe="/:\\")
            conn = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True, timeout=5)
    except Exception:
        try:
            conn = sqlite3.connect(db_path, timeout=5)
        except Exception:
            return out

    try:
        placeholders = ",".join("?" for _ in _COOKIE_NAMES)
        cols = set()
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(cookies)").fetchall()}
        except Exception:
            pass
        if "last_access_utc" in cols:
            sql = f"select host_key, name, value, last_access_utc from cookies where name in ({placeholders})"
        elif "creation_utc" in cols:
            sql = f"select host_key, name, value, creation_utc from cookies where name in ({placeholders})"
        else:
            sql = f"select host_key, name, value, 0 from cookies where name in ({placeholders})"
        rows = conn.execute(sql, _COOKIE_NAMES).fetchall()
    except Exception:
        rows = []
    finally:
        try:
            conn.close()
        except Exception:
            pass

    rank = {}
    for row in rows:
        host = str(row[0] or "")
        name = str(row[1] or "")
        value = str(row[2] or "").strip()
        try:
            ts = int(row[3] or 0)
        except Exception:
            ts = 0
        if not name or not value:
            continue
        if host in (".jd.com", "jd.com"):
            host_score = 3
        elif host.endswith(".jd.com"):
            host_score = 2
        elif "jd.com" in host:
            host_score = 1
        else:
            host_score = 0
        score = (host_score, ts, len(value))
        if score > rank.get(name, (-1, -1, -1)):
            rank[name] = score
            out[name] = value
    return out


def _read_ua(xml_path):
    if not xml_path or not os.path.isfile(xml_path):
        return ""
    try:
        with open(xml_path, "rb") as handle:
            raw = handle.read().decode("utf-8", "replace")
    except Exception:
        return ""

    def _extract_from(chunk):
        m = re.search(r"jdapp;(?:android|iPhone|ios);", chunk, flags=re.I)
        if not m:
            return ""
        sub = chunk[m.start() : m.start() + 8192]
        end = sub.find("</string>")
        if end >= 0:
            sub = sub[:end]
        lt = sub.find("<")
        if lt >= 0:
            sub = sub[:lt]
        return html.unescape(sub).strip()

    idx = raw.find("XWebViewCacheUA")
    if idx >= 0:
        end_tag = raw.find("</string>", idx)
        elem = raw[idx : (end_tag + 9) if end_tag >= 0 else (idx + 8192)]
        cand = _extract_from(elem)
        if _valid_jd_ua(cand):
            return cand
    return _extract_from(raw)


def _valid_uuid(value):
    return bool(_UUID_RE.match(str(value or "").strip()))


def parse(cookies_db, hybrid_xml, mem_json="{}", device_json="{}"):
    try:
        mem = json.loads(mem_json) if mem_json else {}
        if not isinstance(mem, dict):
            mem = {}
    except Exception:
        mem = {}
    try:
        device = json.loads(device_json) if device_json else {}
        if not isinstance(device, dict):
            device = {}
    except Exception:
        device = {}

    ck = _read_cookies(cookies_db) if cookies_db and os.path.isfile(cookies_db) else {}
    ua = _read_ua(hybrid_xml) if hybrid_xml and os.path.isfile(hybrid_xml) else ""
    if not _valid_jd_ua(ua):
        ua = ""

    pt_key = ck.get("pt_key", "")
    pt_pin = ck.get("pt_pin", "")

    client_version = "16.2.86"
    build = ""
    if ua:
        parts = ua.split(";")
        if len(parts) > 2 and parts[2].strip():
            client_version = parts[2].strip()
        m = re.search(r"appBuild/(\d+)", ua)
        if m:
            build = m.group(1)
    if not build:
        build = str(device.get("build") or "101280")

    os_version = str(device.get("release") or "").strip()
    if not os_version and ua:
        m = re.search(r"Android (\d+(?:\.\d+)*)", ua)
        if m:
            os_version = m.group(1)
    if os_version and "." in os_version:
        os_version = os_version.split(".", 1)[0]
    if not os_version:
        os_version = "14"

    brand = str(device.get("brand") or "").strip() or "Xiaomi"
    model = str(device.get("model") or "").strip()
    if not model and ua:
        m = re.search(r";\s*([A-Za-z0-9 _.-]+?)\s+Build/", ua)
        if m:
            model = m.group(1).strip()
    if not model:
        model = "M2011K2C"

    # 若未从 hybrid.xml 抓到完整 jdapp;android UA，自动根据本机信息合成合规 UA，避免脚本报错无 client
    if not ua:
        ua = _fallback_android_ua(os_version, model, client_version, build)

    eid = ""
    css = ck.get("3AB9D23F7A4B3CSS", "")
    if css.startswith("jdd") and 100 <= len(css) <= 400:
        eid = css
    mem_eid = str(mem.get("eid") or "").strip()
    if not eid and mem_eid.startswith("jdd") and 100 <= len(mem_eid) <= 400:
        eid = mem_eid

    uuid = ""
    mem_uuid = str(mem.get("uuid") or "").strip()
    if _valid_uuid(mem_uuid):
        uuid = mem_uuid
    if not uuid:
        fpa = ck.get("shshshfpa", "")
        if fpa:
            head = fpa.split("-", 1)[0]
            hexed = re.sub(r"[^0-9a-fA-F]", "", head)
            if len(hexed) >= 32:
                uuid = hexed[:32]
    if not uuid:
        fb = str(mem.get("uuid_fallback") or "").strip()
        if _valid_uuid(fb):
            uuid = fb

    wg = str(mem.get("wg") or "").strip()
    if not (wg.startswith("jdd01") and len(wg) >= 90):
        wg = ""

    screen = str(mem.get("screen") or "").strip()
    if not re.match(r"^\d{2,5}[*x]\d{2,5}$", screen):
        screen = ""

    kv = {}
    if pt_key:
        kv["pt_key"] = pt_key
    if pt_pin:
        kv["pt_pin"] = pt_pin
    if ua:
        kv["User-Agent"] = ua
    if uuid:
        kv["uuid"] = uuid
    if eid:
        kv["x-api-eid-token"] = eid
    if brand:
        kv["d_brand"] = brand
    if model:
        kv["d_model"] = model
    if os_version:
        kv["osVersion"] = os_version
    if build:
        kv["build"] = build
    if client_version:
        kv["clientVersion"] = client_version
    if screen:
        kv["screen"] = screen
    if wg:
        kv["wg-sdk-token"] = wg

    text = format_ordered_cookie(kv)

    req_keys = (
        "pt_key",
        "pt_pin",
        "User-Agent",
        "uuid",
        "x-api-eid-token",
        "d_brand",
        "d_model",
        "osVersion",
        "build",
        "clientVersion",
    )
    missing = [k for k in req_keys if not kv.get(k)]
    if not wg:
        missing.append("wg-sdk-token")

    result = {
        "pt_key": pt_key,
        "pt_pin": pt_pin,
        "ua": ua,
        "eid": eid,
        "eid2": ck.get("3AB9D23F7A4B3C9B", ""),
        "uuid": uuid,
        "wg": wg,
        "screen": screen,
        "jd_cookie": text,
        "missing": missing,
        "mem_raw": mem,
    }
    return json.dumps(result, ensure_ascii=False)


def build_cookie(cookie_base, wg="", device_json="{}"):
    """合并 wg-sdk-token 到 JD_COOKIE，完整保留 User-Agent 内部所有分号，并自动修复曾被截断的 UA。"""
    kv = parse_device_fields(cookie_base)
    if not kv and cookie_base and str(cookie_base).strip():
        return str(cookie_base).strip()

    # 若存在 pt_key 且 User-Agent 缺失或曾被误截断（如仅剩 "jdapp"），自动补齐合法 Android 设备参数与 UA
    cur_ua = kv.get("User-Agent", "")
    if kv.get("pt_key") and not _valid_jd_ua(cur_ua):
        try:
            dev = json.loads(device_json) if device_json else {}
            if not isinstance(dev, dict):
                dev = {}
        except Exception:
            dev = {}
        brand = str(kv.get("d_brand") or dev.get("brand") or "Xiaomi").strip() or "Xiaomi"
        model = str(kv.get("d_model") or dev.get("model") or "M2011K2C").strip() or "M2011K2C"
        release = str(kv.get("osVersion") or dev.get("release") or "14").split(".", 1)[0].strip() or "14"
        cv = str(kv.get("clientVersion") or "16.2.86").strip() or "16.2.86"
        bld = str(kv.get("build") or "101280").strip() or "101280"
        kv.setdefault("d_brand", brand)
        kv.setdefault("d_model", model)
        kv.setdefault("osVersion", release)
        kv.setdefault("build", bld)
        kv.setdefault("clientVersion", cv)
        kv["User-Agent"] = _fallback_android_ua(release, model, cv, bld)

    wg_clean = str(wg or "").strip()
    if len(wg_clean) >= 80 or (wg_clean and not kv.get("wg-sdk-token")):
        kv["wg-sdk-token"] = wg_clean
    return format_ordered_cookie(kv)


def merge_cookie(existing_cookie, new_cookie, new_wg="", device_json="{}"):
    """将新抓取的凭证合并进已有凭证，完整保留 User-Agent/wg-token/eid/uuid 等有效字段，并防跨平台冲突。"""
    old_kv = parse_device_fields(existing_cookie)
    new_kv = parse_device_fields(new_cookie)

    merged = dict(old_kv)
    old_plat = _ua_platform(old_kv.get("User-Agent", ""))
    new_ua = new_kv.get("User-Agent", "")
    new_plat = _ua_platform(new_ua)
    if old_plat and new_plat and old_plat != new_plat:
        for stale_k in ("d_brand", "d_model", "osVersion", "build", "clientVersion", "client"):
            merged.pop(stale_k, None)

    for k, v in new_kv.items():
        if not v:
            continue
        if k == "wg-sdk-token" and len(v) < 80:
            continue
        if k == "x-api-eid-token" and len(v) < 60:
            continue
        if k == "User-Agent" and not _valid_jd_ua(v):
            continue
        merged[k] = v

    if new_plat and _valid_jd_ua(merged.get("User-Agent", "")):
        ua_parts = merged["User-Agent"].split(";")
        if len(ua_parts) > 2 and re.match(r"^\d+(?:\.\d+)+$", ua_parts[2].strip()):
            merged.setdefault("clientVersion", ua_parts[2].strip())
        bm = re.search(r"appBuild/(\d+)", merged["User-Agent"])
        if bm:
            merged.setdefault("build", bm.group(1))

    wg_clean = str(new_wg or "").strip()
    if len(wg_clean) >= 80:
        merged["wg-sdk-token"] = wg_clean

    # 修复可能残存的损坏 UA，并补齐基础设备参数
    if not _valid_jd_ua(merged.get("User-Agent", "")) and merged.get("pt_key"):
        try:
            dev = json.loads(device_json) if device_json else {}
            if not isinstance(dev, dict):
                dev = {}
        except Exception:
            dev = {}
        brand = str(merged.get("d_brand") or dev.get("brand") or "Xiaomi").strip() or "Xiaomi"
        model = str(merged.get("d_model") or dev.get("model") or "M2011K2C").strip() or "M2011K2C"
        release = str(merged.get("osVersion") or dev.get("release") or "14").split(".", 1)[0].strip() or "14"
        cv = str(merged.get("clientVersion") or "16.2.86").strip() or "16.2.86"
        bld = str(merged.get("build") or "101280").strip() or "101280"
        merged.setdefault("d_brand", brand)
        merged.setdefault("d_model", model)
        merged.setdefault("osVersion", release)
        merged.setdefault("clientVersion", cv)
        merged.setdefault("build", bld)
        merged["User-Agent"] = _fallback_android_ua(release, model, cv, bld)
    return format_ordered_cookie(merged)


def merge_manual_webview_cookie(existing_cookie, raw_webview_cookie, default_ua="", device_json="{}"):
    """将手动网页登录捕获的 Cookie 合并到已有 JD_COOKIE，保留完整设备参数与合法 jdapp;android UA。"""
    try:
        device = json.loads(device_json) if device_json else {}
        if not isinstance(device, dict):
            device = {}
    except Exception:
        device = {}

    # 网页 CookieManager 的原始串不含带分号的 User-Agent，按分号提取标准 HTTP cookie
    web_kv = {}
    for seg in str(raw_webview_cookie or "").split(";"):
        seg = seg.strip()
        if "=" not in seg:
            continue
        k, v = seg.split("=", 1)
        k, v = k.strip().lower(), v.strip()
        if k and v:
            web_kv[k] = v

    pt_key = web_kv.get("pt_key", "")
    pt_pin = _normalize_pt_pin(web_kv.get("pt_pin", ""))

    new_kv = {}
    if pt_key:
        new_kv["pt_key"] = pt_key
    if pt_pin:
        new_kv["pt_pin"] = pt_pin
    eid = web_kv.get("3ab9d23f7a4b3css", "")
    if eid.startswith("jdd") and 100 <= len(eid) <= 400:
        new_kv["x-api-eid-token"] = eid
    fpa = web_kv.get("shshshfpa", "")
    if fpa:
        hexed = re.sub(r"[^0-9a-fA-F]", "", fpa.split("-", 1)[0])
        if len(hexed) >= 32:
            new_kv["uuid"] = hexed[:32]
    existing_ua = parse_device_fields(existing_cookie).get("User-Agent", "")
    if not _valid_jd_ua(existing_ua) and _valid_jd_ua(default_ua):
        new_kv["User-Agent"] = str(default_ua).strip().rstrip(";")

    merged_str = merge_cookie(existing_cookie, format_ordered_cookie(new_kv), "", device_json)
    cur = parse_device_fields(merged_str)

    brand = str(device.get("brand") or "Xiaomi").strip() or "Xiaomi"
    model = str(device.get("model") or "M2011K2C").strip() or "M2011K2C"
    release = str(device.get("release") or "14").split(".", 1)[0].strip() or "14"
    cur.setdefault("d_brand", brand)
    cur.setdefault("d_model", model)
    cur.setdefault("osVersion", release)
    cur.setdefault("build", "101280")
    cur.setdefault("clientVersion", "16.2.86")

    if not _valid_jd_ua(cur.get("User-Agent", "")):
        if _valid_jd_ua(default_ua):
            cur["User-Agent"] = str(default_ua).strip().rstrip(";")
        else:
            cur["User-Agent"] = _fallback_android_ua(
                cur.get("osVersion", release),
                cur.get("d_model", model),
                cur.get("clientVersion", "16.2.86"),
                cur.get("build", "101280"),
            )

    final_cookie = format_ordered_cookie(cur)
    return json.dumps(
        {
            "pt_key": pt_key,
            "pt_pin": pt_pin,
            "wg": cur.get("wg-sdk-token", ""),
            "jd_cookie": final_cookie,
        },
        ensure_ascii=False,
    )
