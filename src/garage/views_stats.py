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
    trips = Trip.counted.all()
    return [stats.totals(trips.filter(year=y)) | {"year": y} for y in _years()]


def _years():
    return sorted(set(Trip.counted.values_list("year", flat=True).distinct()), reverse=True)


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


def _not_future(year_month):
    now = timezone.now().astimezone(LOCAL_TZ)
    return year_month if year_month <= (now.year, now.month) else None


def _picker(year=None, month=None):
    """The period picker's state: "all", one year, or one month of a year."""
    return {
        "picker_years": _years(),
        "picker_months": [
            {"number": number, "name": name, "short": stats.MONTHS_SHORT[number - 1],
             "future": bool(year) and not _not_future((year, number))}
            for number, name in enumerate(stats.MONTHS, start=1)
        ],
        "picker_year": year or "all",
        "picker_month": month or "",
    }


@login_required
def stats_index(request):
    """The latest year, or where the period picker points."""
    year, month = request.GET.get("year"), request.GET.get("month")
    if year == "all":
        return redirect("stats-all")
    if year and year.isdigit():
        if month and month.isdigit() and 1 <= int(month) <= 12:
            return redirect("stats-month", year=int(year), month=int(month))
        return redirect("stats-year", year=int(year))
    years = _years()
    latest = years[0] if years else timezone.now().astimezone(LOCAL_TZ).year
    return redirect("stats-year", year=latest)


@login_required
def stats_all(request):
    """Every year together: one column per month from the first trip on."""
    trips = Trip.counted.all()
    months = []
    for year in sorted(_years()):
        months += [m | {"year": year} for m in stats.by_month(trips, year)]
    with_data = [i for i, m in enumerate(months) if m.get("km")]
    months = months[with_data[0]: with_data[-1] + 1] if with_data else []
    chart = _linked(
        stats.hybrid_bars(
            months,
            label=lambda r: f"{stats.MONTHS_SHORT[r['month'] - 1]} {str(r['year'])[2:]}",
            name=lambda r: f"{stats.MONTHS[r['month'] - 1]} {r['year']}",
        ),
        lambda r: reverse("stats-month", args=[r["year"], r["month"]]) if r.get("trips") else "",
    )
    for index, bar in enumerate(chart["bars"]):
        # Many months: label the first and every January.
        bar["show_label"] = len(chart["bars"]) <= 12 or index == 0 or bar["row"]["month"] == 1
        bar["initial"] = bar["label"].split()[0][0]
    current = stats.totals(trips)
    return render(
        request,
        "garage/stats_all.html",
        {
            "chart": chart,
            "cards": stats.compare(current, {}),
            "current": current,
            "has_previous": False,
            "year_rows": _year_rows(),
            **_picker(),
        },
    )


@login_required
def stats_year(request, year):
    trips = Trip.counted.all()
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
            **_picker(year),
        },
    )


@login_required
def stats_month(request, year, month):
    if not 1 <= month <= 12:
        raise Http404
    trips = Trip.counted.filter(year=year, month=month)
    prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
    current = stats.totals(trips)
    previous = stats.totals(Trip.counted.filter(year=prev_year, month=prev_month))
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
            "trips": stats.with_fuel_cost(annotated(trips.filter(estimated=False)).order_by("-start_at")),
            "last_day": date(year, month, calendar.monthrange(year, month)[1]),
            "previous_month": (prev_year, prev_month),
            "next_month": _not_future((year, month + 1) if month < 12 else (year + 1, 1)),
            **_picker(year, month),
        },
    )
