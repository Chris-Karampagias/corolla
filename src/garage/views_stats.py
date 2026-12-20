from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

import calendar
from datetime import date

from . import stats
from .models import Trip
from .store import LOCAL_TZ
from .views_trips import annotated


def _linked(chart, href):
    for index, bar in enumerate(chart["bars"]):
        bar["href"] = href(bar["row"])
        # Tooltips of the edge columns open inwards.
        count = len(chart["bars"])
        bar["edge"] = "start" if index < 2 else "end" if index >= count - 2 else ""
        bar["show_label"] = count <= 12 or index == 0 or (index + 1) % 5 == 0
        # Phones: month initials (Ι Φ Μ …); day numbers stay as they are.
        bar["initial"] = bar["label"] if bar["label"].isdigit() else bar["label"][0]
    return chart


def _year_rows():
    trips = Trip.objects.all()
    return [stats.totals(trips.filter(year=y)) | {"year": y} for y in _years()]


def _years():
    return sorted(set(Trip.objects.values_list("year", flat=True).distinct()), reverse=True)


def _month_days(year, month, rows):
    """Every day of the month, empty ones too, so the chart keeps its shape."""
    import calendar
    from datetime import date

    by_day = {r["day"]: r for r in rows}
    days = calendar.monthrange(year, month)[1]
    return [
        by_day.get(date(year, month, d)) or stats.derive({"trips": 0}) | {"day": date(year, month, d)}
        for d in range(1, days + 1)
    ]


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
            "chart": _linked(
                stats.hybrid_bars(
                    months,
                    label=lambda r: stats.MONTHS_SHORT[r["month"] - 1],
                    name=lambda r: f"{stats.MONTHS[r['month'] - 1]} {year}",
                ),
                lambda r: reverse("stats-month", args=[year, r["month"]]) if r.get("trips") else "",
            ),
            "year_rows": _year_rows(),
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
            "chart": _linked(
                stats.hybrid_bars(
                    _month_days(year, month, stats.by_day(trips)),
                    label=lambda r: str(r["day"].day),
                    name=lambda r: f"{r['day'].day} {stats.MONTHS_GENITIVE[month - 1]}",
                ),
                lambda r: (
                    f"{reverse('trips')}?date_from={r['day']:%Y-%m-%d}&date_to={r['day']:%Y-%m-%d}"
                    if r.get("trips") else ""
                ),
            ),
            "trips": annotated(trips).order_by("-start_at"),
            "last_day": date(year, month, calendar.monthrange(year, month)[1]),
        },
    )
