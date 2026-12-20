"""Fills in the km the car did without a trip from Toyota.

Toyota only gives the recent trips, so some days have none even though the
car was driven. The missing km are the odometer now, less the km at a known
point (--from-km, e.g. when we got the car), less the recorded trips since
then (--since). They are spread evenly over the longest stretch of days
without trips, or over --start..--end.

Each of those days gets one estimated trip (Trip.estimated): its litres,
electric km and driving time follow the recorded trips of the same month(s),
and its petrol cost then comes from that day's price like any trip. They count
in the statistics, the overview and the forecast, never as trips in lists or
maps. Running it again replaces the earlier estimate.

    manage.py estimate_gap --from-km 18815 --since 2026-10-09 [--dry-run]
"""

from datetime import date, datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from garage.models import Trip, Vehicle
from garage.store import LOCAL_TZ


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise CommandError(f"Not a date (YYYY-MM-DD): {value}") from error


def longest_gap(trip_days: set[date], first: date, last: date) -> tuple[date, date] | None:
    """The longest run of days from `first` to `last` with no trip."""
    best = None
    run_start = None
    day = first
    while day <= last + timedelta(days=1):
        empty = day <= last and day not in trip_days
        if empty and run_start is None:
            run_start = day
        elif not empty and run_start is not None:
            run = (run_start, day - timedelta(days=1))
            if best is None or (run[1] - run[0]) > (best[1] - best[0]):
                best = run
            run_start = None
        day += timedelta(days=1)
    return best


class Command(BaseCommand):
    help = "Adds estimated days for the km the odometer shows but no Toyota trip covers."

    def add_arguments(self, parser):
        parser.add_argument("--from-km", type=float, required=True, help="Odometer at --since, e.g. when we got the car.")
        parser.add_argument("--since", type=_day, help="Date of that reading (default: the first trip).")
        parser.add_argument("--start", type=_day, help="First day to fill (default: the longest stretch without trips).")
        parser.add_argument("--end", type=_day, help="Last day to fill.")
        parser.add_argument("--dry-run", action="store_true", help="Show the estimate without saving it.")

    def handle(self, *args, from_km, since, start, end, dry_run, **options):
        vehicle = Vehicle.objects.first()
        if not vehicle or not vehicle.odometer_km:
            raise CommandError("No car or no odometer reading yet.")
        today = timezone.now().astimezone(LOCAL_TZ).date()
        recorded = Trip.objects.filter(vehicle=vehicle)
        starts = list(recorded.values_list("start_at", "distance_km"))
        if not starts:
            raise CommandError("No trips from Toyota yet.")
        trip_days = {s.astimezone(LOCAL_TZ).date() for s, _ in starts}
        since = since or min(trip_days)
        driven = sum(km or 0 for s, km in starts if s.astimezone(LOCAL_TZ).date() >= since)
        missing = vehicle.odometer_km - from_km - driven
        self.stdout.write(
            f"Odometer {vehicle.odometer_km:,.0f} km, from {from_km:,.0f} km on {since:%d/%m/%Y}: "
            f"{vehicle.odometer_km - from_km:,.0f} km driven, {driven:,.0f} km in Toyota's trips, "
            f"{missing:,.0f} km missing."
        )
        if missing <= 0:
            self.stdout.write("Nothing to fill.")
            return

        if start or end:
            if not (start and end) or end < start:
                raise CommandError("Give both --start and --end, in order.")
            span = (start, end)
        else:
            span = longest_gap(trip_days, since, today - timedelta(days=1))
            if not span:
                raise CommandError("No day without trips; give --start and --end.")
        days = [span[0] + timedelta(days=i) for i in range((span[1] - span[0]).days + 1)]
        days = [d for d in days if d not in trip_days] or days

        # The habits of the same month(s): consumption, electric share, speed.
        months = {(d.year, d.month) for d in days}
        basis = [t for t in recorded if (t.year, t.month) in months and t.distance_km] or [t for t in recorded if t.distance_km]
        km = sum(t.distance_km for t in basis)
        litres = sum(t.fuel_l or 0 for t in basis)
        ev_km = sum(t.ev_distance_km or 0 for t in basis)
        hours = sum(t.duration_s for t in basis) / 3600
        consumption = litres / km * 100
        ev_share = ev_km / km
        speed = km / hours if hours else 40.0

        per_day = missing / len(days)
        estimate = {
            "from_km": from_km, "since": since.isoformat(), "odometer_km": vehicle.odometer_km,
            "missing_km": round(missing, 1), "days": len(days),
            "consumption_l_100km": round(consumption, 2), "ev_share": round(ev_share, 3),
            "speed_kmh": round(speed, 1), "basis_trips": len(basis),
        }
        self.stdout.write(
            f"{len(days)} days, {days[0]:%d/%m/%Y} to {days[-1]:%d/%m/%Y}: {per_day:,.1f} km a day, "
            f"{consumption:.2f} l/100 km, {ev_share:.0%} electric, {speed:.0f} km/h "
            f"(from {len(basis)} trips): {missing * consumption / 100:.1f} l in all."
        )
        trips = []
        for day in days:
            seconds = round(per_day / speed * 3600)
            start_at = datetime.combine(day, time(12), tzinfo=LOCAL_TZ)
            trips.append(Trip(
                vehicle=vehicle,
                toyota_id=f"estimate-{day:%Y-%m-%d}",
                start_at=start_at,
                end_at=start_at + timedelta(seconds=seconds),
                year=day.year,
                month=day.month,
                distance_km=per_day,
                duration_s=seconds,
                average_speed_kmh=speed,
                fuel_l=per_day * consumption / 100,
                ev_distance_km=per_day * ev_share,
                ev_duration_s=round(seconds * ev_share),
                estimated=True,
                raw={"estimate": estimate},
            ))
        if dry_run:
            self.stdout.write("Dry run: nothing saved.")
            return
        with transaction.atomic():
            removed, _ = Trip.counted.filter(vehicle=vehicle, estimated=True).delete()
            Trip.counted.bulk_create(trips)
        self.stdout.write(self.style.SUCCESS(f"Saved {len(trips)} estimated days (replaced {removed})."))
