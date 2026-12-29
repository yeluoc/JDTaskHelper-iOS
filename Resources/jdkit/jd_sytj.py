# -*- coding: utf-8 -*-
'''
new Env('收益统计');
30 23 * * * jd_sytj.py
版本：20261130
'''
"""
按脚本列出各账号最近三天的京豆、红包、水滴和种豆收获值，三天合计下面再列最近六个月。

只统计本库脚本运行获得的京豆，读 cache/earnings，不请求京东。
一个账号一个文件。各活动脚本写入京豆和红包。东东农场、东东农场转盘同时写入领到的水滴。种豆得豆同时写入收进成长值的收获值。
每日明细只留最近三天。月份汇总另存，只留最近六个月。两边都空了才删账号文件。
当前库里的每个任务都会列出，没运行过的也占一行，没有记录的日期显示为 -。
不想看的任务名写进 HIDDEN_SCRIPTS。
这个脚本不读 JD_COOKIE。
"""

import os
import re
from typing import Any, Dict, List, Optional

from account_common import (
    clean_earnings,
    earnings_dates,
    earnings_money,
    earnings_months,
    load_all_earnings,
    notify,
    queue_earnings_merged,
    queue_earnings_report,
    run_entry,
)
from task_common import as_int

# 不展示的脚本。填文件头 new Env('名称') 里的任务名。
HIDDEN_SCRIPTS = (
      "收益统计",
      "捕鱼助力",
      "刮京豆助力",
      "晒家大赛",
      "赚话费",
      "豆子7天统计",
      "一键完成",
      "试用免费申领",
      "流感季守护",
)


# 脚本名后面的竖线用全角空格对齐。半角空格和汉字不等宽，补出来的竖线会岔开。
GAIN_KINDS = ("beans", "red", "water", "harvest")
GAIN_LABELS = {"beans": "🥔", "red": "🧧", "water": "💧", "harvest": "🟢"}


def gain_parts(beans: Any, red: Any, water: Any = 0, harvest: Any = 0) -> Dict[str, str]:
    bean_count = as_int(beans)
    try:
        cash = float(red or 0)
    except (TypeError, ValueError):
        cash = 0.0
    water_count = as_int(water)
    harvest_count = as_int(harvest)
    parts = {}
    if bean_count or (cash <= 0 and water_count <= 0 and harvest_count <= 0):
        parts["beans"] = f"{GAIN_LABELS['beans']}x{bean_count}"
    if cash > 0:
        parts["red"] = f"{GAIN_LABELS['red']}x{earnings_money(cash)}"
    if water_count > 0:
        parts["water"] = f"{GAIN_LABELS['water']}x{water_count}"
    if harvest_count > 0:
        parts["harvest"] = f"{GAIN_LABELS['harvest']}x{harvest_count}"
    return parts


def format_gain(beans: Any, red: Any, water: Any = 0, harvest: Any = 0) -> str:
    parts = gain_parts(beans, red, water, harvest)
    return " ".join(parts[kind] for kind in GAIN_KINDS if kind in parts)


def day_label(day: str) -> str:
    return f"{day[4:6]}.{day[6:8]}"


def month_label(month: str) -> str:
    return f"{month[:4]}.{month[4:6]}"


def hidden_names() -> set:
    return {str(name).strip() for name in HIDDEN_SCRIPTS if str(name).strip()}


def library_script_names() -> List[str]:
    """本库 jd_ 入口的任务名，按文件名排序。隐藏的不列出。"""
    hidden = hidden_names()
    folder = os.path.dirname(os.path.abspath(__file__))
    names = []
    seen = set()
    for filename in sorted(os.listdir(folder)):
        if not filename.startswith("jd_") or not filename.endswith(".py"):
            continue
        try:
            with open(os.path.join(folder, filename), "r", encoding="utf-8") as handle:
                head = handle.read(4096)
        except OSError:
            continue
        matched = re.search(r"""new Env\(\s*['"](.+?)['"]\s*\)""", head)
        if not matched:
            continue
        name = matched.group(1).strip()
        if not name or name in hidden or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def script_names(rows: List[Dict[str, Any]], window: List[str]) -> List[str]:
    hidden = hidden_names()
    names = library_script_names()
    seen = set(names)
    extras = []
    for row in rows:
        days = row.get("days") or {}
        for day in window:
            for name in days.get(day) or {}:
                if name in hidden or name in seen:
                    continue
                seen.add(name)
                extras.append(name)
    return names + sorted(extras)


