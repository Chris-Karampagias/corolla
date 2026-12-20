"""Remote door lock. Every command is a real action on the car, so the page
asks for confirmation and the server refuses a POST without `confirm=yes`."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_POST

from . import store
from .models import RemoteCommand, Vehicle
from .views_climate import _credentials, _run

# After a command the page looks at the locks every POLL_S seconds, up to
# POLL_MAX times. The look number WAKE_AT also asks the car to report
# afresh, in case it has not sent its new state by itself.
POLL_S = 5
POLL_MAX = 12
WAKE_AT = 2

PARTS = {
    "driver": "πόρτα οδηγού",
    "passenger": "πόρτα συνοδηγού",
    "rear_left": "πίσω αριστερή πόρτα",
    "rear_right": "πίσω δεξιά πόρτα",
    "rear_back": "πορτ-μπαγκάζ",
    "hood": "καπό",
}
WINDOWS = {
    "driver": "παράθυρο οδηγού",
    "passenger": "παράθυρο συνοδηγού",
    "rear_left": "πίσω αριστερό παράθυρο",
    "rear_right": "πίσω δεξί παράθυρο",
}


def _open_parts(snapshot):
    if not snapshot:
        return []
    parts = [
        PARTS.get(key, key)
        for key, door in (snapshot.doors or {}).items()
        if door and ((door.get("open_status") or {}).get("status") not in (None, "close"))
    ]
    parts += [
        WINDOWS.get(key, key)
        for key, window in (snapshot.windows or {}).items()
        if window and window.get("status") not in (None, "close")
    ]
    return parts


def _context(vehicle, message=None, tone=None, command=None, poll=None):
    snapshot = vehicle.statuses.first() if vehicle else None
    locked = snapshot.all_locked if snapshot else None
    reached = bool(command) and locked is not None and locked == (command == "lock")
    return {
        "vehicle": vehicle,
        "lock_snapshot": snapshot,
        "locked": locked,
        "open_parts": _open_parts(snapshot),
        "lock_message": message,
        "lock_tone": tone,
        "lock_command": command,
        "lock_reached": reached,
        "lock_polling": bool(command) and not reached and poll is not None and poll < POLL_MAX,
        "lock_gave_up": bool(command) and not reached and poll is not None and poll >= POLL_MAX,
        "lock_poll": (poll or 0) + 1,
        "lock_poll_s": POLL_S,
    }


def lock_context(vehicle):
    return _context(vehicle)


def _render(request, context):
    return render(request, "garage/_lock_status.html", context)


def _read(vehicle, wake):
    from .toyota.client import door_status

    payload = _run(door_status(*_credentials(), vehicle.vin, wake=wake))
    store.store_status(vehicle, payload, None)


@login_required
@require_POST
def lock_command(request, command):
    vehicle = Vehicle.objects.first()
    if not vehicle or request.POST.get("confirm") != "yes" or command not in ("lock", "unlock"):
        return _render(request, _context(vehicle, "Η εντολή δεν στάλθηκε.", "bad"))
    from .toyota.client import door_command

    record = RemoteCommand(vehicle=vehicle, user=request.user, kind=command)
    try:
        result = _run(door_command(*_credentials(), vehicle.vin, command))
    except Exception as error:  # noqa: BLE001 - shown to the user
        record.error = f"{type(error).__name__}: {error}"
        record.save()
        return _render(request, _context(vehicle, f"Η εντολή δεν έφτασε στο αυτοκίνητο. {record.error}", "bad"))
    record.return_code = result.get("return_code") or ""
    record.accepted = record.return_code == "000000"
    record.save()
    what = "Κλείδωμα" if command == "lock" else "Ξεκλείδωμα"
    if not record.accepted:
        return _render(request, _context(
            vehicle,
            f"{what}: η Toyota απέρριψε την εντολή (κωδικός {record.return_code or 'κανένας'}). "
            "Συνήθως φταίει ανοιχτή πόρτα, κλειδί μέσα στο αυτοκίνητο ή αναμμένος κινητήρας.",
            "bad",
        ))
    return _render(request, _context(vehicle, command=command, poll=0))


@login_required
def lock_poll(request, command):
    """One more look at the locks while a command is on its way."""
    vehicle = Vehicle.objects.first()
    if not vehicle or command not in ("lock", "unlock"):
        return _render(request, _context(vehicle))
    poll = int(request.GET.get("n", "1") or 1)
    try:
        _read(vehicle, wake=poll == WAKE_AT)
    except Exception:  # noqa: BLE001 - keep waiting; one failed look is not an answer
        pass
    return _render(request, _context(vehicle, command=command, poll=poll))


@login_required
@require_POST
def lock_refresh(request):
    vehicle = Vehicle.objects.first()
    if not vehicle:
        return _render(request, _context(None))
    try:
        _read(vehicle, wake=True)
        message, tone = None, None
    except Exception as error:  # noqa: BLE001
        message, tone = f"Σφάλμα: {type(error).__name__}: {error}", "bad"
    return _render(request, _context(vehicle, message, tone))
