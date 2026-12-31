"""掉线时间点高频检测调度（v1.1.3）。

纯函数模块，GUI 前台监控与后台守护进程共用：
- 用户在「不同掉线时间点」附近（可自定义前后窗口分钟数）提高检测频率；
- 离开窗口后恢复常规间隔，并在下一个窗口开始前提前唤醒；
- 支持跨午夜的时间点（如 23:59、00:00）。
"""

from __future__ import annotations

import re
import time
from datetime import datetime

DEFAULT_DROP_POINTS = ["00:00", "05:00", "08:00", "11:50", "14:00", "17:30", "18:30", "23:59"]
DEFAULT_DROP_POINTS_TEXT = ", ".join(DEFAULT_DROP_POINTS)
DEFAULT_WINDOW_MINUTES = 10
DEFAULT_FAST_SECONDS = 15
MIN_WINDOW_MINUTES = 0
MAX_WINDOW_MINUTES = 120
MIN_FAST_SECONDS = 5
MAX_FAST_SECONDS = 300
_SPLIT_RE = re.compile(r"[\s,，;；、]+")
_TIME_RE = re.compile(r"^(\d{1,2})[:：](\d{1,2})$")


def parse_time_points(value) -> list[str]:
    """把列表或逗号/空格分隔字符串规范化为去重排序的 HH:MM 列表；非法项忽略。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        tokens = [str(v) for v in value]
    else:
        tokens = _SPLIT_RE.split(str(value))
    out: set[str] = set()
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        m = _TIME_RE.match(token)
        if not m:
            continue
        hour, minute = int(m.group(1)), int(m.group(2))
        if 0 <= hour < 24 and 0 <= minute < 60:
            out.add(f"{hour:02d}:{minute:02d}")
    return sorted(out)


def points_text(value) -> str:
    return ", ".join(parse_time_points(value))


def window_minutes(cfg: dict) -> int:
    try:
        value = int(float((cfg or {}).get("drop_window_minutes", DEFAULT_WINDOW_MINUTES)))
    except Exception:
        value = DEFAULT_WINDOW_MINUTES
    return max(MIN_WINDOW_MINUTES, min(MAX_WINDOW_MINUTES, value))


def fast_seconds(cfg: dict) -> int:
    try:
        value = int(float((cfg or {}).get("drop_fast_seconds", DEFAULT_FAST_SECONDS)))
    except Exception:
        value = DEFAULT_FAST_SECONDS
    return max(MIN_FAST_SECONDS, min(MAX_FAST_SECONDS, value))


def window_state(cfg: dict, now_ts: float | None = None) -> tuple[bool, float, float]:
    """返回 (是否处于高频窗口, 距离当前窗口结束的秒数, 距离下一个窗口开始的秒数)。

    - 未配置时间点或窗口为 0 分钟时返回 (False, 0, 0)；
    - 处于窗口内时第三项为 0；
    - 不在窗口内时第二项为 0，第三项为距离下一次窗口开始的秒数。
    """
    pts = parse_time_points((cfg or {}).get("drop_points"))
    wmin = window_minutes(cfg)
    if not pts or wmin <= 0:
        return False, 0.0, 0.0
    now = datetime.fromtimestamp(time.time() if now_ts is None else float(now_ts))
    sec_now = now.hour * 3600 + now.minute * 60 + now.second + now.microsecond / 1_000_000.0
    window_sec = wmin * 60.0
    in_window = False
    until_end = 0.0
    next_start: float | None = None
    for text in pts:
        hour, minute = text.split(":")
        base = int(hour) * 3600 + int(minute) * 60
        for shift in (-86400.0, 0.0, 86400.0):
            start = base + shift - window_sec
            end = base + shift + window_sec
            if start <= sec_now < end:
                in_window = True
                until_end = max(until_end, end - sec_now)
            if start > sec_now:
                if next_start is None or start < next_start:
                    next_start = start
    if in_window:
        return True, until_end, 0.0
    if next_start is None:
        return False, 0.0, 86400.0
    return False, 0.0, max(0.0, float(next_start) - sec_now)


def next_delay(cfg: dict, normal_seconds: float, now_ts: float | None = None) -> tuple[float, bool]:
    """计算下一次检测应等待的秒数；返回 (delay_seconds, in_high_freq_window)。"""
    normal = max(1.0, float(normal_seconds))
    in_window, _until_end, next_start = window_state(cfg, now_ts)
    if in_window:
        return max(1.0, min(normal, float(fast_seconds(cfg)))), True
    if next_start > 0:
        return max(1.0, min(normal, next_start)), False
    return normal, False
