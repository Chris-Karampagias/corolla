"""The car's answer to a remote command.

Toyota's "000000" only says the command reached Toyota. Whether the car did
it comes later as one of Toyota's notifications, from a few seconds to two
minutes after the command: "Climate was started…", "There was an error…",
"…cannot be completed while vehicle is being driven…".

`follow` starts a thread that looks at the car after a command until that
answer arrives, storing the climate or door state on the way, so the answer
is kept even when you leave the page. The panels and the notices only read
the database. `match` pairs Toyota's notifications with the commands; the
sync calls it too, for commands nobody followed to the end.
"""

import logging
import re
import threading
import time
from datetime import timedelta

from django.db import connection
from django.utils import timezone

from config.settings import setting

from . import store
from .models import RemoteCommand, ToyotaNotification, Vehicle

log = logging.getLogger(__name__)

LOOK_EVERY_S = 6
# How long a thread follows a command. The climate's answer has come two
# minutes after the command.
FOLLOW_FOR = {"climate": timedelta(minutes=4)}
FOLLOW_FOR_OTHERS = timedelta(minutes=2)
WAKE_AT = 2  # the look that also asks the car to report its doors afresh
# Looks to wait for the answer once the car already shows the new state.
AFTER_REACHED = 3
# A notification this much before a command (the car's clock and ours) or
# this long after it can still be its answer.
EARLY = timedelta(seconds=60)
LATE = timedelta(minutes=6)

# Remote-control notifications: their display category, or category.
REMOTE = ("General", "RemoteControl")
CLIMATE = re.compile(r"climate|air ?con|\ba/c\b", re.I)
DOORS = re.compile(r"lock|door|trunk|tailgate|hatch", re.I)
SIGNALS = re.compile(r"hazard|buzzer|horn|find|flash", re.I)
FAILED = re.compile(r"error|cannot|can't|unable|fail|not be completed|try again|not available|\[\d+\]", re.I)
VIN = re.compile(r"^\s*[A-HJ-NPR-Z0-9]{17}\s*:\s*")

# Toyota's English, as the panels and notices say it.
GREEK = [
    (re.compile(r"being driven", re.I),
     "Η εντολή δεν γίνεται όσο το αυτοκίνητο κινείται ή είναι σε λειτουργία. Πάρκαρε, σβήσ' το και δοκίμασε ξανά."),
    (re.compile(r"error while processing", re.I),
     "Το αυτοκίνητο δεν μπόρεσε να ολοκληρώσει την εντολή. Δοκίμασε ξανά σε λίγο."),
    (re.compile(r"climate was started", re.I), "Ο κλιματισμός ξεκίνησε και θα σβήσει μόνος του."),
    (re.compile(r"climate (?:was|has been) (?:stopped|turned off|shut off)", re.I), "Ο κλιματισμός σταμάτησε."),
    (re.compile(r"(?:is now|has been|was) unlocked", re.I), "Το αυτοκίνητο ξεκλείδωσε."),
    (re.compile(r"(?:is now|has been|was) locked", re.I), "Το αυτοκίνητο κλείδωσε."),
]


def text(notification: ToyotaNotification | None) -> str:
    """The answer in Greek; Toyota's own words (without the VIN) when unknown."""
    if not notification:
        return ""
    message = VIN.sub("", notification.message or "").strip()
    for pattern, greek in GREEK:
        if pattern.search(message):
            return greek
    return message


def _ok(message: str) -> bool:
    return not FAILED.search(message or "")


def _about(kind: str, message: str) -> bool:
    """Can this notification be the answer to a command of this kind? A
    general error answers any; one about the climate only a climate command."""
    climate, doors, signals = (bool(p.search(message)) for p in (CLIMATE, DOORS, SIGNALS))
    if not (climate or doors or signals):
        return True
    if kind.startswith("climate"):
        return climate
    if kind in ("lock", "unlock", "trunk-lock", "trunk-unlock"):
        return doors
    return signals


