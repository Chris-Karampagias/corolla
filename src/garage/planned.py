"""The scheduled Toyota services still ahead: when each is due, the day it is
expected at the current pace, and its cost by Toyota's price list; and the
oil changes the oil rule asks for between them.

The services done so far are the records of kind «Service»: with one done,
the next is the second of the list (30.000 km). The first one ahead is due
where the service rule says (its km or months from the last service); each
one after it one interval later.

Each Toyota service changes the oil too, so an extra oil change comes only
when the oil rule falls due before the next service. One due less than
MERGE_DAYS before a service is left to the service.
"""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from . import service_prices
from .forecast import Estimate, Pace, estimate
from .models import MaintenanceRule, ServicePrice, ServiceRecord, Vehicle
from .reminders import OVERDUE, _add_months, evaluate
from .store import LOCAL_TZ

MERGE_DAYS = 30
OIL_CHANGE_HOURS = Decimal("0.5")  # labour for an oil change alone, at the dealer's rate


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


def total(items: list[Planned], within_days: int, today: date | None = None, oil: list | None = None) -> Decimal:
    """What the services (and the oil changes, if given) expected in the next
    `within_days` cost."""
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    services = sum(
        (item.price.total for item in items if item.estimate and (item.estimate.day - today).days <= within_days),
        Decimal(0),
    )
    return services + sum((o.cost for o in oil or [] if (o.day - today).days <= within_days), Decimal(0))


@dataclass
class OilChange:
    day: date  # expected, at the current pace
    km: int
    cost: Decimal
    overdue: bool = False


def _cent(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _is_oil(part: dict) -> bool:
    text = (part.get("description") or "").lower()
    return "λάδ" in text or "λαδ" in text or "κάρτερ" in text or "καρτερ" in text


def oil_change_cost(rule: MaintenanceRule | None) -> tuple[Decimal | None, str]:
    """One oil change: the rule's own cost, or Toyota's price for the oil,
    the oil filter and the sump gasket, with OIL_CHANGE_HOURS of labour at
    the dealer's rate, with VAT. Also says where the figure comes from."""
    if rule and rule.cost:
        return rule.cost, "rule"
    price = ServicePrice.objects.order_by("km").first()
    if not price or not price.labour_hours:
        return None, ""
    parts = sum(
        (Decimal(str(p.get("price") or 0)) * Decimal(str(p.get("quantity") or 1)) for p in price.parts if _is_oil(p)),
        Decimal(0),
    )
    net_before = price.parts_total + price.labour
    vat_rate = price.vat / net_before if net_before else Decimal("0.24")
    labour = price.labour / price.labour_hours * OIL_CHANGE_HOURS
    return _cent((parts + labour) * (1 + vat_rate)), "toyota"


def oil_rule() -> MaintenanceRule | None:
    return (
        MaintenanceRule.objects.filter(active=True, counts_from=MaintenanceRule.CountsFrom.OIL_CHANGE)
        .order_by("pk")
        .first()
    )


def with_oil(items: list[Planned], oil: list[OilChange], today: date | None = None) -> list[tuple]:
    """The services in order, each with the oil changes that come before it."""
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    rows, rest = [], list(oil)
    for item in items:
        day = item.estimate.day if item.estimate else today
        before = [o for o in rest if o.day < day]
        rest = rest[len(before):]
        rows.append((before, item))
    return rows


def oil_changes(vehicle: Vehicle | None, current_pace: Pace | None, items: list[Planned],
                today: date | None = None) -> list[OilChange]:
    """The oil changes due between the services ahead, up to the last one."""
    rule = oil_rule()
    if not vehicle or not rule or not current_pace or not (rule.interval_km or rule.interval_months):
        return []
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    per_day = current_pace.km_per_day
    odometer = vehicle.odometer_km or 0
    cost, _ = oil_change_cost(rule)
    if cost is None or per_day <= 0:
        return []

    def km_on(day):
        return odometer + per_day * (day - today).days

    def day_at(km):
        return today + timedelta(days=max(0, math.ceil((km - odometer) / per_day)))

    first = evaluate(vehicle, rule, today, current_pace=current_pace)
    next_km, next_date = first.due_km, first.due_date
    services = [
        (item.estimate.day if item.estimate else today, any(_is_oil(p) for p in item.price.parts))
        for item in items
    ]
    if not services:
        return []
    end = services[-1][0]
    out = []
    for service_day, with_oil in [*services, (end + timedelta(days=1), False)]:
        while True:
            days = [d for d in (day_at(next_km) if next_km is not None else None, next_date) if d]
            if not days:
                break
            day = max(today, min(days))
            if day > end or (service_day - day).days <= MERGE_DAYS:
                break
            out.append(OilChange(day, round(km_on(day)), cost, overdue=not out and first.state == OVERDUE))
            next_km = km_on(day) + rule.interval_km if rule.interval_km else None
            next_date = _add_months(day, rule.interval_months) if rule.interval_months else None
        if with_oil and service_day <= end:  # the service changes the oil as well
            next_km = km_on(service_day) + rule.interval_km if rule.interval_km else None
            next_date = _add_months(service_day, rule.interval_months) if rule.interval_months else None
    return out
