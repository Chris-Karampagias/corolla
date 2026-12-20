"""The scheduled Toyota services still ahead: when each is due, the day it is
expected at the current pace, and its cost by Toyota's price list.

The services done so far are the records of kind «Service»: with one done,
the next is the second of the list (30.000 km). The first one ahead is due
where the service rule says (its km or months from the last service); each
one after it one interval later.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.utils import timezone

from . import service_prices
from .forecast import Estimate, Pace, estimate
from .models import MaintenanceRule, ServicePrice, ServiceRecord, Vehicle
from .reminders import _add_months, evaluate
from .store import LOCAL_TZ


@dataclass
class Planned:
    price: ServicePrice
    number: int  # the service's place in Toyota's list: 1 for 15.000 km
    due_km: int | None
    due_date: date | None
    estimate: Estimate | None


def planned(vehicle: Vehicle | None, current_pace: Pace | None, today: date | None = None) -> list[Planned]:
    prices = service_prices.price_list()
    if not vehicle or not prices:
        return []
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    done = ServiceRecord.objects.filter(vehicle=vehicle, kind=ServiceRecord.Kind.SERVICE).count()
    rule = (
        MaintenanceRule.objects.filter(active=True, counts_from=MaintenanceRule.CountsFrom.SERVICE)
        .order_by("pk")
        .first()
    )
    first = evaluate(vehicle, rule, today, current_pace=current_pace) if rule else None
    items = []
    for step, price in enumerate(prices[done:]):
        due_km = due_date = None
        if first:
            if first.due_km is not None:
                due_km = round(first.due_km + step * (rule.interval_km or 0))
            if first.due_date:
                due_date = _add_months(first.due_date, step * (rule.interval_months or 0))
        remaining = due_km - vehicle.odometer_km if due_km is not None and vehicle.odometer_km is not None else None
        overdue = (remaining is not None and remaining <= 0) or (due_date is not None and due_date <= today)
        expected = None if overdue else estimate(remaining, due_date, current_pace, today)
        items.append(Planned(price, done + step + 1, due_km, due_date, expected))
    return items


def total(items: list[Planned], within_days: int, today: date | None = None) -> Decimal:
    """What the services expected in the next `within_days` cost."""
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    return sum(
        (item.price.total for item in items if item.estimate and (item.estimate.day - today).days <= within_days),
        Decimal(0),
    )
