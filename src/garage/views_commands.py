"""Remote commands other than climate: door and trunk locks, hazard lights,
buzzer, vehicle finder. Every command is a real action on the car, so the page
asks for confirmation and the server refuses a POST without `confirm=yes`.

The commands are shown in two panels: "doors" (locks) and "signals" (finding
the car). After a command the panel follows the car until it reports the
state the command asked for, where there is a state to follow."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_POST

from . import store
from .models import RemoteCommand, Vehicle
from .views_climate import _credentials, _run

# While a thread follows the car after a command (garage.command_answers),
# the panel looks at the database every POLL_S seconds.
POLL_S = 3
# The car's clock and ours: a report this much older than the command still
# counts as its answer.
CLOCK_SLACK = timedelta(seconds=60)

PANELS = ("doors", "signals")

PARTS = {
    "driver": "πόρτα οδηγού",
    "passenger": "πόρτα συνοδηγού",
    "rear_left": "πίσω αριστερή πόρτα",
    "rear_right": "πίσω δεξιά πόρτα",
    "rear_back": "πορτμπαγκάζ",
    "hood": "καπό",
}
WINDOWS = {
    "driver": "παράθυρο οδηγού",
    "passenger": "παράθυρο συνοδηγού",
    "rear_left": "πίσω αριστερό παράθυρο",
    "rear_right": "πίσω δεξί παράθυρο",
}


def _trunk(snapshot):
    door = ((snapshot.doors or {}).get("rear_back") or {}) if snapshot else {}
    return (door.get("lock_status") or {}).get("status")


def _hazard(snapshot):
    return (snapshot.lights or {}).get("hazard") if snapshot else None


@dataclass(frozen=True)
class Command:
    panel: str
    label: str
    title: str
    text: str
    confirm: str
    # The state that answers the command; None when the car reports none.
    reached: Callable | None = None
    answer: str = ""
    destructive: bool = False
    rejected_hint: str = ""


DOORS_HINT = "Συνήθως φταίει ανοιχτή πόρτα, κλειδί μέσα στο αυτοκίνητο ή αναμμένος κινητήρας."
SIGNALS_HINT = "Η Toyota δεν δέχεται πάντα αυτή την εντολή, ανάλογα με το αυτοκίνητο και τη χώρα."

COMMANDS = {
    "lock": Command(
        "doors", "Κλείδωμα", "Να κλειδώσει το αυτοκίνητο;",
        "Θα κλειδώσουν όλες οι πόρτες. Βεβαιώσου ότι δεν είναι κανείς μέσα και ότι το κλειδί δεν έχει μείνει στο αυτοκίνητο.",
        "Ναι, κλείδωσέ το", lambda s: s.all_locked is True, "κλειδωμένο", rejected_hint=DOORS_HINT,
    ),
    "unlock": Command(
        "doors", "Ξεκλείδωμα", "Να ξεκλειδώσει το αυτοκίνητο;",
        "Οι πόρτες θα ξεκλειδώσουν και όποιος είναι δίπλα θα μπορεί να το ανοίξει. Κάν' το μόνο αν εσύ ή κάποιος που εμπιστεύεσαι είναι κοντά.",
        "Ναι, ξεκλείδωσέ το", lambda s: s.all_locked is False, "ξεκλείδωτο", True, DOORS_HINT,
    ),
    "trunk-lock": Command(
        "doors", "Κλείδωμα πορτμπαγκάζ", "Να κλειδώσει το πορτμπαγκάζ;",
        "Θα κλειδώσει μόνο το πορτμπαγκάζ.",
        "Ναι, κλείδωσέ το", lambda s: _trunk(s) == "locked", "πορτμπαγκάζ κλειδωμένο", rejected_hint=DOORS_HINT,
    ),
    "trunk-unlock": Command(
        "doors", "Ξεκλείδωμα πορτμπαγκάζ", "Να ξεκλειδώσει το πορτμπαγκάζ;",
        "Το πορτμπαγκάζ θα ξεκλειδώσει και όποιος είναι δίπλα θα μπορεί να το ανοίξει. Οι πόρτες μένουν όπως είναι.",
        "Ναι, ξεκλείδωσέ το", lambda s: _trunk(s) == "unlocked", "πορτμπαγκάζ ξεκλείδωτο", True, DOORS_HINT,
    ),
    "hazard-on": Command(
        "signals", "Άναμμα αλάρμ", "Να ανάψουν τα αλάρμ;",
        "Τα φώτα αλάρμ θα αναβοσβήνουν ώσπου να τα σβήσεις από εδώ ή από το αυτοκίνητο.",
        "Ναι, άναψέ τα", lambda s: _hazard(s) == "on", "αλάρμ αναμμένα", rejected_hint=SIGNALS_HINT,
    ),
    "hazard-off": Command(
        "signals", "Σβήσιμο αλάρμ", "Να σβήσουν τα αλάρμ;",
        "Τα φώτα αλάρμ θα σβήσουν.",
        "Ναι, σβήσ' τα", lambda s: _hazard(s) == "off", "αλάρμ σβηστά", rejected_hint=SIGNALS_HINT,
    ),
    "buzzer": Command(
        "signals", "Βομβητής", "Να ηχήσει ο βομβητής;",
        "Το αυτοκίνητο θα κάνει ήχο για λίγα δευτερόλεπτα, για να το βρεις. Θα το ακούσουν και όσοι είναι γύρω.",
        "Ναι, να ηχήσει", rejected_hint=SIGNALS_HINT,
    ),
    "find": Command(
        "signals", "Εύρεση αυτοκινήτου", "Να σε βοηθήσει να το βρεις;",
        "Το αυτοκίνητο θα αναβοσβήσει τα φώτα και θα κάνει ήχο για λίγα δευτερόλεπτα, για να το εντοπίσεις π.χ. σε πάρκινγκ.",
        "Ναι, βρες το", rejected_hint=SIGNALS_HINT,
    ),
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


def panel_context(vehicle, name, message=None, tone=None, record=None):
    """A panel's state, and the progress of its latest command (`record`):
    sent, accepted, then the car's answer as the following thread stored it."""
    from . import command_answers as answers

    snapshot = vehicle.statuses.first() if vehicle else None
    spec = COMMANDS.get(record.kind) if record else None
    follows = bool(spec and spec.reached)
    following = answers.following(record)
    reached = bool(follows and answers.reached(record))
    if record and record.answer_id and not following and not record.answer_seen:
        RemoteCommand.objects.filter(pk=record.pk).update(answer_seen=True)
    return {
        "name": name,
        "snapshot": snapshot,
        "locked": snapshot.all_locked if snapshot else None,
        "trunk": _trunk(snapshot),
        "hazard": _hazard(snapshot),
        "open_parts": _open_parts(snapshot),
        "message": message,
        "tone": tone,
        "command": record.kind if record else None,
        "sent_at": record.sent_at if record else None,
        "label": spec.label if spec else "",
        "answer": spec.answer if spec else "",
        "car_answer": answers.text(record.answer) if record else "",
        "car_answer_ok": record.answer_ok if record else None,
        "record": record.pk if record else "",
        "follows": follows,
        "reached": reached,
        "polling": following,
        "gave_up": bool(record) and follows and not following and not reached and not record.answer_id,
        "poll_s": POLL_S,
    }


