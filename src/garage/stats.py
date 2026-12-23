"""Trip statistics per month and per year.

Grouping uses the stored year/month (D1 cannot extract them from dates).
Scores are weighted by distance, which matches Toyota's own monthly figure.
"""

from collections import defaultdict

from django.db.models import Count, F, Q, Sum
from django.utils.formats import number_format

from . import fuel as fuel_prices
from .store import LOCAL_TZ

MONTHS = [
    "Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος",
    "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος",
]
MONTHS_GENITIVE = [
    "Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου",
    "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου",
]
MONTHS_SHORT = ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μάι", "Ιούν", "Ιούλ", "Αύγ", "Σεπ", "Οκτ", "Νοέ", "Δεκ"]

AGGREGATES = {
    # Estimated days (Trip.estimated) add km, litres and time, never trips.
    "trips": Count("id", filter=Q(estimated=False)),
    "estimated_km": Sum("distance_km", filter=Q(estimated=True)),
    "km": Sum("distance_km"),
    "seconds": Sum("duration_s"),
    "fuel": Sum("fuel_l"),
    "ev_km": Sum("ev_distance_km"),
    "scored_km": Sum("distance_km", filter=Q(score__isnull=False)),
    "score_km": Sum(F("score") * F("distance_km")),
    "acc_km": Sum("distance_km", filter=Q(score_acceleration__isnull=False)),
    "acc_score_km": Sum(F("score_acceleration") * F("distance_km")),
    "brake_km": Sum("distance_km", filter=Q(score_braking__isnull=False)),
    "brake_score_km": Sum(F("score_braking") * F("distance_km")),
}


def _ratio(a, b, scale=1):
    return a / b * scale if a is not None and b else None


def derive(row: dict) -> dict:
    """Adds the readable figures to one aggregate row."""
    km = row.get("km") or 0
    hours = (row.get("seconds") or 0) / 3600
    return row | {
        "km": km,
        "hours": hours,
        "speed": _ratio(km, hours),
        "consumption": _ratio(row.get("fuel"), km, 100),
        "ev_share": _ratio(row.get("ev_km"), km, 100),
        "score": _ratio(row.get("score_km"), row.get("scored_km")),
        "acceleration": _ratio(row.get("acc_score_km"), row.get("acc_km")),
        "braking": _ratio(row.get("brake_score_km"), row.get("brake_km")),
        "fuel_price": _ratio(row.get("fuel_cost"), row.get("priced_l")),
    }


def fuel_costs(trips, key) -> dict:
    """Petrol cost per group (key of the local day): each trip's litres at
    the average price of its day (garage.fuel). Trips without a price nearby
    are left out of the cost, so `priced_l` can be less than `fuel`.
    """
    rows = [(s.astimezone(LOCAL_TZ).date(), l) for s, l in trips.filter(fuel_l__gt=0).values_list("start_at", "fuel_l")]
    if not rows:
        return {}
    table = fuel_prices.prices(min(d for d, _ in rows), max(d for d, _ in rows))
    groups = defaultdict(lambda: {"fuel_cost": 0.0, "priced_l": 0.0})
    for day, litres in rows:
        price = fuel_prices.price_on(day, table)
        if price is not None:
            group = groups[key(day)]
            group["fuel_cost"] += litres * float(price)
            group["priced_l"] += litres
    return dict(groups)


def totals(trips) -> dict:
    cost = fuel_costs(trips, lambda day: "all").get("all", {})
    return derive(trips.aggregate(**AGGREGATES) | cost)


def by_month(trips, year: int) -> list[dict]:
    costs = fuel_costs(trips.filter(year=year), lambda day: day.month)
    rows = {
        r["month"]: derive(r | costs.get(r["month"], {}))
        for r in trips.filter(year=year).values("month").annotate(**AGGREGATES).order_by("month")
    }
    return [
        rows.get(m) or derive({"month": m, "trips": 0}) | {"month": m}
        for m in range(1, 13)
    ]


def by_day(trips) -> list[dict]:
    """Per local day; done in Python (a month is a few hundred trips at most)."""
    costs = fuel_costs(trips, lambda day: day)
    days = defaultdict(list)
    for trip in trips.order_by("start_at"):
        days[trip.start_at.astimezone(LOCAL_TZ).date()].append(trip)
    rows = []
    for day, items in sorted(days.items()):
        row = {
            "trips": sum(1 for t in items if not t.estimated),
            "estimated_km": sum(t.distance_km for t in items if t.estimated),
            "km": sum(t.distance_km for t in items),
            "seconds": sum(t.duration_s for t in items),
            "fuel": sum(t.fuel_l or 0 for t in items),
            "ev_km": sum(t.ev_distance_km or 0 for t in items),
            "scored_km": sum(t.distance_km for t in items if t.score is not None),
            "score_km": sum(t.score * t.distance_km for t in items if t.score is not None),
        }
        rows.append(derive(row | costs.get(day, {})) | {"day": day})
    return rows


