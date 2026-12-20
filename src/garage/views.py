from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import SavedPlace, SyncRun, Trip, Vehicle
from .reminders import evaluate_all
from . import places, stats
from .stats import fuel_costs
from .store import LOCAL_TZ
from .sync import SyncBusy, sync


def _month(vehicle):
    now = timezone.now().astimezone(LOCAL_TZ)
    # With the estimated days: they are km the car did this month.
    month_trips = Trip.counted.filter(vehicle=vehicle, year=now.year, month=now.month)
    totals = month_trips.aggregate(
        trips=Count("id", filter=Q(estimated=False)),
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
    totals["fuel_cost"] = fuel_costs(month_trips, lambda day: "all").get("all", {}).get("fuel_cost")
    totals["date"] = now
    return totals


@login_required
def overview(request):
    vehicle = Vehicle.objects.first()
    context = {"vehicle": vehicle, "last_run": SyncRun.objects.first()}
    if vehicle:
        from .views_climate import controls_context
        from .views_trips import annotated

        month = _month(vehicle)
        month["engine_km"] = max((month["km"] or 0) - (month["ev_km"] or 0), 0)
        context |= {
            **controls_context(vehicle),
            "dues": evaluate_all(vehicle),
            "month": month,
            "status": vehicle.statuses.first(),
            "location": vehicle.locations.order_by("-recorded_at").first(),
            "trips": stats.with_fuel_cost(annotated(vehicle.trips.all()).order_by("-start_at")[:5]),
            "saved_places": SavedPlace.objects.all()[:8],
            "recent_places": places.recent_unique(5),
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
