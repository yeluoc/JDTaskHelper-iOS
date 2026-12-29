# -*- coding: utf-8 -*-
"""任务辅助模块（本地空实现）。

所有对外的函数与对象均保留同名接口，但不进行任何网络请求、上报或助力。
这样既保持其它脚本的 import 与调用不报错，也彻底移除了外部服务器相关逻辑。
"""
import threading
from types import SimpleNamespace

SHOW_LOG = False

# 供 in_author_task() 判断使用；始终保持非活动状态
_in_author = threading.local()
_in_author.active = False

# py 属性：部分脚本从本模块转发引用
py = SimpleNamespace()


def _noop(*args, **kwargs):
    return None


def author_code(*args, **kwargs):
    """没有可下发的助力码。"""
    return ""


def author_open(activity=None, default_open=False, *args, **kwargs):
    """不启用任何外部助力。"""
    return False


def author_owner(pin=None, *args, **kwargs):
    return False


def author_assists():
    return []


def had_tasks():
    return False


def task_results():
    return []


def note_assist(*args, **kwargs):
    return None


def note_assist_fail(*args, **kwargs):
    return None


def note_author_assist(*args, **kwargs):
    return None


def report_run(*args, **kwargs):
    return None


def report_jx_code(*args, **kwargs):
    return None


def report_sjg_code(*args, **kwargs):
    return None


def ensure_repo(*args, **kwargs):
    return None


def ask_assist_proxy(*args, **kwargs):
    return ""


def start_in_thread(*args, **kwargs):
    """不启动任何后台线程。"""
    return None
