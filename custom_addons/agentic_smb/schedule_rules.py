"""When a scheduled workflow is due.

A schedule has one of two rules. ``business_day_close`` runs once for every business day, a number of minutes after
that day ended in the time zone of the store; the target of a run is the business day (``2026-11-09``). ``interval`` runs
once per slot of a fixed length; the target is the start of the slot in UTC (``2026-11-10T08:10Z``).

Nothing is due before the schedule was switched on: the first business day is the one that was running at that moment.
After a stop the missed business days are caught up, the oldest first, but only the last ``MAX_CATCH_UP_DAYS``; missed
interval slots are not caught up. All datetimes are naive UTC, as Odoo stores them. This file has no Odoo import.
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from .platform_limits import LIMITS
else:
    from platform_limits import LIMITS

BUSINESS_DAY_CLOSE, INTERVAL = 'business_day_close', 'interval'
_MINUTES = {BUSINESS_DAY_CLOSE: 'schedule.business_day_close_minutes', INTERVAL: 'schedule.interval_minutes'}
RANGES = {kind: (LIMITS[key]['min'], LIMITS[key]['max']) for kind, key in _MINUTES.items()}
BUSINESS_DATE = 'business_date'  # the subject field a business day schedule fills in for each run
MAX_CATCH_UP_DAYS = 7
MAX_ATTEMPTS = 3  # runs of one target, counting the failed ones
_SLOT = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z')
_SLOT_FORMAT = '%Y-%m-%dT%H:%MZ'
_EPOCH = datetime(1970, 1, 1)


class ScheduleError(ValueError):
    """A schedule or a target the rules refuse. ``code`` is a fixed identifier."""

    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(f'{code}: {detail}' if detail else code)


def check_rule(kind, minutes):
    if kind not in RANGES or type(minutes) is not int or not RANGES[kind][0] <= minutes <= RANGES[kind][1]:
        raise ScheduleError('schedule_rule_invalid')


def _zone(zone_name):
    try:
        return ZoneInfo(zone_name)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        raise ScheduleError('schedule_timezone_invalid', str(zone_name)) from error


def _day(text):
    try:
        day = date.fromisoformat(text)
    except (TypeError, ValueError) as error:
        raise ScheduleError('schedule_target_invalid') from error
    if day.isoformat() != text:
        raise ScheduleError('schedule_target_invalid')
    return day


def check_target(kind, target):
    if kind == BUSINESS_DAY_CLOSE:
        _day(target)
        return
    try:
        valid = isinstance(target, str) and _SLOT.fullmatch(target) and datetime.strptime(target, _SLOT_FORMAT)
    except ValueError:
        valid = False
    if not valid:
        raise ScheduleError('schedule_target_invalid')


def _local_day(moment, zone):
    return moment.replace(tzinfo=timezone.utc).astimezone(zone).date()


def _due_at(day, zone, delay_minutes):
    midnight = datetime.combine(day + timedelta(days=1), time.min, zone)
    return midnight.astimezone(timezone.utc).replace(tzinfo=None) + timedelta(minutes=delay_minutes)


def business_day_due_at(business_date, zone_name, delay_minutes):
    """The moment the run of one business day becomes due: the end of that day in the zone, plus the delay."""
    return _due_at(_day(business_date), _zone(zone_name), delay_minutes)


def _slot_start(now, every_minutes):
    minutes = int((now - _EPOCH).total_seconds() // 60)
    return _EPOCH + timedelta(minutes=minutes - minutes % every_minutes)


def due_targets(kind, minutes, now, zone_name, activated_at, done):
    """The targets a worker should run now, oldest first. ``done`` holds the targets that need no further run."""
    check_rule(kind, minutes)
    if activated_at is None:
        return []
    if kind == INTERVAL:
        slot = _slot_start(now, minutes).strftime(_SLOT_FORMAT)
        return [] if slot in done else [slot]
    zone = _zone(zone_name)
    first, day, days = _local_day(activated_at, zone), _local_day(now, zone), []
    while day >= first and len(days) < MAX_CATCH_UP_DAYS:
        if _due_at(day, zone, minutes) <= now:
            days.append(day.isoformat())
        day -= timedelta(days=1)
    return [target for target in reversed(days) if target not in done]


def next_due_at(kind, minutes, now, zone_name, activated_at, done):
    """When the next run becomes due: ``now`` when a target is waiting, ``None`` when the schedule was never switched on."""
    if activated_at is None:
        return None
    if due_targets(kind, minutes, now, zone_name, activated_at, done):
        return now
    if kind == INTERVAL:
        return _slot_start(now, minutes) + timedelta(minutes=minutes)
    zone = _zone(zone_name)
    day = max(_local_day(activated_at, zone), _local_day(now, zone) - timedelta(days=1))
    while day.isoformat() in done or _due_at(day, zone, minutes) <= now:
        day += timedelta(days=1)
    return _due_at(day, zone, minutes)


def fixed_fields(kind, subject_fields):
    """The subject fields a schedule keeps. A business day schedule fills the business day itself, so the workflow must take one."""
    if kind != BUSINESS_DAY_CLOSE:
        return tuple(subject_fields)
    if BUSINESS_DATE not in subject_fields:
        raise ScheduleError('schedule_subject_invalid')
    return tuple(name for name in subject_fields if name != BUSINESS_DATE)


def subject_for(kind, subject, target):
    """The subject of the run of one target."""
    return dict(subject, **{BUSINESS_DATE: target}) if kind == BUSINESS_DAY_CLOSE else dict(subject)


def may_retry(attempts):
    """Whether a target whose last run failed gets another run."""
    return attempts < MAX_ATTEMPTS


def _span(minutes):
    hours, rest = divmod(minutes, 60)
    return ' '.join(part for part in (f'{hours}시간' if hours else '', f'{rest}분' if rest else '') if part)


def describe_rule(kind, minutes):
    """The rule as the sentence a store manager reads."""
    if kind == INTERVAL:
        return f'{_span(minutes)}마다'
    return f'영업일이 끝나고 {_span(minutes)} 뒤' if minutes else '영업일이 끝난 직후'
