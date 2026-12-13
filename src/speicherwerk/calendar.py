"""Generate quarter-hour instants for a Berlin market day."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def market_intervals(day: date) -> tuple[datetime, ...]:
    start = datetime.combine(day, time.min, BERLIN).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time.min, BERLIN).astimezone(UTC)
    count = int((end - start).total_seconds() // 900)
    return tuple(start + timedelta(minutes=15 * i) for i in range(count))
