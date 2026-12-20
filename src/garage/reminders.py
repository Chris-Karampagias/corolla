"""When each maintenance rule is due, and the emails about it.

`evaluate` is pure (no network) and feeds both the pages and the cron.
`notify_due` sends at most one email per rule, baseline and level.
"""

from dataclasses import dataclass
from datetime import date

from django.db.models import Q
from django.utils import timezone

from .models import (
    MaintenanceRule,
    NotificationRecipient,
    ReminderNotice,
    ServiceRecord,
    Vehicle,
)
from .forecast import Estimate, Pace, estimate, pace
from .store import LOCAL_TZ

OK, SOON, OVERDUE = "ok", "soon", "overdue"


@dataclass
class Due:
    rule: MaintenanceRule
    last: ServiceRecord | None  # None: counted from the car's first use
    since_km: float
    since_date: date | None
    due_km: float | None
    due_date: date | None
    remaining_km: float | None
    remaining_days: int | None
    state: str
    pace: Pace | None = None
    estimate: Estimate | None = None

    @property
    def baseline(self) -> str:
        return f"record:{self.last.pk}" if self.last else "first-use"


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return date(year, month, min(day.day, days))


def _last_record(vehicle, rule):
    records = vehicle.services.all()
    if rule.counts_from == MaintenanceRule.CountsFrom.OIL_CHANGE:
        records = records.filter(
            Q(kind=ServiceRecord.Kind.OIL_CHANGE) | Q(includes_oil_change=True)
        )
    else:
        records = records.filter(kind=ServiceRecord.Kind.SERVICE)
    return records.order_by("-date", "-odometer_km").first()


_UNSET = object()


def evaluate(vehicle: Vehicle, rule: MaintenanceRule, today: date | None = None, current_pace=_UNSET) -> Due:
    today = today or timezone.now().astimezone(LOCAL_TZ).date()
    if current_pace is _UNSET:
        current_pace = pace(vehicle, today)
    last = _last_record(vehicle, rule)
    since_km = (last.odometer_km if last and last.odometer_km is not None else 0) or 0
    since_date = last.date if last else vehicle.first_use

    due_km = since_km + rule.interval_km if rule.interval_km else None
    due_date = (
        _add_months(since_date, rule.interval_months)
        if rule.interval_months and since_date
        else None
    )
    remaining_km = (
        due_km - vehicle.odometer_km if due_km is not None and vehicle.odometer_km is not None else None
    )
    remaining_days = (due_date - today).days if due_date else None

    if (remaining_km is not None and remaining_km <= 0) or (
        remaining_days is not None and remaining_days <= 0
    ):
        state = OVERDUE
    elif (remaining_km is not None and remaining_km <= rule.warn_km) or (
        remaining_days is not None and remaining_days <= rule.warn_days
    ):
        state = SOON
    else:
        state = OK
    expected = None if state == OVERDUE else estimate(remaining_km, due_date, current_pace, today)
    return Due(
        rule, last, since_km, since_date, due_km, due_date, remaining_km, remaining_days, state,
        current_pace, expected,
    )


def evaluate_all(vehicle: Vehicle) -> list[Due]:
    current_pace = pace(vehicle)
    return [
        evaluate(vehicle, rule, current_pace=current_pace)
        for rule in MaintenanceRule.objects.filter(active=True)
    ]


def describe_estimate(due: Due) -> str:
    """The expected day in words, for emails."""
    expected = due.estimate
    if not expected:
        return ""
    if expected.by_time:
        return f"Εκτίμηση: στις {expected.day:%d/%m/%Y}, γιατί θα φτάσει πρώτα το όριο του χρόνου."
    span = f"από {expected.earliest:%d/%m} έως {expected.latest:%d/%m/%Y}" if expected.latest else ""
    return (
        f"Εκτίμηση: γύρω στις {expected.day:%d/%m/%Y}"
        + (f" ({span})" if span else "")
        + f", με τα περίπου {due.pace.km_per_day:.0f} km που κάνεις την ημέρα."
    )


def _fmt_km(value) -> str:
    return f"{value:,.0f}".replace(",", ".")


def describe(due: Due) -> str:
    parts = []
    if due.remaining_km is not None:
        parts.append(
            f"σε {_fmt_km(due.remaining_km)} km (στα {_fmt_km(due.due_km)} km)"
            if due.remaining_km > 0
            else f"έχει περάσει κατά {_fmt_km(-due.remaining_km)} km (ήταν στα {_fmt_km(due.due_km)} km)"
        )
    if due.remaining_days is not None:
        when = due.due_date.strftime("%d/%m/%Y")
        parts.append(
            f"σε {due.remaining_days} ημέρες ({when})"
            if due.remaining_days > 0
            else f"έχει περάσει κατά {-due.remaining_days} ημέρες (ήταν {when})"
        )
    return ", ή ".join(parts) or "χωρίς όριο"


def compose(vehicle: Vehicle, due: Due) -> tuple[str, str]:
    """Subject and plain text of a reminder email."""
    verb = "Έχει περάσει" if due.state == OVERDUE else "Πλησιάζει"
    subject = f"{verb}: {due.rule.name} · {vehicle}"
    since = (
        f"Τελευταία φορά: {due.last.date:%d/%m/%Y} στα {_fmt_km(due.since_km)} km."
        if due.last
        else "Δεν υπάρχει καταχώρηση· μετράει από την πρώτη χρήση του αυτοκινήτου."
    )
    lines = [
        f"{due.rule.name}: {describe(due)}.",
        "",
        since,
        f"Τώρα: {_fmt_km(vehicle.odometer_km or 0)} km.",
        *([describe_estimate(due)] if due.estimate else []),
        "",
        "Όταν γίνει, κατέγραψέ το στην εφαρμογή για να ξεκινήσει η νέα μέτρηση.",
    ]
    return subject, "\n".join(lines)


def notify_due(vehicle: Vehicle) -> list[ReminderNotice]:
    """Email every rule that is due soon or overdue and not yet emailed."""
    from .mail import MailError, send

    recipients = list(
        NotificationRecipient.objects.filter(active=True).values_list("email", flat=True)
    )
    notices = []
    for due in evaluate_all(vehicle):
        if due.state == OK or not recipients:
            continue
        exists = ReminderNotice.objects.filter(
            rule=due.rule, vehicle=vehicle, baseline=due.baseline, level=due.state
        ).exists()
        if exists:
            continue
        subject, text = compose(vehicle, due)
        errors = []
        for address in recipients:
            try:
                send(address, subject, text)
            except MailError as error:
                errors.append(f"{address}: {error}")
        notices.append(
            ReminderNotice.objects.create(
                rule=due.rule,
                vehicle=vehicle,
                baseline=due.baseline,
                level=due.state,
                recipients=recipients,
                ok=not errors,
                error="\n".join(errors),
            )
        )
    return notices
