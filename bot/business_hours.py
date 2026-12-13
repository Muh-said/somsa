import os
import re
from datetime import datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


SCHEDULE_PATTERN = re.compile(r"^(\d{2}:\d{2})-(\d{2}:\d{2})$")


def closed_message(
    *, schedule: str | None = None, timezone_name: str | None = None,
    now: datetime | None = None,
) -> str | None:
    schedule = (schedule if schedule is not None else os.getenv("BUSINESS_HOURS", "")).strip()
    if not schedule:
        return None

    match = SCHEDULE_PATTERN.fullmatch(schedule)
    if match is None:
        return "Buyurtmalar vaqtincha qabul qilinmayapti. Ish vaqti sozlamasini tekshiring."

    try:
        opening = time.fromisoformat(match.group(1))
        closing = time.fromisoformat(match.group(2))
        timezone = ZoneInfo(timezone_name or os.getenv("BUSINESS_TIMEZONE", "Asia/Tashkent"))
    except (ValueError, ZoneInfoNotFoundError):
        return "Buyurtmalar vaqtincha qabul qilinmayapti. Ish vaqti sozlamasini tekshiring."

    local_now = (now or datetime.now(timezone)).astimezone(timezone).time().replace(tzinfo=None)
    if opening == closing:
        is_open = True
    elif opening < closing:
        is_open = opening <= local_now < closing
    else:
        is_open = local_now >= opening or local_now < closing

    if is_open:
        return None
    return f"Hozir buyurtma qabul qilinmaydi. Ish vaqti: {schedule}."
