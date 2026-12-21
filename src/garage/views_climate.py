"""Remote climate. Every command is a real action on the car, so the page asks
for confirmation and the server refuses a POST without `confirm=yes`.

After Toyota accepts a command, a thread follows the car until it answers
(garage.command_answers); the panel only reads what that thread stored."""

import asyncio

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_POST

from config.settings import setting

from . import command_answers as answers
from .forms import ClimateForm
from .models import RemoteCommand, Vehicle

STATES = {
    "stopped": "Κλειστός",
    "starting": "Ξεκινάει",
    "running": "Λειτουργεί",
    "stopping": "Σταματάει",
}
DEFAULT_TEMPERATURE = 22.0


def _initial(vehicle):
    """The form's start: 22 °C always (the car keeps its own last setting,
    26 °C, which is not what we want), the car's duration and defrosters."""
    settings = (vehicle.climate_settings or {}) if vehicle else {}
    duration = settings.get("duration") or 10
    heating = settings.get("heating_options") or {}
    return {
        "temperature": f"{DEFAULT_TEMPERATURE:.1f}",
        "duration": duration if duration in (10, 20, 30) else 10,
        "front_defroster": heating.get("front_defroster") == "on",
        "rear_defogger": heating.get("rear_defogger") == "on",
    }


# While the thread follows the car, the panel looks at the database every POLL_S.
POLL_S = 3


def _status_context(vehicle, message=None, tone=None, record=None):
    status = (vehicle.climate_status or {}) if vehicle else {}
    target = (status.get("target_temperature") or {}).get("value")
    command = record.kind.removeprefix("climate-") if record else None
    following = answers.following(record)
    reached = bool(record) and answers.reached(record)
    if record and record.answer_id and not following and not record.answer_seen:
        RemoteCommand.objects.filter(pk=record.pk).update(answer_seen=True)
    return {
        "vehicle": vehicle,
        "state": STATES.get(status.get("status"), status.get("status") or "Άγνωστη"),
        "running": status.get("status") in ("starting", "running"),
        "target": target,
        "message": message,
        "tone": tone,
        # The command's progress: sent and accepted, then the car's answer.
        "command": command,
        "record": record,
        "answer": answers.text(record.answer) if record else "",
        "answer_ok": record.answer_ok if record else None,
        "reached": reached,
        "polling": following,
        "gave_up": bool(record) and not following and not reached and not record.answer_id,
        "poll_s": POLL_S,
    }


def controls_context(vehicle):
    """What `_controls.html` needs: the doors, the climate and its form."""
    from .views_commands import commands_context

    return {
        "form": ClimateForm(initial=_initial(vehicle)),
        **_status_context(vehicle, record=current_command(vehicle, ("climate-start", "climate-stop")) if vehicle else None),
        **commands_context(vehicle),
    }


@login_required
def control(request):
    """Doors and climate on one page, with the command history."""
    vehicle = Vehicle.objects.first()
    context = controls_context(vehicle)
    # The history below shows every answer: none is news any more.
    RemoteCommand.objects.filter(answer__isnull=False, answer_seen=False).update(answer_seen=True)
    return render(
        request,
        "garage/control.html",
        {
            **context,
            "commands": RemoteCommand.objects.select_related("user", "answer")[:10],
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
    if not record.accepted:
        what = "Έναρξη" if command == "start" else "Διακοπή"
        return render(request, "garage/_climate_status.html", _status_context(
            vehicle,
            f"{what}: η Toyota απέρριψε την εντολή (κωδικός {result.get('return_code')}). "
            "Συνήθως φταίει ξεκλείδωτο αυτοκίνητο, ανοιχτή πόρτα, κλειδί μέσα ή ήδη σε λειτουργία.",
            "bad",
        ))
    answers.follow(record)
    return render(request, "garage/_climate_status.html", _status_context(vehicle, record=record))


def current_command(vehicle, kinds):
    """The latest command of these kinds that the page should still show:
    followed right now, or answered in the last 10 minutes and not yet seen."""
    from datetime import timedelta

    from django.utils import timezone

    record = (
        RemoteCommand.objects.filter(vehicle=vehicle, kind__in=kinds, accepted=True,
                                     sent_at__gte=timezone.now() - timedelta(minutes=10))
        .select_related("vehicle", "answer").order_by("-sent_at").first()
    )
    if record and (answers.following(record) or not record.answer_seen):
        return record
    return None


@login_required
def climate_poll(request, command):
    """The command's progress, as the thread following the car stored it."""
    vehicle = Vehicle.objects.first()
    record = RemoteCommand.objects.filter(
        pk=request.GET.get("c") or None, kind=f"climate-{command}",
    ).select_related("vehicle", "answer").first()
    return render(request, "garage/_climate_status.html", _status_context(vehicle, record=record))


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
