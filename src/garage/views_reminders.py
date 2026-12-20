from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import MaintenanceRuleForm
from .models import MaintenanceRule, NotificationRecipient, ReminderNotice, Vehicle
from .forecast import pace
from .deadlines import deadlines
from .reminders import describe, evaluate


@login_required
def reminders(request):
    vehicle = Vehicle.objects.first()
    dues = []
    current_pace = pace(vehicle) if vehicle else None
    if vehicle:
        for rule in MaintenanceRule.objects.all():
            due = evaluate(vehicle, rule, current_pace=current_pace)
            dues.append({"due": due, "text": describe(due)})
    return render(
        request,
        "garage/reminders.html",
        {
            "vehicle": vehicle,
            "dues": dues,
            "deadlines": deadlines(vehicle),
            "pace": current_pace,
            "notices": ReminderNotice.objects.select_related("rule")[:10],
            "active_recipients": NotificationRecipient.objects.filter(active=True).count(),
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
