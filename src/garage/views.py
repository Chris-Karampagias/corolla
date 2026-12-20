from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ServiceRecordForm
from .models import ServiceRecord, SyncRun, Vehicle
from .reminders import evaluate_all
from .store import LOCAL_TZ
from .sync import SyncBusy, sync


def _month(vehicle):
    now = timezone.now().astimezone(LOCAL_TZ)
    totals = vehicle.trips.filter(year=now.year, month=now.month).aggregate(
        trips=Count("id"),
        km=Sum("distance_km"),
        fuel=Sum("fuel_l"),
        ev_km=Sum("ev_distance_km"),
        seconds=Sum("duration_s"),
        scored_km=Sum("distance_km", filter=Q(score__isnull=False)),
        score_km=Sum(F("score") * F("distance_km")),
    )
    km = totals["km"] or 0
    # Weighted by distance, as Toyota does.
    totals["score"] = totals["score_km"] / totals["scored_km"] if totals["scored_km"] else None
    totals["consumption"] = totals["fuel"] / km * 100 if km and totals["fuel"] else None
    totals["ev_share"] = totals["ev_km"] / km * 100 if km and totals["ev_km"] else None
    totals["date"] = now
    return totals


@login_required
def overview(request):
    vehicle = Vehicle.objects.first()
    context = {"vehicle": vehicle, "last_run": SyncRun.objects.first()}
    if vehicle:
        from .views_trips import annotated

        month = _month(vehicle)
        month["engine_km"] = max((month["km"] or 0) - (month["ev_km"] or 0), 0)
        context |= {
            "dues": evaluate_all(vehicle),
            "month": month,
            "status": vehicle.statuses.first(),
            "location": vehicle.locations.order_by("-recorded_at").first(),
            "trips": annotated(vehicle.trips.all()).order_by("-start_at")[:5],
        }
    return render(request, "garage/overview.html", context)


@login_required
@require_POST
def sync_now(request):
    try:
        run = sync()
    except SyncBusy as busy:
        return render(request, "garage/_sync_panel.html", {"last_run": None, "message": str(busy)})
    if run.ok:
        response = HttpResponse(status=204)
        response["HX-Refresh"] = "true"
        return response
    return render(request, "garage/_sync_panel.html", {"last_run": run})


@login_required
def services(request, pk=None):
    vehicle = Vehicle.objects.first()
    record = get_object_or_404(ServiceRecord, pk=pk) if pk else None
    if request.method == "POST" and vehicle:
        form = ServiceRecordForm(request.POST, instance=record)
        if form.is_valid():
            saved = form.save(commit=False)
            if not record:
                saved.vehicle = vehicle
            saved.save()
            return redirect("services")
    else:
        initial = {"date": timezone.now().astimezone(LOCAL_TZ).date()}
        if vehicle and vehicle.odometer_km and not record:
            initial["odometer_km"] = round(vehicle.odometer_km)
        form = ServiceRecordForm(instance=record, initial=None if record else initial)
    return render(
        request,
        "garage/services.html",
        {
            "vehicle": vehicle,
            "form": form,
            "editing": record,
            "records": ServiceRecord.objects.all() if vehicle else [],
        },
    )


@login_required
@require_POST
def service_delete(request, pk):
    record = get_object_or_404(ServiceRecord, pk=pk, source=ServiceRecord.Source.MANUAL)
    record.delete()
    return redirect("services")