# Figures shown with a comparison: key, label, unit, decimals, lower is better, icon.
COMPARED = [
    ("km", "Απόσταση", "km", 0, False, "route"),
    ("trips", "Διαδρομές", "", 0, False, "pin"),
    ("hours", "Οδήγηση", "ώρες", 1, False, "clock"),
    ("consumption", "Κατανάλωση", "l/100", 1, True, "gauge"),
    ("fuel", "Βενζίνη", "l", 1, True, "fuel"),
    ("fuel_cost", "Κόστος βενζίνης", "€", 2, True, "euro"),
    ("ev_share", "Ηλεκτρικά", "%", 0, False, "bolt"),
    ("score", "Βαθμολογία", "", 0, False, "star"),
]


def _fmt(value, decimals):
    if value is None:
        return "—"
    # number_format cuts decimals instead of rounding: round first.
    return number_format(round(value, decimals), decimals, force_grouping=True)


def compare(current: dict, previous: dict) -> list[dict]:
    """One card per figure: value, previous value, and the change."""
    cards = []
    for key, label, unit, decimals, lower_better, icon in COMPARED:
        now, before = current.get(key), previous.get(key)
        change = tone = None
        if now is not None and before:
            if unit in ("%", "") and key != "trips":  # points, not percent of percent
                diff = now - before
                change = f"{'+' if diff >= 0 else '−'}{_fmt(abs(diff), max(decimals, 0))}"
            else:
                diff = (now - before) / before * 100
                change = f"{'+' if diff >= 0 else '−'}{_fmt(abs(diff), 0)}%"
            if abs(diff) >= 0.5:
                tone = "good" if (diff < 0) == lower_better else "bad"
        cards.append(
            {
                "label": label,
                "icon": icon,
                "value": _fmt(now, decimals),
                "unit": unit,
                "previous": _fmt(before, decimals),
                "change": change,
                "tone": tone,
            }
        )
    return cards


def chart(rows: list[dict], key="km") -> list[dict]:
    """Column heights (percent of the tallest) for the monthly chart."""
    top = max((r.get(key) or 0 for r in rows), default=0) or 1
    return [
        {
            "label": MONTHS_SHORT[r["month"] - 1],
            "name": MONTHS[r["month"] - 1],
            "value": r.get(key) or 0,
            "text": _fmt(r.get(key) or 0, 0),
            "height": (r.get(key) or 0) / top * 100,
            "month": r["month"],
            "has_data": bool(r.get("trips") or r.get("km")),
        }
        for r in rows
    ]


def hybrid_bars(rows: list[dict], label, name) -> dict:
    """Stacked electric/engine km per row (month or day), heights in percent
    of the tallest; consumption and the petrol cost each on its own scale."""
    top = max((r.get("km") or 0 for r in rows), default=0) or 1
    top_cons = max((r.get("consumption") or 0 for r in rows), default=0) or 1
    top_cost = max((r.get("fuel_cost") or 0 for r in rows), default=0) or 1
    bars = []
    for r in rows:
        km = r.get("km") or 0
        ev = min(r.get("ev_km") or 0, km)
        bars.append({
            "label": label(r),
            "name": name(r),
            "km": km,
            "ev_km": ev,
            "engine_km": km - ev,
            "ev_height": ev / top * 100,
            "engine_height": (km - ev) / top * 100,
            "ev_share": r.get("ev_share"),
            "consumption": r.get("consumption"),
            "cons_height": (r.get("consumption") or 0) / top_cons * 100,
            "fuel_l": r.get("fuel") or 0,
            "fuel_cost": r.get("fuel_cost"),
            "fuel_price": r.get("fuel_price"),
            "cost_height": (r.get("fuel_cost") or 0) / top_cost * 100,
            "trips": r.get("trips") or 0,
            "estimated_km": r.get("estimated_km") or 0,
            "row": r,
        })
    return {
        "bars": bars, "top": top, "top_cons": top_cons, "top_cost": top_cost,
        "has_cost": any(r.get("fuel_cost") for r in rows),
    }


def with_fuel_cost(trips) -> list:
    """The trips as a list, each with `fuel_price` (€/l of its day) and
    `fuel_cost` (€), both None when the trip burnt no petrol or has no price."""
    trips = list(trips)
    days = [trip.start_at.astimezone(LOCAL_TZ).date() for trip in trips]
    table = fuel_prices.prices(min(days), max(days)) if days else {}
    for trip, day in zip(trips, days):
        price = fuel_prices.price_on(day, table) if trip.fuel_l else None
        trip.fuel_price = price
        trip.fuel_cost = trip.fuel_l * float(price) if price is not None else None
    return trips