def commands_context(vehicle):
    """Both panels and the confirmation of every command."""
    from .views_climate import current_command

    panels = {}
    for name in PANELS:
        kinds = [key for key, spec in COMMANDS.items() if spec.panel == name]
        panels[name] = panel_context(vehicle, name, record=current_command(vehicle, kinds) if vehicle else None)
    return {
        **panels,
        "command_dialogs": [
            {"key": key, **{k: v for k, v in spec.__dict__.items() if k != "reached"}}
            for key, spec in COMMANDS.items()
        ],
    }


def _render(request, vehicle, name, context):
    return render(request, f"garage/_{name}_status.html", {"vehicle": vehicle, "p": context})


def _read(vehicle, wake):
    from .toyota.client import door_status

    payload = _run(door_status(*_credentials(), vehicle.vin, wake=wake))
    store.store_status(vehicle, payload, None)


@login_required
@require_POST
def command_send(request, command):
    vehicle = Vehicle.objects.first()
    spec = COMMANDS.get(command)
    name = spec.panel if spec else request.POST.get("panel") if request.POST.get("panel") in PANELS else "doors"
    if not vehicle or not spec or request.POST.get("confirm") != "yes":
        return _render(request, vehicle, name, panel_context(vehicle, name, "Η εντολή δεν στάλθηκε.", "bad"))
    from .toyota.client import remote_command

    record = RemoteCommand(vehicle=vehicle, user=request.user, kind=command)
    try:
        result = _run(remote_command(*_credentials(), vehicle.vin, command))
    except Exception as error:  # noqa: BLE001 - shown to the user
        record.error = f"{type(error).__name__}: {error}"
        record.save()
        return _render(request, vehicle, name, panel_context(
            vehicle, name, f"{spec.label}: η εντολή δεν έφτασε στο αυτοκίνητο. {record.error}", "bad"))
    record.return_code = result.get("return_code") or ""
    record.accepted = record.return_code == "000000"
    record.save()
    if not record.accepted:
        return _render(request, vehicle, name, panel_context(
            vehicle, name,
            f"{spec.label}: η Toyota απέρριψε την εντολή (κωδικός {record.return_code or 'κανένας'}). {spec.rejected_hint}",
            "bad",
        ))
    from . import command_answers

    command_answers.follow(record)
    return _render(request, vehicle, name, panel_context(vehicle, name, record=record))


@login_required
def command_poll(request, command):
    """The command's progress, as the thread following the car stored it."""
    vehicle = Vehicle.objects.first()
    spec = COMMANDS.get(command)
    if not vehicle or not spec:
        return _render(request, vehicle, "doors", panel_context(vehicle, "doors"))
    record = RemoteCommand.objects.filter(
        pk=request.GET.get("c") or None, kind=command,
    ).select_related("vehicle", "answer").first()
    return _render(request, vehicle, spec.panel, panel_context(vehicle, spec.panel, record=record))


@login_required
@require_POST
def panel_refresh(request, name):
    vehicle = Vehicle.objects.first()
    name = name if name in PANELS else "doors"
    if not vehicle:
        return _render(request, None, name, panel_context(None, name))
    try:
        _read(vehicle, wake=True)
        message, tone = None, None
    except Exception as error:  # noqa: BLE001
        message, tone = f"Σφάλμα: {type(error).__name__}: {error}", "bad"
    return _render(request, vehicle, name, panel_context(vehicle, name, message, tone))
