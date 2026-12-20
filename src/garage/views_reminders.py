from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import MaintenanceRuleForm, RecipientForm
from .models import MaintenanceRule, NotificationRecipient, ReminderNotice, Vehicle
from .reminders import describe, evaluate


def _recipients_context(form=None, message=None):
    return {
        "recipients": NotificationRecipient.objects.all(),
        "recipient_form": form or RecipientForm(),
        "message": message,
    }


@login_required
def reminders(request):
    vehicle = Vehicle.objects.first()
    dues = []
    if vehicle:
        for rule in MaintenanceRule.objects.all():
            due = evaluate(vehicle, rule)
            dues.append({"due": due, "text": describe(due)})
    return render(
        request,
        "garage/reminders.html",
        {
            "vehicle": vehicle,
            "dues": dues,
            "notices": ReminderNotice.objects.select_related("rule")[:10],
            **_recipients_context(),
        },
    )


@login_required
def rule_edit(request, pk=None):
    rule = get_object_or_404(MaintenanceRule, pk=pk) if pk else None
    form = MaintenanceRuleForm(request.POST or None, instance=rule)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("reminders")
    return render(request, "garage/rule_form.html", {"form": form, "rule": rule})


@login_required
@require_POST
def rule_delete(request, pk):
    get_object_or_404(MaintenanceRule, pk=pk).delete()
    return redirect("reminders")


@login_required
@require_POST
def recipient_add(request):
    form = RecipientForm(request.POST)
    if form.is_valid():
        form.save()
        form = None
    return render(request, "garage/_recipients.html", _recipients_context(form))


@login_required
@require_POST
def recipient_toggle(request, pk):
    recipient = get_object_or_404(NotificationRecipient, pk=pk)
    recipient.active = not recipient.active
    recipient.save(update_fields=["active"])
    return render(request, "garage/_recipients.html", _recipients_context())


@login_required
@require_POST
def recipient_delete(request, pk):
    get_object_or_404(NotificationRecipient, pk=pk).delete()
    return render(request, "garage/_recipients.html", _recipients_context())


@login_required
@require_POST
def test_email(request):
    from .mail import MailError, send

    addresses = list(
        NotificationRecipient.objects.filter(active=True).values_list("email", flat=True)
    )
    if not addresses:
        message = "Δεν υπάρχει ενεργός παραλήπτης."
    else:
        failed = []
        for address in addresses:
            try:
                send(
                    address,
                    "Δοκιμή ειδοποιήσεων · Corolla",
                    "Αν το διαβάζεις, οι ειδοποιήσεις για service και λάδια φτάνουν σε αυτό το email.",
                )
            except MailError as error:
                failed.append(f"{address}: {error}")
        message = (
            "Απέτυχε: " + "; ".join(failed)
            if failed
            else f"Στάλθηκε δοκιμαστικό σε {len(addresses)} παραλήπτες."
        )
    return render(request, "garage/_recipients.html", _recipients_context(message=message))
