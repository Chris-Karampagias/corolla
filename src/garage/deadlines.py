"""Dates the car's papers run out: the insurance and the technical check (ΚΤΕΟ).

They are listed on the reminders and insurance pages, given to the Βοηθός,
and emailed a month before, 14 days before and once they have passed: one
email per date and level, kept as a ReminderNotice without a rule (its
baseline is the key).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.urls import reverse

from .models import InsurancePolicy, NotificationRecipient, ReminderNotice, ServiceRecord, Vehicle

SOON_DAYS = 30
LAST_CALL_DAYS = 14  # a second email, two weeks before
KTEO_FIRST_YEARS = 4  # the first check, from the first registration
KTEO_EVERY_YEARS = 2


@dataclass
class Deadline:
    key: str  # "insurance:2027-10-09", "kteo:2029-04-14"
    title: str
    date: date
    detail: str
    url: str
    today: date

    @property
    def days(self) -> int:
        return (self.date - self.today).days

    @property
    def state(self) -> str:
        if self.days < 0:
            return "overdue"
        return "soon" if self.days <= SOON_DAYS else "ok"

    @property
    def email_level(self) -> str | None:
        """Which email is due: a month before, 14 days before, or overdue."""
        if self.days < 0:
            return ReminderNotice.Level.OVERDUE
        if self.days <= LAST_CALL_DAYS:
            return ReminderNotice.Level.TWO_WEEKS
        if self.days <= SOON_DAYS:
            return ReminderNotice.Level.SOON
        return None

    @property
    def when(self) -> str:
        if self.days < 0:
            return f"έληξε πριν από {-self.days} {'μέρα' if self.days == -1 else 'μέρες'}"
        if self.days == 0:
            return "λήγει σήμερα"
        if self.days < 60:
            return f"σε {self.days} {'μέρα' if self.days == 1 else 'μέρες'}"
        months = round(self.days / 30.44)
        return f"σε {months} μήνες" if months < 24 else f"σε {self.days / 365.25:.1f} χρόνια".replace(".", ",")


def _years_later(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def first_registration(vehicle: Vehicle) -> date | None:
    """Field B of the registration certificate, else the car's first use."""
    for item in vehicle.registration or []:
        if item.get("code") == "B":
            try:
                return datetime.strptime(item["value"], "%d/%m/%Y").date()
            except (KeyError, ValueError):
                break
    return vehicle.first_use


def _insurance(vehicle: Vehicle, today: date) -> list[Deadline]:
    policies = list(InsurancePolicy.objects.filter(vehicle=vehicle).order_by("ends_on"))
    # A policy renewed by a later one of the same kind is not a deadline.
    open_ = [
        p for p in policies
        if p.ends_on >= today - timedelta(days=90)
        and not any(q.kind == p.kind and q.starts_on >= p.ends_on - timedelta(days=1) and q.pk != p.pk for q in policies)
    ]
    out = []
    for end in sorted({p.ends_on for p in open_}):
        ending = [p for p in open_ if p.ends_on == end]
        main = next((p for p in ending if p.kind == InsurancePolicy.Kind.CAR), None)
        others = [p for p in ending if p is not main]
        if main:
            title = "Λήξη ασφάλισης αυτοκινήτου"
            detail = f"{main.insurer}" + (
                ". Λήγουν μαζί: " + ", ".join(f"{p.get_kind_display().lower()} ({p.insurer})" for p in others)
                if others else ""
            )
        else:
            title = "Λήξη: " + ", ".join(p.get_kind_display().lower() for p in ending)
            detail = ", ".join(p.insurer for p in ending)
        out.append(Deadline(f"insurance:{end.isoformat()}", title, end, detail + ".",
                            reverse("documents-insurance"), today))
    return out


def _kteo(vehicle: Vehicle, today: date) -> list[Deadline]:
    last = ServiceRecord.objects.filter(vehicle=vehicle, kind=ServiceRecord.Kind.KTEO).order_by("-date").first()
    if last:
        due = _years_later(last.date, KTEO_EVERY_YEARS)
        detail = f"Κάθε {KTEO_EVERY_YEARS} χρόνια· ο τελευταίος έγινε {last.date.day}/{last.date.month}/{last.date.year}."
    else:
        first = first_registration(vehicle)
        if not first:
            return []
        due = _years_later(first, KTEO_FIRST_YEARS)
        detail = (f"Ο πρώτος, {KTEO_FIRST_YEARS} χρόνια από την πρώτη άδεια κυκλοφορίας "
                  f"({first.day}/{first.month}/{first.year}). Μετά κάθε {KTEO_EVERY_YEARS} χρόνια.")
    return [Deadline(f"kteo:{due.isoformat()}", "Τεχνικός έλεγχος (ΚΤΕΟ)", due, detail,
                     reverse("documents-registration"), today)]


def deadlines(vehicle: Vehicle | None, today: date | None = None) -> list[Deadline]:
    if not vehicle:
        return []
    today = today or date.today()
    return sorted(_insurance(vehicle, today) + _kteo(vehicle, today), key=lambda d: d.date)


def notify(vehicle: Vehicle) -> list[ReminderNotice]:
    """Email each deadline a month before, 14 days before and once it has
    passed, once per level. A date first seen at 10 days gets only the
    14-day email."""
    from .mail import MailError, send

    recipients = list(NotificationRecipient.objects.filter(active=True).values_list("email", flat=True))
    notices = []
    for deadline in deadlines(vehicle):
        level = deadline.email_level
        if not level or not recipients:
            continue
        if ReminderNotice.objects.filter(rule=None, vehicle=vehicle, baseline=deadline.key, level=level).exists():
            continue
        verb = "Έχει περάσει" if level == ReminderNotice.Level.OVERDUE else "Πλησιάζει"
        subject = f"{verb}: {deadline.title} · {vehicle}"
        text = "\n".join([
            f"{deadline.title}: {deadline.date:%d/%m/%Y}, {deadline.when}.",
            "",
            deadline.detail,
        ])
        errors = []
        for address in recipients:
            try:
                send(address, subject, text)
            except MailError as error:
                errors.append(f"{address}: {error}")
        notices.append(ReminderNotice.objects.create(
            rule=None, vehicle=vehicle, baseline=deadline.key, label=deadline.title, level=level,
            recipients=recipients, ok=not errors, error="\n".join(errors),
        ))
    return notices
