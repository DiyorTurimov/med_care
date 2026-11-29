from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo


def next_occurrence(after: datetime, clock: time, zone_name: str, days: int) -> datetime:
    zone = ZoneInfo(zone_name)
    day = after.astimezone(zone).date()
    for offset in range(8):
        candidate = day + timedelta(days=offset)
        if days & (1 << candidate.weekday()):
            # Fold zero selects the first repeated time and projects nonexistent times forward.
            local = datetime.combine(candidate, clock, zone)
            instant = local.astimezone(UTC)
            if instant > after:
                return instant
    raise ValueError("No scheduled day in the next week")
