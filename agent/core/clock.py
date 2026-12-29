"""业务时钟。演示及测试时间采用固定 UTC-5。"""

import os
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

EST = timezone(timedelta(hours=-5), "EST")
BEIJING_OFFSET = timedelta(hours=13)  # UTC+8 relative to fixed UTC-5
FIXED_NOW = datetime(2026, 4, 15, 15, 0, 0)
ENV_KEY = "WINGDESK_CLOCK"
MODES = ("fixed", "live")
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


@lru_cache(maxsize=1)
def _mode_from_env_file() -> str | None:
    try:
        from dotenv import dotenv_values
        return dotenv_values(_ENV_FILE).get(ENV_KEY)
    except Exception:
        return None


def mode() -> str:
    """当前时钟模式。进程环境变量优先（测试会强制设成 fixed），其次 agent/.env。"""
    m = (os.getenv(ENV_KEY) or _mode_from_env_file() or "live").strip().lower()
    if m not in MODES:
        raise ValueError(f"{ENV_KEY} 只能是 {MODES}，实际是 {m!r}")
    return m


def is_fixed() -> bool:
    return mode() == "fixed"


def now(fixed: bool | None = None) -> datetime:
    """当前时间（美东时间，不带时区信息，精确到秒）。fixed=True 时无论配置如何都返回固定时间。"""
    if fixed or (fixed is None and is_fixed()):
        return FIXED_NOW
    return datetime.now(EST).replace(tzinfo=None, microsecond=0)


def today(fixed: bool | None = None) -> date:
    return now(fixed).date()


def now_text(fixed: bool | None = None) -> str:
    """写进提示词的当前时间，例如 "2026-04-15 15:00:00（星期三，美国东部时间 EST）"。"""
    t = now(fixed)
    weekday = "一二三四五六日"[t.weekday()]
    bj = t + BEIJING_OFFSET
    return (f"{t:%Y-%m-%d %H:%M:%S}（星期{weekday}，美国东部时间 EST）"
            f" / {bj:%Y-%m-%d %H:%M:%S}（星期{'一二三四五六日'[bj.weekday()]}，北京时间）")


def day_label(days_from_today: int) -> str:
    """演示脚本用的中文日期，例如今天往后 5 天 -> "4 月 20 日"（fixed 模式下是 4 月 20 日）。"""
    d = today() + timedelta(days=days_from_today)
    return f"{d.month} 月 {d.day} 日"
