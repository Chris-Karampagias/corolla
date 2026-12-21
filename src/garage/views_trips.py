"""Trips: the filterable list, one trip on the map, and where the car goes."""

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import ExpressionWrapper, F, FloatField, Value
from django.db.models.functions import NullIf
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import places, stats
from .forms import BasecoatMixin
from .models import SavedPlace, Trip, TripRoute
from .store import LOCAL_TZ

PAGE_SIZE = 40

SORTS = {
    "date": "start_at",
    "km": "distance_km",
    "time": "duration_s",
    "cons": "consumption",
    "fuel": "fuel_l",
    "ev": "ev_pct",
    "score": "score",
}


class TripFilter(BasecoatMixin, forms.Form):
    date_from = forms.DateField(label="Από", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Έως", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    km_min = forms.FloatField(label="Απόσταση από (km)", required=False, min_value=0)
    km_max = forms.FloatField(label="έως (km)", required=False, min_value=0)
    min_min = forms.IntegerField(label="Διάρκεια από (λεπτά)", required=False, min_value=0)
    min_max = forms.IntegerField(label="έως (λεπτά)", required=False, min_value=0)
    score_min = forms.IntegerField(label="Βαθμός από", required=False, min_value=0, max_value=100)
    score_max = forms.IntegerField(label="έως", required=False, min_value=0, max_value=100)
    cons_max = forms.FloatField(label="Κατανάλωση έως (l/100)", required=False, min_value=0)
    ev_min = forms.IntegerField(label="Ηλεκτρικά τουλάχιστον (%)", required=False, min_value=0, max_value=100)
    sort = forms.CharField(required=False, widget=forms.HiddenInput)
    # Trips to one place, from the search: "lat,lon".
    to = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_to(self):
        value = self.cleaned_data["to"]
        if not value:
            return None
        try:
            lat, lon = (float(v) for v in value.split(","))
        except ValueError:
            raise forms.ValidationError("Άκυρο σημείο.") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise forms.ValidationError("Άκυρο σημείο.")
        return lat, lon

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if isinstance(field, (forms.FloatField, forms.IntegerField)):
                field.widget.attrs.update({"inputmode": "decimal", "placeholder": "—"})
                if isinstance(field, forms.FloatField):
                    field.widget.attrs["step"] = "any"


def annotated(trips=None):
    trips = Trip.objects.all() if trips is None else trips
    distance = NullIf(F("distance_km"), Value(0.0))
    return trips.annotate(
        consumption=ExpressionWrapper(F("fuel_l") * 100.0 / distance, output_field=FloatField()),
        ev_pct=ExpressionWrapper(F("ev_distance_km") * 100.0 / distance, output_field=FloatField()),
    )


def _filtered(data):
    trips = annotated()
    form = TripFilter(data)
    if not form.is_valid():
        return form, trips.order_by("-start_at"), "-date"
    d = form.cleaned_data
    if d["date_from"]:
        trips = trips.filter(start_at__date__gte=d["date_from"])
    if d["date_to"]:
        trips = trips.filter(start_at__date__lte=d["date_to"])
    if d["to"]:
        trips = places.ended_near(trips, *d["to"])
    for field, lookup, value in (
        ("distance_km", "gte", d["km_min"]),
        ("distance_km", "lte", d["km_max"]),
        ("duration_s", "gte", d["min_min"] * 60 if d["min_min"] is not None else None),
        ("duration_s", "lte", d["min_max"] * 60 if d["min_max"] is not None else None),
        ("score", "gte", d["score_min"]),
        ("score", "lte", d["score_max"]),
        ("consumption", "lte", d["cons_max"]),
        ("ev_pct", "gte", d["ev_min"]),
    ):
        if value is not None:
            trips = trips.filter(**{f"{field}__{lookup}": value})
    sort = d["sort"] or "-date"
    key = SORTS.get(sort.lstrip("-"), "start_at")
    descending = sort.startswith("-")
    order = F(key).desc(nulls_last=True) if descending else F(key).asc(nulls_last=True)
    return form, trips.order_by(order, "-start_at"), sort


# Filters only Toyota's own trips can match (a place, a distance, a score…).
TRIP_FILTERS = ("to", "km_min", "km_max", "min_min", "min_max", "score_min", "score_max", "cons_max", "ev_min")


def _summary(form, trips):
    """The totals above the list, counted like the statistics: from
    Trip.counted, so with the estimated days (the km the odometer shows
    without a trip from Toyota), within the chosen dates. With a filter only
    Toyota's trips can match, the totals are of the trips shown."""
    data = form.cleaned_data if form.is_valid() else {}
    if any(data.get(key) not in (None, "") for key in TRIP_FILTERS):
        return stats.totals(trips)
    counted = Trip.counted.all()
    if data.get("date_from"):
        counted = counted.filter(start_at__date__gte=data["date_from"])
    if data.get("date_to"):
        counted = counted.filter(start_at__date__lte=data["date_to"])
    return stats.totals(counted)


def _query(request, **changes):
    params = request.GET.copy()
    for key, value in changes.items():
        if value is None:
            params.pop(key, None)
        else:
            params[key] = value
    if "sort" in changes:
        params.pop("page", None)
    return params.urlencode()


@login_required
def trip_list(request):
    form, trips, sort = _filtered(request.GET)
    page = Paginator(trips, PAGE_SIZE).get_page(request.GET.get("page"))
    page.object_list = stats.with_fuel_cost(page.object_list)
    columns = []
    for key, label in (
        ("date", "Αναχώρηση"), ("km", "Απόσταση"), ("time", "Διάρκεια"),
        ("cons", "l/100 km"), ("fuel", "Βενζίνη"), ("cost", "Κόστος"), ("ev", "Ηλεκτρικά"),
        ("score", "Βαθμός"),
    ):
        if key == "cost":  # follows the litres; sorting by litres is enough
            columns.append({"key": key, "label": label, "sortable": False})
            continue
        current = sort.lstrip("-") == key
        descending = sort.startswith("-")
        # First click sorts the most interesting way: newest, longest, best.
        next_sort = (key if descending else f"-{key}") if current else (key if key == "cons" else f"-{key}")
        columns.append({
            "key": key, "label": label, "sortable": True, "current": current, "descending": descending,
            "query": _query(request, sort=next_sort),
        })
    filters_on = form.is_valid() and any(
        v not in (None, "") for k, v in form.cleaned_data.items() if k != "sort"
    )
    to = form.cleaned_data.get("to") if form.is_valid() else None
    context = {
        "form": form,
        "page": page,
        "columns": columns,
        "summary": _summary(form, trips),
        "filters_on": filters_on,
        # The panel opens for its own fields; the place has its own line.
        "fields_on": filters_on and any(
            v not in (None, "") for k, v in form.cleaned_data.items() if k not in ("sort", "to")
        ),
        "to_place": (places.name_of(*to) or "ένα σημείο") if to else "",
        "page_query": _query(request, page=None),
        "total": Trip.objects.count(),
        "sort": sort,
        "sort_choices": [
            ("-date", "Νεότερες"), ("date", "Παλαιότερες"), ("-km", "Μεγαλύτερη απόσταση"),
            ("-time", "Μεγαλύτερη διάρκεια"), ("cons", "Χαμηλή κατανάλωση"),
            ("-fuel", "Περισσότερη βενζίνη"), ("-ev", "Πιο ηλεκτρικές"),
            ("-score", "Καλύτερη βαθμολογία"), ("score", "Χειρότερη βαθμολογία"),
        ],
    }
    partial = request.headers.get("HX-Target") == "trip-results"
    context["partial"] = partial
    template = "garage/_trip_results.html" if partial else "garage/trips.html"
    return render(request, template, context)


@login_required
def trip_detail(request, pk):
    trip = get_object_or_404(annotated(), pk=pk)
    stats.with_fuel_cost([trip])
    newer = Trip.objects.filter(start_at__gt=trip.start_at).order_by("start_at").first()
    older = Trip.objects.filter(start_at__lt=trip.start_at).order_by("-start_at").first()
    return render(
        request,
        "garage/trip.html",
        {"trip": trip, "newer": newer, "older": older, "local_start": trip.start_at.astimezone(LOCAL_TZ)},
    )


@login_required
def trip_route(request, pk):
    """The route for the map; fetched from Toyota the first time it is asked."""
    trip = get_object_or_404(Trip, pk=pk)
    route = TripRoute.objects.filter(trip=trip).first()
    error = None
    if route is None:
        from . import routes
        from .sync import _credentials

        try:
            routes.fetch_one(trip, _credentials())
            route = TripRoute.objects.filter(trip=trip).first()
        except Exception as exc:  # noqa: BLE001 - shown on the map
            error = f"{type(exc).__name__}: {exc}"
    points = route.points if route else []
    if not points and trip.start_lat is not None:
        points = [[trip.start_lat, trip.start_lon, 0], [trip.end_lat, trip.end_lon, 0]]
    return render(
        request,
        "garage/_trip_map.html",
        {"trip": trip, "points": points, "has_route": bool(route and route.points), "error": error},
    )


@login_required
def trip_places(request):
    top = places.frequent(limit=12)
    most = top[0]["visits"] if top else 0
    for item in top:
        item["share"] = item["visits"] / most * 100 if most else 0
    return render(
        request,
        "garage/places.html",
        {
            "places": top,
            "heat": places.heat(),
            "markers": [
                {"lat": p["lat"], "lon": p["lon"], "visits": p["visits"],
                 "name": (p["place"].name if p["place"] else "") or "", "rank": i + 1}
                for i, p in enumerate(top)
            ],
            "routes_missing": Trip.objects.filter(route__isnull=True).count(),
            "total": Trip.objects.count(),
        },
    )


@login_required
def trip_recent(request):
    """Saved destinations and the last trips' ones, to search and navigate."""
    items = places.recent()
    saved = list(SavedPlace.objects.all())
    return render(
        request,
        "garage/recent.html",
        {
            "items": items,
            "saved": saved,
            "saved_markers": [
                {"lat": p.latitude, "lon": p.longitude, "name": p.name, "id": p.pk} for p in saved
            ],
            "markers": [
                {
                    "lat": item["lat"],
                    "lon": item["lon"],
                    "rank": i + 1,
                    "name": (item["saved"].name if item["saved"] else "")
                    or (item["place"].name if item["place"] else "")
                    or "",
                    "when": item["trip"].end_at.astimezone(LOCAL_TZ).strftime("%-d/%-m %H:%M"),
                }
                for i, item in enumerate(items)
            ],
        },
    )


class SavedPlaceForm(forms.ModelForm):
    class Meta:
        model = SavedPlace
        fields = ["name", "latitude", "longitude", "address"]

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if not name:
            raise forms.ValidationError("Γράψε ένα όνομα.")
        return name

    def clean(self):
        data = super().clean()
        lat, lon = data.get("latitude"), data.get("longitude")
        if lat is not None and not -90 <= lat <= 90 or lon is not None and not -180 <= lon <= 180:
            raise forms.ValidationError("Το σημείο δεν είναι σωστό.")
        return data


def _back(request):
    return redirect(reverse("trip-recent") + request.POST.get("anchor", ""))


@login_required
@require_POST
def saved_place_new(request):
    form = SavedPlaceForm(request.POST)
    if form.is_valid():
        place = form.save()
        messages.success(request, f"Αποθηκεύτηκε ως «{place.name}».")
    else:
        messages.error(request, " ".join(e for errors in form.errors.values() for e in errors))
    return _back(request)


@login_required
@require_POST
def saved_place_edit(request, pk):
    place = get_object_or_404(SavedPlace, pk=pk)
    name = " ".join(request.POST.get("name", "").split())[:80]
    if name:
        place.name = name
        place.save(update_fields=["name"])
        messages.success(request, f"Το όνομα άλλαξε σε «{name}».")
    else:
        messages.error(request, "Γράψε ένα όνομα.")
    return _back(request)


@login_required
@require_POST
def saved_place_delete(request, pk):
    place = get_object_or_404(SavedPlace, pk=pk)
    place.delete()
    messages.success(request, f"Το «{place.name}» δεν είναι πια αποθηκευμένο.")
    return _back(request)
