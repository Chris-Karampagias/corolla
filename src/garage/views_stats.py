from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone

from . import stats
from .models import Trip
from .store import LOCAL_TZ


def _years():
    return sorted(set(Trip.objects.values_list("year", flat=True).distinct()), reverse=True)


@login_required
def stats_index(request):
    years = _years()
    year = years[0] if years else timezone.now().astimezone(LOCAL_TZ).year
    return redirect("stats-year", year=year)


@login_required
def stats_year(request, year):
    trips = Trip.objects.all()
    months = stats.by_month(trips, year)
    current = stats.totals(trips.filter(year=year))
    previous = stats.totals(trips.filter(year=year - 1))
    return render(
        request,
        "garage/stats_year.html",
        {
            "year": year,
            "years": _years(),
            "months": [m | {"name": stats.MONTHS[m["month"] - 1]} for m in months],
            "chart": stats.chart(months),
            "cards": stats.compare(current, previous),
            "current": current,
            "has_previous": bool(previous.get("trips")),
        },
    )


@login_required
def stats_month(request, year, month):
    if not 1 <= month <= 12:
        raise Http404
    trips = Trip.objects.filter(year=year, month=month)
    prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
    current = stats.totals(trips)
    previous = stats.totals(Trip.objects.filter(year=prev_year, month=prev_month))
    return render(
        request,
        "garage/stats_month.html",
        {
            "year": year,
            "month": month,
            "month_name": stats.MONTHS[month - 1],
            "previous_name": stats.MONTHS[prev_month - 1],
            "cards": stats.compare(current, previous),
            "current": current,
            "has_previous": bool(previous.get("trips")),
            "days": stats.by_day(trips),
            "trips": trips.order_by("-start_at"),
        },
    )