def sum_gain(items: List[Dict[str, Any]]) -> str:
    beans = 0
    red = 0.0
    water = 0
    harvest = 0
    for item in items:
        beans += as_int(item.get("beans"))
        try:
            red += float(item.get("red") or 0)
        except (TypeError, ValueError):
            pass
        water += as_int(item.get("water"))
        harvest += as_int(item.get("harvest"))
    if beans <= 0 and red <= 0 and water <= 0 and harvest <= 0:
        return "-"
    return format_gain(beans, red, water, harvest)


def cell_text(parts: Optional[Dict[str, str]], kinds: List[str]) -> str:
    if parts is None:
        return "-"
    if len(kinds) <= 1:
        return parts.get(kinds[0], "-") if kinds else "-"
    return "\n".join(parts.get(kind, "") for kind in kinds)


def account_lines(days: Dict[str, Any], names: List[str], window: List[str]) -> List[List[str]]:
    if not names:
        return []
    body = []
    for name in names:
        cells = []
        for day in window:
            item = (days.get(day) or {}).get(name)
            cells.append(gain_parts(item.get("beans"), item.get("red"), item.get("water"), item.get("harvest")) if isinstance(item, dict) else None)
        kinds = [kind for kind in GAIN_KINDS if any(cell and kind in cell for cell in cells)]
        body.append([name] + [cell_text(cell, kinds) for cell in cells])
    header = ["脚本"] + [day_label(day) for day in window]
    return [header] + body


def day_total_lines(days: Dict[str, Any], names: List[str], window: List[str]) -> List[str]:
    lines = []
    for day in window:
        bucket = []
        for name in names:
            item = (days.get(day) or {}).get(name)
            if isinstance(item, dict):
                bucket.append(item)
        lines.append(f"{day_label(day)}  {sum_gain(bucket)}")
    return lines


def month_total_lines(months: Dict[str, Any], window: List[str]) -> List[str]:
    hidden = hidden_names()
    lines = []
    for month in window:
        bucket = []
        scripts = months.get(month) or {}
        if isinstance(scripts, dict):
            for name, item in scripts.items():
                if name in hidden or not isinstance(item, dict):
                    continue
                bucket.append(item)
        lines.append(f"{month_label(month)}  {sum_gain(bucket)}")
    return lines


def display_width(text: str) -> int:
    width = 0
    for char in text:
        width += 2 if ord(char) > 127 else 1
    return width


def to_fullwidth(text: str) -> str:
    chars = []
    for char in text:
        code = ord(char)
        if 0x21 <= code <= 0x7E:
            chars.append(chr(code - 0x21 + 0xFF01))
        else:
            chars.append(char)
    return "".join(chars)


def pad_name(text: str, width: int) -> str:
    full = to_fullwidth(text)
    gap = width - len(full)
    return full + ("\u3000" * gap if gap > 0 else "")


def pad_cell(text: str, width: int) -> str:
    gap = width - display_width(text)
    return text + (" " * gap if gap > 0 else "")


def render_table(rows: List[List[str]]) -> str:
    expanded = []
    for row in rows:
        cells = [str(cell).split("\n") for cell in row]
        height = max(len(cell) for cell in cells)
        cells = [cell + [""] * (height - len(cell)) for cell in cells]
        for index in range(height):
            expanded.append([cell[index] for cell in cells])
    name_width = max(len(to_fullwidth(line[0])) for line in expanded)
    widths = [0] * (len(rows[0]) - 1)
    for line in expanded:
        for index, cell in enumerate(line[1:]):
            widths[index] = max(widths[index], display_width(cell))
    border = "+" + "－" * (name_width + 2) + "+" + "+".join("-" * (width + 2) for width in widths) + "+"
    body = [border, format_line(expanded[0], name_width, widths), border]
    body.extend(format_line(line, name_width, widths) for line in expanded[1:])
    body.append(border)
    return "\n".join(body)


