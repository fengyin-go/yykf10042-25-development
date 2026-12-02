"""航次补证用的时间字段解析：只认 HH:MM（业务时刻均为同一自然日）。"""
from __future__ import annotations


def minutes(value: object) -> int | None:
    """把「07:40」解析成当天分钟数；空值或格式不符返回 None，由调用方判缺测。"""
    text = str(value or "").strip()
    if len(text) < 5 or ":" not in text:
        return None
    hour, _, minute = text.partition(":")
    try:
        return int(hour) * 60 + int(minute)
    except ValueError:
        return None


def clock(day_minute: int) -> str:
    """分钟数还原成 HH:MM，用于把观测覆盖切到航次实际通过时刻。"""
    return f"{day_minute // 60:02d}:{day_minute % 60:02d}"
