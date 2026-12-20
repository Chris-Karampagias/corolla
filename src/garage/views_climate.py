"""Remote climate. Every command is a real action on the car, so the page asks
for confirmation and the server refuses a POST without `confirm=yes`."""

import asyncio

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_POST

from config.settings import setting

from .forms import ClimateForm
from .models import RemoteCommand, Vehicle

STATES = {
    "stopped": "Κλειστός",
    "starting": "Ξεκινάει",
    "running": "Λειτουργεί",
    "stopping": "Σταματάει",
}


def _initial(vehicle):
    settings = (vehicle.climate_settings or {}) if vehicle else {}
    temperature = (settings.get("temperature") or {}).get("value") or 22.0
    duration = settings.get("duration") or 10
    heating = settings.get("heating_options") or {}
    return {
        "temperature": f"{min(max(float(temperature), 18.0), 29.0):.1f}",
        "duration": duration if duration in (10, 20, 30) else 10,
        "front_defroster": heating.get("front_defroster") == "on",
        "rear_defogger": heating.get("rear_defogger") == "on",
    }


# After a command the page asks Toyota every POLL_S seconds, up to POLL_MAX
# times, until the car reports the state the command asked for.
POLL_S = 6
POLL_MAX = 20
WANTED = {"start": ("starting", "running"), "stop": ("stopped",)}


def _status_context(vehicle, message=None, tone=None, command=None, poll=None):
    status = (vehicle.climate_status or {}) if vehicle else {}
    target = (status.get("target_temperature") or {}).get("value")
    reached = command and status.get("status") in WANTED[command]
    return {
        "vehicle": vehicle,
        "state": STATES.get(status.get("status"), status.get("status") or "Άγνωστη"),
        "running": status.get("status") in ("starting", "running"),
        "target": target,
        "message": message,
        "tone": tone,
        # The command's progress: sent and accepted, then the car's answer.
        "command": command,
        "reached": reached,
        "polling": bool(command) and not reached and poll is not None and poll < POLL_MAX,
        "gave_up": bool(command) and not reached and poll is not None and poll >= POLL_MAX,
        "poll": (poll or 0) + 1,
        "poll_s": POLL_S,
    }


def controls_context(vehicle):
    """What `_controls.html` needs: the doors, the climate and its form."""
    from .views_commands import commands_context

    return {
        "form": ClimateForm(initial=_initial(vehicle)),
        **_status_context(vehicle),
        **commands_context(vehicle),
    }


@login_required
def control(request):
    """Doors and climate on one page, with the command history."""
    vehicle = Vehicle.objects.first()
    return render(
        request,
        "garage/control.html",
        {
            **controls_context(vehicle),
            "commands": RemoteCommand.objects.select_related("user")[:10],
        },
    )


def _run(coro):
    return asyncio.run(coro)


def _credentials():
    return setting("TOYOTA_USERNAME"), setting("TOYOTA_PASSWORD")


@login_required
@require_POST
def climate_command(request, command):
    vehicle = Vehicle.objects.first()
    if not vehicle or request.POST.get("confirm") != "yes" or command not in ("start", "stop"):
        return render(
            request,
            "garage/_climate_status.html",
            _status_context(vehicle, "Η εντολή δεν στάλθηκε.", "bad"),
        )
    form = ClimateForm(request.POST)
    if command == "start" and not form.is_valid():
        return render(
            request,
            "garage/_climate_status.html",
            _status_context(vehicle, "Μη έγκυρη θερμοκρασία ή διάρκεια.", "bad"),
        )
    from .toyota.client import climate as send

    record = RemoteCommand(vehicle=vehicle, user=request.user, kind=f"climate-{command}")
    try:
        result = _run(
            send(
                *_credentials(),
                vehicle.vin,
                command,
                form.cleaned_data["temperature"] if command == "start" else None,
                form.cleaned_data["duration"] if command == "start" else None,
                heating={
                    "front_defroster": form.cleaned_data["front_defroster"],
                    "rear_defogger": form.cleaned_data["rear_defogger"],
                } if command == "start" else None,
            )
        )
    except Exception as error:  # noqa: BLE001 - shown to the user
        record.error = f"{type(error).__name__}: {error}"
        record.save()
        return render(
            request,
            "garage/_climate_status.html",
            _status_context(vehicle, f"Σφάλμα: {record.error}", "bad"),
        )
    record.return_code = result.get("return_code") or ""
    record.accepted = record.return_code == "000000"
    record.save()
    if result.get("status"):
        vehicle.climate_status = result["status"]
        vehicle.save(update_fields=["climate_status"])
    accepted = record.accepted
    what = "Έναρξη" if command == "start" else "Διακοπή"
    message = (
        f"{what}: η Toyota δέχτηκε την εντολή."
        if accepted
        else f"{what}: η Toyota απέρριψε την εντολή (κωδικός {result.get('return_code')}). "
        "Συνήθως φταίει ξεκλείδωτο αυτοκίνητο, ανοιχτή πόρτα, κλειδί μέσα ή ήδη σε λειτουργία."
    )
    return render(
        request,
        "garage/_climate_status.html",
        _status_context(
            vehicle, message, "good" if accepted else "bad",
            command=command if accepted else None, poll=0 if accepted else None,
        ),
    )


@login_required
def climate_poll(request, command):
    """One more look at the car's state while a command is on its way."""
    from .toyota.client import climate_status

    vehicle = Vehicle.objects.first()
    if not vehicle or command not in WANTED:
        return render(request, "garage/_climate_status.html", _status_context(vehicle))
    poll = int(request.GET.get("n", "1") or 1)
    try:
        vehicle.climate_status = _run(climate_status(*_credentials(), vehicle.vin))
        vehicle.save(update_fields=["climate_status"])
    except Exception:  # noqa: BLE001 - keep waiting; one failed look is not an answer
        pass
    return render(
        request, "garage/_climate_status.html",
        _status_context(vehicle, command=command, poll=poll),
    )


@login_required
@require_POST
def climate_refresh(request):
    from .toyota.client import climate_status

    vehicle = Vehicle.objects.first()
    if not vehicle:
        return render(request, "garage/_climate_status.html", _status_context(None))
    try:
        vehicle.climate_status = _run(climate_status(*_credentials(), vehicle.vin))
        vehicle.save(update_fields=["climate_status"])
        message, tone = None, None
    except Exception as error:  # noqa: BLE001
        message, tone = f"Σφάλμα: {type(error).__name__}: {error}", "bad"
    return render(
        request, "garage/_climate_status.html", _status_context(vehicle, message, tone)
    )