def format_line(cells: List[str], name_width: int, widths: List[int]) -> str:
    name = "\u3000" + pad_name(cells[0], name_width) + "\u3000"
    days = "|".join(" " + pad_cell(cell, widths[index]) + " " for index, cell in enumerate(cells[1:]))
    return "|" + name + "|" + days + "|"


def table_lines(title: str, lines: List[List[str]], totals: List[str], months: Optional[List[str]] = None) -> List[str]:
    """和 print_table 打出来的是同一张表。"""
    body = [f"======== {title} ========"]
    if not lines:
        body.append("这三天没有京豆或红包")
    else:
        body.extend(render_table(lines).splitlines())
        body.extend(totals)
    if months:
        body.append("----------------")
        body.extend(months)
    return body


def print_table(title: str, lines: List[List[str]], totals: List[str], months: Optional[List[str]] = None) -> None:
    print()
    for line in table_lines(title, lines, totals, months):
        print(line)


def merged_days(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    days: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in rows:
        for day, scripts in (row.get("days") or {}).items():
            if not isinstance(scripts, dict):
                continue
            bucket = days.setdefault(str(day), {})
            for name, item in scripts.items():
                if not isinstance(item, dict):
                    continue
                current = bucket.setdefault(str(name), {"beans": 0, "red": 0.0, "water": 0, "harvest": 0})
                current["beans"] += as_int(item.get("beans"))
                try:
                    current["red"] = round(float(current["red"]) + float(item.get("red") or 0), 2)
                except (TypeError, ValueError):
                    pass
                current["water"] += as_int(item.get("water"))
                current["harvest"] += as_int(item.get("harvest"))
    return days


def merged_months(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    months: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in rows:
        for month, scripts in (row.get("months") or {}).items():
            if not isinstance(scripts, dict):
                continue
            bucket = months.setdefault(str(month), {})
            for name, item in scripts.items():
                if not isinstance(item, dict):
                    continue
                current = bucket.setdefault(str(name), {"beans": 0, "red": 0.0, "water": 0, "harvest": 0})
                current["beans"] += as_int(item.get("beans"))
                try:
                    current["red"] = round(float(current["red"]) + float(item.get("red") or 0), 2)
                except (TypeError, ValueError):
                    pass
                current["water"] += as_int(item.get("water"))
                current["harvest"] += as_int(item.get("harvest"))
    return months


def report_lines(
    days: Dict[str, Any],
    names: List[str],
    window: List[str],
    months: Dict[str, Any],
    month_window: List[str],
    title: str,
) -> List[str]:
    """推送和终端用同一张表。"""
    return table_lines(
        title,
        account_lines(days, names, window),
        day_total_lines(days, names, window),
        month_total_lines(months, month_window),
    )


def main() -> None:
    notify(
        "只统计本库脚本运行获得的🥔,本地统计不调查询接口",
        "按脚本列出各账号最近三天的京豆、红包、水滴和种豆收获值，并删除三天前的记录。记录在 cache/earnings，一个账号一个文件。没运行过的脚本也列出。",
    )
    removed_days, removed_files = clean_earnings()
    if removed_days or removed_files:
        print(f"已删除三天前的记录：{removed_days} 天，账号文件 {removed_files} 个")
    window = earnings_dates()
    month_window = earnings_months()
    shown = []
    for row in load_all_earnings():
        days = row.get("days") or {}
        months = row.get("months") or {}
        if any(day in days for day in window) or any(month in months for month in month_window):
            shown.append(row)
    if not shown:
        print("最近三天没有京豆或红包记录")
        return
    names = script_names(shown, window)
    for row in shown:
        days = row.get("days") or {}
        months = row.get("months") or {}
        print_table(
            f"账号 {row.get('pin')}",
            account_lines(days, names, window),
            day_total_lines(days, names, window),
            month_total_lines(months, month_window),
        )
        pin = str(row.get("pin") or "")
        queue_earnings_report(
            pin,
            report_lines(days, names, window, months, month_window, f"账号 {pin}"),
        )
    if len(shown) > 1:
        days = merged_days(shown)
        months = merged_months(shown)
        print_table(
            "全部账号",
            account_lines(days, names, window),
            day_total_lines(days, names, window),
            month_total_lines(months, month_window),
        )
        queue_earnings_merged(report_lines(days, names, window, months, month_window, "全部账号"))


if __name__ == "__main__":
    run_entry(main)
