"""How many km a day the car does, and so when a km mark will be reached.

The pace is a weighted average of the daily km of the last 12 weeks, recent
days counting more (half weight after 4 weeks). The range comes from the
slower and the faster weeks of the same period (25th and 75th percentile).
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .models import Trip, Vehicle
from .store import LOCAL_TZ

WINDOW_DAYS = 84
HALF_LIFE_DAYS = 28
MIN_DAYS = 14  # less than two weeks of trips says too little


@dataclass
class Pace:
    km_per_day: float
    slow_km_per_day: float
    fast_km_per_day: float
    days: int


@dataclass
class Estimate:
    day: date  # the expected day
    earliest: date
    latest: date | None  # None: at the slow pace it is never reached
    by_time: bool  # the time limit comes before the km


def _percentile(values, share):
    values = sorted(values)
    position = (len(values) - 1) * share
    low, high = math.floor(position), math.ceil(position)
    return values[low] + (values[high] - values[low]) * (position - low)


def pace(vehicle: Vehicle, today: date | None = None) -> Pace | None:
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    last_day = today - timedelta(days=1)  # today is not over yet
    trips = Trip.counted.filter(  # estimated days are km driven too
        vehicle=vehicle,
        start_at__gte=datetime.combine(today - timedelta(days=WINDOW_DAYS + 1), time.min, tzinfo=LOCAL_TZ),
    ).values_list("start_at", "distance_km")
    daily = defaultdict(float)
    for start_at, km in trips:
        day = start_at.astimezone(LOCAL_TZ).date()
        if day <= last_day:
            daily[day] += km or 0
    if not daily:
        return None
    first_day = max(min(daily), last_day - timedelta(days=WINDOW_DAYS - 1))
    days = (last_day - first_day).days + 1
    if days < MIN_DAYS:
        return None

    weighted = total_weight = 0.0
    for offset in range(days):
        day = last_day - timedelta(days=offset)
        weight = 0.5 ** (offset / HALF_LIFE_DAYS)
        weighted += weight * daily.get(day, 0.0)
        total_weight += weight
    km_per_day = weighted / total_weight

    weeks = [
        sum(daily.get(last_day - timedelta(days=7 * week + d), 0.0) for d in range(7)) / 7
        for week in range(days // 7)
    ]
    if len(weeks) >= 3:
        slow, fast = _percentile(weeks, 0.25), _percentile(weeks, 0.75)
    else:
        slow = fast = km_per_day
    return Pace(km_per_day, min(slow, km_per_day), max(fast, km_per_day), days)


def estimate(remaining_km, due_date, current: Pace | None, today: date | None = None) -> Estimate | None:
    """When a rule falls due: at the km mark or at its date, whichever first."""
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    if remaining_km is None or remaining_km <= 0 or not current or current.km_per_day <= 0:
        if due_date and due_date > today:
            return Estimate(due_date, due_date, due_date, by_time=True)
        return None

    def at(km_per_day):
        return today + timedelta(days=math.ceil(remaining_km / km_per_day)) if km_per_day > 0 else None

    day, earliest, latest = at(current.km_per_day), at(current.fast_km_per_day), at(current.slow_km_per_day)
    if due_date and due_date <= day:
        return Estimate(due_date, min(earliest, due_date), due_date, by_time=True)
    if due_date and (latest is None or latest > due_date):
        latest = due_date
    return Estimate(day, earliest, latest, by_time=False)
