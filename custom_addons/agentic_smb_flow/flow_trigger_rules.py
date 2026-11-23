"""Time and weekday triggers for a store's time zone."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_CATCH_UP_DAYS = 7


def _zone(name):
    try:
        return ZoneInfo(name)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError('invalid store time zone') from error


def _utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _slot(day, at, zone):
    local = datetime.combine(day, time.fromisoformat(at))
    utc = local.replace(tzinfo=zone).astimezone(timezone.utc)
    return utc if utc.astimezone(zone).replace(tzinfo=None) == local else None


def due_weekly(trigger, now, zone_name, activated_at, completed):
    if activated_at is None:
        return []
    zone = _zone(zone_name)
    now, start = _utc(now), _utc(activated_at)
    local = now.astimezone(zone).date()
    targets = []
    for offset in reversed(range(MAX_CATCH_UP_DAYS)):
        day = local - timedelta(days=offset)
        if day.weekday() not in trigger['weekdays']:
            continue
        slot = _slot(day, trigger['at'], zone)
        target = day.isoformat()
        if slot is not None and start <= slot <= now and target not in completed:
            targets.append(target)
    return targets


def next_weekly(trigger, now, zone_name, activated_at, completed):
    if activated_at is None:
        return None
    if due_weekly(trigger, now, zone_name, activated_at, completed):
        return _utc(now).replace(tzinfo=None)
    zone = _zone(zone_name)
    after = max(_utc(now), _utc(activated_at))
    local = after.astimezone(zone).date()
    for offset in range(2 * MAX_CATCH_UP_DAYS):
        day = local + timedelta(days=offset)
        if day.weekday() in trigger['weekdays'] and day.isoformat() not in completed:
            slot = _slot(day, trigger['at'], zone)
            if slot is not None and slot > after:
                return slot.replace(tzinfo=None)
    return None