def match(vehicle: Vehicle, now=None) -> int:
    """Gives each command still without an answer the first remote-control
    notification after it. Each notification answers one command."""
    now = now or timezone.now()
    waiting = list(
        RemoteCommand.objects.filter(
            vehicle=vehicle, accepted=True, answer__isnull=True, sent_at__gte=now - timedelta(days=3),
        ).order_by("sent_at")
    )
    if not waiting:
        return 0
    used = set(
        RemoteCommand.objects.filter(vehicle=vehicle, answer__isnull=False).values_list("answer_id", flat=True)
    )
    notes = list(
        ToyotaNotification.objects.filter(
            vehicle=vehicle, category__in=REMOTE, date__gte=waiting[0].sent_at - EARLY,
        ).exclude(pk__in=used).order_by("date")
    )
    matched = 0
    for command in waiting:
        for note in notes:
            if note.pk in used or not (command.sent_at - EARLY <= note.date <= command.sent_at + LATE):
                continue
            if not _about(command.kind, note.message):
                continue
            command.answer, command.answer_ok = note, _ok(note.message)
            command.save(update_fields=["answer", "answer_ok"])
            used.add(note.pk)
            matched += 1
            break
    return matched


def _climate_wanted(kind: str):
    return {"climate-start": ("starting", "running"), "climate-stop": ("stopped",)}.get(kind)


def reached(record: RemoteCommand) -> bool | None:
    """Whether the car shows the state the command asked for; None when the
    command has no state to show (buzzer, finder)."""
    from .views_commands import CLOCK_SLACK, COMMANDS

    vehicle = record.vehicle
    if record.kind.startswith("climate"):
        return ((vehicle.climate_status or {}).get("status")) in _climate_wanted(record.kind)
    spec = COMMANDS.get(record.kind)
    if not spec or not spec.reached:
        return None
    snapshot = vehicle.statuses.first()
    return bool(snapshot and snapshot.recorded_at >= record.sent_at - CLOCK_SLACK and spec.reached(snapshot))


def following(record: RemoteCommand | None) -> bool:
    """Is a thread still following it? (Not when the server restarted.)"""
    if not record or not record.following:
        return False
    span = FOLLOW_FOR.get(record.kind.split("-")[0], FOLLOW_FOR_OTHERS)
    return timezone.now() < record.sent_at + span + timedelta(minutes=1)


def follow(record: RemoteCommand) -> None:
    """Follows the car after an accepted command, in a thread."""
    RemoteCommand.objects.filter(pk=record.pk).update(following=True)
    record.following = True
    threading.Thread(target=_follow, args=(record.pk,), daemon=True, name=f"command-{record.pk}").start()


def _follow(pk: int) -> None:
    from .toyota.client import Follower

    follower = None
    try:
        record = RemoteCommand.objects.select_related("vehicle").get(pk=pk)
        vehicle = record.vehicle
        climate = record.kind.startswith("climate")
        until = record.sent_at + FOLLOW_FOR.get(record.kind.split("-")[0], FOLLOW_FOR_OTHERS)
        follower = Follower(setting("TOYOTA_USERNAME"), setting("TOYOTA_PASSWORD"), vehicle.vin)
        looks = since_reached = 0
        while timezone.now() < until:
            time.sleep(LOOK_EVERY_S)
            looks += 1
            try:
                look = follower.look(climate=climate, doors=not climate, wake=not climate and looks == WAKE_AT)
            except Exception:  # noqa: BLE001 - one failed look is not an answer
                log.warning("look %s at command %s failed", looks, pk, exc_info=True)
                continue
            if "climate" in look:
                vehicle.climate_status = look["climate"]
                vehicle.save(update_fields=["climate_status"])
            if look.get("status"):
                store.store_status(vehicle, look["status"], None)
            store.store_notifications(vehicle, look["notifications"])
            match(vehicle)
            record.refresh_from_db(fields=["answer", "answer_ok"])
            state = reached(record)
            if record.answer_id and (record.answer_ok is False or state is not False):
                break  # the car answered, and shows the new state (or has none)
            if state:
                since_reached += 1
                if since_reached >= AFTER_REACHED:
                    break  # the state changed; the notification may never come
    except Exception:  # noqa: BLE001 - a thread has nobody to tell
        log.warning("following command %s failed", pk, exc_info=True)
    finally:
        RemoteCommand.objects.filter(pk=pk).update(following=False)
        if follower:
            follower.close()
        connection.close()
