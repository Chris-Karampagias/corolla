"""One sync with Toyota: fetch everything, store it, log a SyncRun.

Called by `manage.py sync` (the systemd timer, every 6 hours) and by the
"sync now" button. Only the Toyota calls are async; they run in their own
event loop with asyncio.run, and everything touching the database stays sync.
"""

import asyncio
from datetime import timedelta

from django.utils import timezone

from config.settings import setting

from .models import SyncRun, Vehicle
from .store import store_car, trips_since

# A run that has not finished after this long is treated as dead.
RUN_TIMEOUT = timedelta(minutes=15)
# Trip routes fetched per sync: more on the timer, few behind the button.
ROUTES_PER_SYNC = {SyncRun.Trigger.CRON: 80}
ROUTES_PER_MANUAL_SYNC = 10


class SyncBusy(Exception):
    pass


def _start(trigger) -> SyncRun:
    recent = timezone.now() - RUN_TIMEOUT
    if SyncRun.objects.filter(finished_at__isnull=True, started_at__gte=recent).exists():
        raise SyncBusy("Τρέχει ήδη συγχρονισμός.")
    return SyncRun.objects.create(trigger=trigger)


def _credentials():
    username, password = setting("TOYOTA_USERNAME"), setting("TOYOTA_PASSWORD")
    if not username or not password:
        raise RuntimeError("Λείπουν τα TOYOTA_USERNAME / TOYOTA_PASSWORD.")
    return username, password


def _notify(run: SyncRun):
    """Reminder emails after a good sync; a mail problem never fails the sync."""
    from . import deadlines
    from .reminders import notify_due

    sent = []
    for car in run.stats.get("cars", []):
        try:
            vehicle = Vehicle.objects.get(pk=car["vehicle"])
            notices = notify_due(vehicle) + deadlines.notify(vehicle)
            sent += [f"{n.rule.name if n.rule else n.label} ({n.get_level_display()}){'' if n.ok else ' σφάλμα'}"
                     for n in notices]
        except Exception as error:  # noqa: BLE001
            sent.append(f"σφάλμα υπενθυμίσεων: {type(error).__name__}: {error}")
    if sent:
        run.stats["reminders"] = sent
        run.save(update_fields=["stats"])


def _finish(run: SyncRun, cars=None, error=None) -> SyncRun:
    if error is None:
        run.stats = {"cars": [store_car(car) for car in cars]}
        now = timezone.now()
        Vehicle.objects.filter(pk__in=[c["vehicle"] for c in run.stats["cars"]]).update(
            last_synced_at=now
        )
        run.ok = True
    else:
        run.ok = False
        # Exception text only, never the request: pytoyoda's own messages
        # carry no credentials, but their logs do (disabled in client.py).
        run.error = f"{type(error).__name__}: {error}"[:2000]
    run.finished_at = timezone.now()
    run.save()
    return run


def sync(trigger=SyncRun.Trigger.MANUAL) -> SyncRun:
    from .toyota.client import fetch_all

    run = _start(trigger)
    try:
        cars = asyncio.run(fetch_all(*_credentials(), trips_since()))
    except Exception as error:  # noqa: BLE001 - logged on the run
        return _finish(run, error=error)
    try:
        run = _finish(run, cars=cars)
    except Exception as error:  # noqa: BLE001
        return _finish(run, error=error)
    _notify(run)
    _extras(run, ROUTES_PER_SYNC.get(trigger, ROUTES_PER_MANUAL_SYNC))
    return run


def _extras(run: SyncRun, routes_limit: int):
    """Trip routes, place names, and the car's answers to commands nobody
    followed to the end; none ever fails the sync."""
    from . import command_answers, places, routes

    extras = {}
    try:
        extras["command_answers"] = sum(
            command_answers.match(vehicle)
            for vehicle in Vehicle.objects.filter(pk__in=[c["vehicle"] for c in run.stats.get("cars", [])])
        )
    except Exception as error:  # noqa: BLE001
        extras["command_answers"] = f"σφάλμα: {type(error).__name__}: {error}"
    try:
        extras["routes"] = routes.fetch_missing(routes_limit, _credentials())
    except Exception as error:  # noqa: BLE001
        extras["routes"] = f"σφάλμα: {type(error).__name__}: {error}"
    try:
        extras["places"] = places.name_frequent() + places.name_recent()
    except Exception as error:  # noqa: BLE001
        extras["places"] = f"σφάλμα: {type(error).__name__}: {error}"
    run.stats |= extras
    run.save(update_fields=["stats"])
