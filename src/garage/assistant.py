"""The Βοηθός: questions about the car in plain words, answered by a language
model on Cloudflare Workers AI from the app's own data.

The model gets a short sheet of facts (the car now, what is due, the app's
pages) and tools that only read: the figures of a period, trips, frequent
destinations, maintenance, petrol prices, the documents (all their text: the
owner wants every detail searchable), the manual looked up through its index,
the insurance and the registration. It cannot change anything or send the car
a command. Trips go with place names, never coordinates.
"""

import ast
import inspect
import json
import logging
import re
from datetime import date

from django.conf import settings
from django.db.models import Avg, Max, Min, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.html import escape
from django.utils.safestring import mark_safe

from . import places, planned, search, stats
from .deadlines import deadlines, first_registration
from .forecast import pace
from .models import (
    Document, DocumentPage, FuelPrice, InsurancePolicy, ParkingLocation, Place, SavedPlace, ServiceRecord,
    StatusSnapshot, Trip, Vehicle,
)
from .reminders import evaluate_all
from .semantic import enabled
from .store import LOCAL_TZ

log = logging.getLogger(__name__)

MODEL = settings.ASSISTANT_MODEL
MAX_ROUNDS = 5
HISTORY = 12  # earlier messages sent with each question
MAX_RESULT = 12000  # characters of one tool's answer: the manual's pages are long

WEEKDAYS = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
SUGGESTIONS = [
    "Πόσα χιλιόμετρα κάναμε αυτόν τον μήνα;",
    "Πόσο ξοδέψαμε σε βενζίνη φέτος;",
    "Πότε είναι το επόμενο service και πόσο θα κοστίσει;",
    "Ποια ήταν η μεγαλύτερη διαδρομή μας;",
    "Πού πηγαίνουμε πιο συχνά;",
    "Πόσο ηλεκτρικά οδηγούμε;",
    "Τι καλύπτει η ασφάλεια και πότε λήγει;",
    "Τι πίεση θέλουν τα λάστιχα;",
]


def _today() -> date:
    return timezone.now().astimezone(LOCAL_TZ).date()


def _n(value, decimals=0):
    """A number rounded for the model, or None."""
    if value is None:
        return None
    value = round(float(value), decimals)
    return int(value) if decimals == 0 else value


def _day(text) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _when(day) -> str:
    return f"{day.day}/{day.month}/{day.year}" if day else ""


def _between(trips, date_from, date_to):
    start, end = _day(date_from), _day(date_to)
    if start:
        trips = trips.filter(start_at__date__gte=start)
    if end:
        trips = trips.filter(start_at__date__lte=end)
    return trips, start, end


# --- the tools -----------------------------------------------------------------

def tool_stats(period: str = "", date_from: str = "", date_to: str = "") -> dict:
    """Figures of a period: a year (YYYY), a month (YYYY-MM), all time
    ("all"), or the days from date_from to date_to (YYYY-MM-DD)."""
    trips = Trip.counted.all()
    label = "όλο το διάστημα"
    by_month = None
    period = (period or "").strip()
    if date_from or date_to:
        trips, start, end = _between(trips, date_from, date_to)
        label = f"{_when(start) or 'αρχή'} έως {_when(end) or 'σήμερα'}"
    elif re.fullmatch(r"\d{4}-\d{1,2}", period):
        year, month = (int(x) for x in period.split("-"))
        trips = trips.filter(year=year, month=month)
        label = f"{stats.MONTHS[month - 1]} {year}"
    elif re.fullmatch(r"\d{4}", period):
        year = int(period)
        trips = trips.filter(year=year)
        label = str(year)
        by_month = [
            {"month": f"{year}-{row['month']:02d}", "km": _n(row["km"]), "trips": row.get("trips") or 0,
             "fuel_l": _n(row.get("fuel"), 1), "fuel_cost_eur": _n(row.get("fuel_cost"), 2),
             "consumption_l_per_100km": _n(row.get("consumption"), 1), "electric_pct": _n(row.get("ev_share"))}
            for row in stats.by_month(Trip.counted.all(), year) if row.get("km")
        ]
    total = stats.totals(trips)
    out = {
        "period": label,
        "km": _n(total["km"], 1),
        "trips": total.get("trips") or 0,
        "driving_hours": _n(total["hours"], 1),
        "fuel_l": _n(total.get("fuel"), 1),
        "fuel_cost_eur": _n(total.get("fuel_cost"), 2),
        "consumption_l_per_100km": _n(total["consumption"], 2),
        "electric_km": _n(total.get("ev_km")),
        "electric_pct": _n(total["ev_share"]),
        "average_speed_kmh": _n(total["speed"]),
        "driving_score": _n(total["score"]),
    }
    if total.get("estimated_km"):
        out["estimated_km"] = _n(total["estimated_km"])
        out["note"] = "Μέρος των km είναι εκτίμηση για μέρες χωρίς διαδρομές από την Toyota (12–22/10/2026)."
    if by_month is not None:
        out["months"] = by_month
    if period == "all":
        years = sorted(set(Trip.counted.values_list("year", flat=True)))
        out["months"] = [
            {"month": f"{y}-{row['month']:02d}", "km": _n(row["km"]), "trips": row.get("trips") or 0,
             "fuel_cost_eur": _n(row.get("fuel_cost"), 2), "consumption_l_per_100km": _n(row.get("consumption"), 1)}
            for y in years for row in stats.by_month(Trip.counted.all(), y) if row.get("km")
        ]
    return out


ORDERS = {
    "recent": ("-start_at",),
    "oldest": ("start_at",),
    "longest": ("-distance_km",),
    "shortest": ("distance_km",),
    "longest_time": ("-duration_s",),
    "most_fuel": ("-fuel_l",),
    "fastest": ("-average_speed_kmh",),
    "best_score": ("-score",),
    "worst_score": ("score",),
}


class _Names:
    """Place names for trip ends: the owner's saved names first."""

    def __init__(self):
        self.saved = list(SavedPlace.objects.all())
        self.places = {p.key: (p.name or p.area) for p in Place.objects.exclude(name="", area="")}

    def __call__(self, lat, lon) -> str:
        unnamed = "μέρος χωρίς όνομα"
        if lat is None or lon is None:
            return unnamed
        saved = places.saved_near(lat, lon, self.saved)
        return saved.name if saved else self.places.get(places._key(lat, lon)) or unnamed


def tool_trips(date_from: str = "", date_to: str = "", place: str = "", order: str = "recent",
               limit: int = 10) -> dict:
    """Trips, with where from and to, km, time, petrol and its cost."""
    from .search import fold

    trips, _, _ = _between(Trip.objects.all(), date_from, date_to)
    order = order if order in ORDERS else "recent"
    if order in ("best_score", "worst_score"):
        trips = trips.exclude(score=None)
    if order == "most_fuel":
        trips = trips.exclude(fuel_l=None)
    trips = trips.order_by(*ORDERS[order])
    limit = max(1, min(int(limit or 10), 30))
    name = _Names()
    if place:
        wanted = fold(place)
        picked = []
        for trip in trips:
            ends = (name(trip.start_lat, trip.start_lon), name(trip.end_lat, trip.end_lon))
            if any(wanted in fold(e) for e in ends):
                picked.append(trip)
        matching, trips = len(picked), picked[:limit]
    else:
        matching, trips = trips.count(), list(trips[:limit])
    rows = []
    for trip in stats.with_fuel_cost(trips):
        start = trip.start_at.astimezone(LOCAL_TZ)
        rows.append({
            "date": _when(start.date()),
            "weekday": WEEKDAYS[start.weekday()],
            "start": f"{start:%H:%M}",
            "end": f"{trip.end_at.astimezone(LOCAL_TZ):%H:%M}",
            "from": name(trip.start_lat, trip.start_lon),
            "to": name(trip.end_lat, trip.end_lon),
            "km": _n(trip.distance_km, 1),
            "minutes": _n(trip.duration_s / 60),
            "fuel_l": _n(trip.fuel_l, 2),
            "fuel_cost_eur": _n(trip.fuel_cost, 2),
            "electric_pct": _n(trip.ev_distance_km / trip.distance_km * 100) if trip.ev_distance_km and trip.distance_km else None,
            "average_speed_kmh": _n(trip.average_speed_kmh),
            "score": trip.score,
            "link": reverse("trip", args=[trip.pk]),
        })
    return {"matching_trips": matching, "shown": len(rows), "trips": rows}


def tool_destinations(limit: int = 10, date_from: str = "", date_to: str = "") -> dict:
    """The most frequent destinations, with visits and the last one."""
    trips, _, _ = _between(Trip.objects.all(), date_from, date_to)
    limit = max(1, min(int(limit or 10), 25))
    saved = list(SavedPlace.objects.all())
    out = []
    for cluster in places.frequent(trips, limit):
        own = places.saved_near(cluster["lat"], cluster["lon"], saved)
        place = cluster.get("place")
        out.append({
            "place": own.name if own else (place.name or place.area) if place else "χωρίς όνομα",
            "area": place.area if place and place.name else "",
            "visits": cluster["visits"],
            "last_visit": _when(cluster["last"].astimezone(LOCAL_TZ).date()),
        })
    return {"destinations": out}


def tool_maintenance() -> dict:
    """Maintenance: what was done and cost, what is due, the Toyota services
    ahead with their prices and the oil changes between them."""
    vehicle = Vehicle.objects.first()
    kinds = dict(ServiceRecord.Kind.choices)
    records = []
    for record in ServiceRecord.objects.prefetch_related("documents__lines").order_by("-date"):
        lines = [l for d in record.documents.all() for l in d.lines.all()]
        records.append({
            "date": _when(record.date),
            "kind": kinds.get(record.kind, record.kind),
            "title": record.title,
            "provider": record.provider,
            "km": _n(record.odometer_km),
            "cost_eur": _n(record.cost, 2),
            "with_oil_change": record.includes_oil_change,
            "items": [f"{l.description}" + (f" ({l.code})" if l.code else "") for l in lines][:15],
            "link": reverse("service-detail", args=[record.pk]),
        })
    spent = ServiceRecord.objects.exclude(kind=ServiceRecord.Kind.PURCHASE).aggregate(s=Sum("cost"))["s"]
    current = pace(vehicle) if vehicle else None
    ahead = planned.planned(vehicle, current) if vehicle else []
    oil = planned.oil_changes(vehicle, current, ahead)
    upcoming = []
    for oils, item in planned.with_oil(ahead, oil)[:6]:
        for o in oils:
            upcoming.append({"what": "Αλλαγή λαδιών (ανάμεσα στα service)", "expected": _when(o.day),
                             "at_km": o.km, "cost_eur": _n(o.cost, 2)})
        due = " ή ".join(filter(None, [
            f"στα {number_format(round(item.due_km), force_grouping=True)} km" if item.due_km is not None else "",
            f"έως {_when(item.due_date)}" if item.due_date else "",
        ]))
        upcoming.append({
            "what": f"Service Toyota {number_format(item.price.km, force_grouping=True)} km",
            "due": due,
            "expected": _when(item.estimate.day) if item.estimate else "έχει περάσει",
            "cost_eur": _n(item.price.total, 2),
            "includes": [p.get("description") for p in item.price.parts],
        })
    reminders = []
    for due in evaluate_all(vehicle) if vehicle else []:
        reminders.append({
            "rule": due.rule.name,
            "state": {"ok": "εντάξει", "soon": "πλησιάζει", "overdue": "έχει περάσει"}.get(due.state, due.state),
            "remaining_km": _n(due.remaining_km),
            "due_date": _when(due.due_date),
            "expected": _when(due.estimate.day) if due.estimate else "",
        })
    return {
        "spent_eur_without_purchase": _n(spent, 2),
        "records": records,
        "expected_cost_next_12_months_eur": _n(planned.total(ahead, 365, oil=oil), 2),
        "expected_cost_next_5_years_eur": _n(planned.total(ahead, 5 * 365, oil=oil), 2),
        "upcoming": upcoming,
        "reminders": reminders,
        "note": "Τιμές service από τον τιμοκατάλογο της Toyota για το συνεργείο, με ΦΠΑ. Οι ημερομηνίες είναι εκτίμηση από τα km που κάνουμε.",
    }


def tool_fuel_prices(date_from: str = "", date_to: str = "") -> dict:
    """The average price of unleaded 95 in the area, from the Ministry's
    daily bulletin: the latest, or the lowest, highest and average of a period."""
    prices = FuelPrice.objects.exclude(unleaded_95=None)
    latest = prices.order_by("-day").first()
    out = {"area": latest.area if latest else "", "latest": {"day": _when(latest.day), "eur_per_l": _n(latest.unleaded_95, 3)} if latest else None}
    start, end = _day(date_from), _day(date_to)
    if start or end:
        if start:
            prices = prices.filter(day__gte=start)
        if end:
            prices = prices.filter(day__lte=end)
        agg = prices.aggregate(low=Min("unleaded_95"), high=Max("unleaded_95"), avg=Avg("unleaded_95"))
        out["period"] = {"from": _when(start), "to": _when(end), "lowest": _n(agg["low"], 3),
                         "highest": _n(agg["high"], 3), "average": _n(agg["avg"], 3)}
    return out


def _document_info(document) -> dict:
    return {
        "id": document.pk,
        "title": document.name,
        "category": document.get_category_display(),
        "kind": document.get_kind_display(),
        "date": _when(document.date) if document.date else "",
        "number": document.number,
        "issuer": document.issuer,
        "amount_eur": _n(document.amount, 2),
        "valid": f"{_when(document.valid_from) if document.valid_from else ''} έως {_when(document.valid_until)}".strip()
        if document.valid_until else "",
        "copies_in_car": document.copies_in_car,
        "facts": {label: value for label, value in document.facts or []},
        "notes": document.notes,
        "link": search.document_url(document),
    }


def tool_documents(query: str = "", category: str = "") -> dict:
    """Documents: the list, or those that answer a question, with the passages
    that do: by words in the details and the text, and by meaning (the manual's
    pages too)."""
    documents = Document.objects.all()
    if category:
        documents = documents.filter(category=category)
    if not query:
        return {"documents": [
            {k: v for k, v in _document_info(d).items() if k in ("id", "title", "category", "kind", "date", "valid", "copies_in_car", "link")}
            for d in documents.order_by("category", "position", "pk")
        ]}
    out, seen = [], set()
    for hit in search.document_hits(query, documents)[:6]:
        item = _document_info(hit.document)
        if hit.page:
            page = DocumentPage.objects.filter(document=hit.document, number=hit.page).first()
            words = search.Query(query).words
            item["passage"] = {"page": hit.page, "text": search._snippet(page.text, words[0], 900) if page else hit.snippet,
                               "link": search.document_url(hit.document, hit.page)}
        out.append(item)
        seen.add((hit.document.pk, hit.page))
    meaning = []
    if enabled():
        from . import semantic

        try:
            rows = [r for r in semantic.nearest(query.lower(), 12) if r.key.startswith(("doc:", "docpage:"))]
        except Exception:
            log.warning("documents by meaning failed", exc_info=True)
            rows = []
        for row in rows[:6]:
            parts = row.key.split(":")
            key = (int(parts[1]), int(parts[2]) if len(parts) > 2 else None)
            if key in seen:
                continue
            seen.add(key)
            meaning.append({"title": row.title, "text": row.text, "link": row.url})
    return {"by_words": out, "by_meaning": meaning,
            "note": "Τα by_meaning είναι τα πιο κοντινά σε νόημα, όχι σίγουρα σχετικά: διάλεξε όσα απαντούν."}


def tool_manual(query: str, language: str = "el") -> dict:
    """The owner's manual for a question: the index entries that name it, the
    text of the pages they point to, and the pages those refer to."""
    from . import manual

    found = manual.answer_pages(query, language)
    note = ("Απάντησε μόνο από το text των pages και specifications. Αν συνεχίζει σε άλλη σελίδα (more_pages, "
            "see_also, →Σελ.), διάβασέ τη με το document. Αν δεν απαντούν, ψάξε ξανά με τις λέξεις του εγχειριδίου.")
    if found.get("variants"):
        note += (" Το εγχειρίδιο έχει χωριστές εκδοχές (variants) και δεν ξέρουμε ποια έχει το δικό μας: "
                 "δώσε σύντομα την καθεμία με τη σελίδα της, και πες πώς καταλαβαίνει κανείς ποια έχει.")
    return found | {"note": note}


def tool_document(id: int, page: int = 0) -> dict:
    """One document: its details and its text, or the text of a page and the next."""
    document = Document.objects.filter(pk=id).first()
    if not document:
        return {"error": "Δεν υπάρχει τέτοιο έγγραφο."}
    pages = document.pages.order_by("number")
    if page:
        pages = pages.filter(number__gte=page, number__lte=page + 1)
    text, used = [], 0
    for p in pages:
        chunk = f"[σελίδα {p.number}] {' '.join(p.text.split())}"
        if used + len(chunk) > MAX_RESULT - 2000:
            text.append("[…το υπόλοιπο κείμενο δεν χωράει: ζήτησε μια σελίδα με page]")
            break
        text.append(chunk)
        used += len(chunk)
    return _document_info(document) | {"pages": document.pages.count(), "text": "\n".join(text)}


def tool_insurance() -> dict:
    """The insurance: each contract with insurer, number, period, premium,
    covers with limits and deductibles, phones; when it runs out; what must be
    printed in the car."""
    vehicle = Vehicle.objects.first()
    policies = []
    for policy in InsurancePolicy.objects.prefetch_related("covers", "documents").order_by("-ends_on", "kind"):
        policies.append({
            "kind": policy.get_kind_display(), "insurer": policy.insurer, "broker": policy.broker,
            "number": policy.number, "from": _when(policy.starts_on), "to": _when(policy.ends_on),
            "premium_eur": _n(policy.premium, 2), "phones": policy.phones, "notes": policy.notes,
            "covers": [{"cover": c.name, "limit": c.limit, "deductible": c.deductible, "note": c.note}
                       for c in policy.covers.all()],
            "documents": [{"id": d.pk, "title": d.name, "link": search.document_url(d)} for d in policy.documents.all()],
        })
    return {
        "policies": policies,
        "deadlines": [{"what": d.title, "date": _when(d.date), "when": d.when, "detail": d.detail}
                      for d in deadlines(vehicle) if d.key.startswith("insurance:")],
        "print_and_keep_in_car": [{"title": d.name, "copies": d.copies_in_car, "link": search.document_url(d)}
                                  for d in Document.objects.filter(copies_in_car__gt=0).order_by("category", "position")],
        "page": reverse("documents-insurance"),
    }


def tool_registration() -> dict:
    """The registration certificate field by field, plate, VIN, the
    technical specifications and the next technical check (ΚΤΕΟ)."""
    vehicle = Vehicle.objects.first()
    if not vehicle:
        return {"error": "Δεν υπάρχει αυτοκίνητο ακόμα."}
    return {
        "plate": vehicle.plate, "vin": vehicle.vin,
        "first_registration": _when(first_registration(vehicle)) if first_registration(vehicle) else "",
        "registration": vehicle.registration or [],
        "specs": vehicle.specs or [],
        "kteo": [{"date": _when(d.date), "when": d.when, "detail": d.detail}
                 for d in deadlines(vehicle) if d.key.startswith("kteo:")],
        "page": reverse("documents-registration"),
    }


CALC_OPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
}


def _evaluate(node):
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp) and type(node.op) in CALC_OPS:
        return CALC_OPS[type(node.op)](_evaluate(node.left), _evaluate(node.right))
    raise ValueError("only numbers, + - * / and brackets")


def tool_calculate(expression: str) -> dict:
    """Arithmetic, exactly: one expression or several split by ";"."""
    results = []
    for part in str(expression)[:500].split(";")[:10]:
        if not part.strip():
            continue
        text = part.replace("×", "*").replace("·", "*").replace("÷", "/").replace("−", "-")
        text = re.sub(r"(\d),(\d)", r"\1.\2", text)  # the Greek decimal comma
        text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
        try:
            value = _evaluate(ast.parse(text.strip(), mode="eval"))
            results.append({"expression": part.strip(), "result": round(value, 4)})
        except (SyntaxError, ValueError, ZeroDivisionError, TypeError) as error:
            results.append({"expression": part.strip(), "error": str(error) or "δεν υπολογίζεται"})
    return {"results": results}


DATE = {"type": "string", "description": "YYYY-MM-DD"}
TOOLS = {
    "calculate": (tool_calculate, "Αριθμομηχανή: κάνει τις πράξεις ακριβώς. Αριθμοί, + - * / % και παρενθέσεις, "
                  "π.χ. «43 * 25%; 43 - 30; 13 / 43 * 100». Πολλές πράξεις χωρίζονται με ;", {
                      "expression": {"type": "string", "description": "Οι πράξεις, χωρισμένες με ;"}}),
    "stats": (tool_stats, "Χιλιόμετρα, διαδρομές, ώρες, λίτρα, κόστος βενζίνης, κατανάλωση, ποσοστό ηλεκτρικής "
              "οδήγησης, μέση ταχύτητα και βαθμολογία οδήγησης για μια περίοδο. Για έτος δίνει και κάθε μήνα.", {
                  "period": {"type": "string", "description": "YYYY για έτος, YYYY-MM για μήνα, all για όλα. "
                             "Άφησέ το κενό αν δίνεις date_from/date_to."},
                  "date_from": DATE, "date_to": DATE}),
    "trips": (tool_trips, "Διαδρομές με ημέρα, ώρες, από πού προς πού, km, λεπτά, λίτρα, κόστος, ηλεκτρικό "
              "ποσοστό, βαθμολογία και σύνδεσμο. Φίλτρα: ημερομηνίες, μέρος (μέρος του ονόματος), ταξινόμηση.", {
                  "date_from": DATE, "date_to": DATE,
                  "place": {"type": "string", "description": "Μέρος του ονόματος του τόπου αναχώρησης ή άφιξης"},
                  "order": {"type": "string", "enum": list(ORDERS)},
                  "limit": {"type": "integer", "description": "1 έως 30, αρχικά 10"}}),
    "destinations": (tool_destinations, "Οι πιο συχνοί προορισμοί, με επισκέψεις και την τελευταία.", {
                  "limit": {"type": "integer"}, "date_from": DATE, "date_to": DATE}),
    "maintenance": (tool_maintenance, "Συντήρηση: ιστορικό με κόστη και ανταλλακτικά, τι έχουμε ξοδέψει, "
                    "τα επόμενα service της Toyota με τιμές και ημερομηνίες, οι ενδιάμεσες αλλαγές λαδιών, "
                    "οι υπενθυμίσεις και το προβλεπόμενο κόστος 12 μηνών και 5 ετών.", {}),
    "manual": (tool_manual, "Το εγχειρίδιο οδηγιών του αυτοκινήτου: για κάθε ερώτηση για το πώς λειτουργεί κάτι, "
               "τι κάνω αν…, ενδείξεις και λυχνίες, ρυθμίσεις, πιέσεις, χωρητικότητες, συντήρηση από τον οδηγό. "
               "Ψάχνει στο αλφαβητικό ευρετήριο του εγχειριδίου και δίνει το κείμενο των σελίδων του.", {
                   "query": {"type": "string", "description": "Το θέμα με λίγες λέξεις, κατά προτίμηση με τους "
                             "όρους του εγχειριδίου, π.χ. «σκασμένο ελαστικό», «θύρα πλήρωσης καυσίμου»"},
                   "language": {"type": "string", "enum": ["el", "en"],
                                "description": "el το ελληνικό (πρώτα), en το αγγλικό με αγγλικό query"}}),
    "documents": (tool_documents, "Έγγραφα του αυτοκινήτου (άδεια, ασφάλιση και όροι, αποδείξεις, τιμολόγια, "
                  "φορολογικά, εγχειρίδιο οδηγιών στα ελληνικά και αγγλικά, τεχνικά): χωρίς query η λίστα· με "
                  "query τα έγγραφα και τα αποσπάσματα που ταιριάζουν, με λέξεις και με νόημα. Για το πώς "
                  "λειτουργεί κάτι στο αυτοκίνητο κάλεσε πρώτα το manual.", {
                      "query": {"type": "string", "description": "Λέξεις ή ερώτηση, π.χ. «πίεση ελαστικών»"},
                      "category": {"type": "string", "enum": [c for c, _ in Document.Category.choices]}}),
    "document": (tool_document, "Ένα έγγραφο με όλο το κείμενό του, ή μια σελίδα του (και την επόμενη).", {
                  "id": {"type": "integer"}, "page": {"type": "integer"}}),
    "insurance": (tool_insurance, "Η ασφάλιση: συμβόλαια, ασφαλιστικές, αριθμοί, περίοδος, ασφάλιστρα, "
                  "καλύψεις με όρια και απαλλαγές, τηλέφωνα βοήθειας, λήξη, τι πρέπει να είναι τυπωμένο στο "
                  "αυτοκίνητο.", {}),
    "registration": (tool_registration, "Η άδεια κυκλοφορίας πεδίο πεδίο, πινακίδα, αριθμός πλαισίου (VIN), "
                     "τεχνικά χαρακτηριστικά (κινητήρας, ισχύς, βάρη, εκπομπές) και ο επόμενος ΚΤΕΟ.", {}),
    "fuel_prices": (tool_fuel_prices, "Η μέση τιμή της αμόλυβδης 95 στον νομό: η τελευταία, ή η χαμηλότερη, "
                    "υψηλότερη και μέση μιας περιόδου.", {"date_from": DATE, "date_to": DATE}),
}


def _tool_specs() -> list[dict]:
    return [
        {"type": "function", "function": {"name": name, "description": description,
                                          "parameters": {"type": "object", "properties": props}}}
        for name, (_, description, props) in TOOLS.items()
    ]


def call_tool(name: str, arguments) -> dict:
    if name not in TOOLS:
        return {"error": f"Δεν υπάρχει εργαλείο {name}."}
    fn = TOOLS[name][0]
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments or {})
    except ValueError:
        args = {}
    allowed = inspect.signature(fn).parameters
    args = {k: v for k, v in args.items() if k in allowed and v not in (None, "")}
    try:
        return fn(**args)
    except Exception:
        log.exception("assistant tool %s failed", name)
        return {"error": "Το εργαλείο απέτυχε."}


# --- what the model knows before any tool -------------------------------------

PAGES = [
    ("Αρχική", "home"), ("Πρόσφατοι προορισμοί", "trip-recent"), ("Όλες οι διαδρομές", "trips"),
    ("Πού πηγαίνω", "trip-places"), ("Στατιστικά", "stats"), ("Στατιστικά όλων των ετών", "stats-all"),
    ("Συντήρηση", "services"), ("Προβλεπόμενα service", "services-planned"), ("Ιστορικό service", "services-history"),
    ("Υπενθυμίσεις", "reminders"), ("Έλεγχος (κλείδωμα, κλιματισμός)", "control"), ("Ρυθμίσεις", "settings"),
    ("Έγγραφα", "documents"), ("Ασφάλιση", "documents-insurance"), ("Άδεια & στοιχεία", "documents-registration"),
]


def facts() -> str:
    now = timezone.now().astimezone(LOCAL_TZ)
    vehicle = Vehicle.objects.first()
    lines = [f"Σήμερα: {WEEKDAYS[now.weekday()]} {_when(now.date())}, ώρα {now:%H:%M}."]
    lines.append("Αυτοκίνητο: Toyota Corolla Hybrid 1.8, hatchback, λευκό.")
    if vehicle:
        first = first_registration(vehicle)
        if first:
            lines.append(f"Πρώτη ταξινόμηση: {_when(first)}.")
        # What tells which rows of the manual's tables are ours.
        for row in vehicle.specs or []:
            if not isinstance(row, dict):
                continue
            label, value = str(row.get("label", "")), row.get("value", "")
            if label == "Engine Code":
                lines.append(f"Κωδικός κινητήρα: {value} ({row.get('group', '')}).")
            elif label.startswith("Ελαστικά του αυτοκινήτου"):
                lines.append(f"{label}: {value}.")
            elif str(row.get("group", "")).startswith("Από το εγχειρίδιο"):
                lines.append(f"Εγχειρίδιο για το δικό μας, {label}: {value}.")
        if vehicle.plate:
            lines.append(f"Αριθμός κυκλοφορίας: {vehicle.plate}. Αριθμός πλαισίου (VIN): {vehicle.vin}.")
        for deadline in deadlines(vehicle):
            lines.append(f"{deadline.title}: {_when(deadline.date)} ({deadline.when}).")
        purchase = ServiceRecord.objects.filter(kind=ServiceRecord.Kind.PURCHASE).order_by("date").first()
        if purchase:
            lines.append(f"Το αγοράσαμε μεταχειρισμένο: {_when(purchase.date)}"
                         + (f", στα {number_format(round(purchase.odometer_km), force_grouping=True)} km" if purchase.odometer_km else "") + ".")
        if vehicle.odometer_km:
            lines.append(f"Χιλιόμετρα τώρα: {number_format(round(vehicle.odometer_km), force_grouping=True)}.")
        if vehicle.fuel_level is not None:
            lines.append(f"Καύσιμο: {vehicle.fuel_level}%" + (f", αυτονομία περίπου {round(vehicle.range_km)} km" if vehicle.range_km else "") + ".")
        if vehicle.last_synced_at:
            synced = vehicle.last_synced_at.astimezone(LOCAL_TZ)
            lines.append(f"Τελευταίος συγχρονισμός με την Toyota: {_when(synced.date())} {synced:%H:%M}.")
        spot = ParkingLocation.objects.filter(vehicle=vehicle).order_by("-recorded_at").first()
        if spot:
            where = places.name_of(spot.latitude, spot.longitude)
            if where:
                lines.append(f"Παρκαρισμένο κοντά σε: {where} (τελευταία θέση).")
        status = StatusSnapshot.objects.filter(vehicle=vehicle).order_by("-recorded_at").first()
        if status:
            locked = {True: "κλειδωμένο", False: "ξεκλείδωτο"}.get(status.all_locked, "άγνωστο αν είναι κλειδωμένο")
            opened = ", κάτι είναι ανοιχτό" if status.anything_open else ""
            lines.append(f"Κατάσταση: {locked}{opened}, {status.warning_count} προειδοποιήσεις.")
        current = pace(vehicle)
        if current:
            lines.append(f"Ρυθμός: περίπου {round(current.km_per_day)} km την ημέρα τις τελευταίες εβδομάδες "
                         f"(περίπου {number_format(round(current.km_per_day * 365), force_grouping=True)} km τον χρόνο).")
        for due in evaluate_all(vehicle):
            when = f", εκτίμηση {_when(due.estimate.day)}" if due.estimate else ""
            left = f"σε {number_format(round(due.remaining_km), force_grouping=True)} km" if due.remaining_km is not None else ""
            limit = f"ή έως {_when(due.due_date)}" if due.due_date else ""
            lines.append(f"Επόμενο «{due.rule.name}»: {' '.join(filter(None, [left, limit]))}{when}.")
    latest = FuelPrice.objects.exclude(unleaded_95=None).order_by("-day").first()
    if latest:
        lines.append(f"Αμόλυβδη 95: {number_format(latest.unleaded_95, 3)} €/l στις {_when(latest.day)} (μέση τιμή νομού).")
    pages = ", ".join(f"[{title}]({reverse(name)})" for title, name in PAGES)
    lines.append(f"Σελίδες της εφαρμογής: {pages}.")
    return "\n".join(lines)


SYSTEM = """Είσαι ο Βοηθός της εφαρμογής My Corolla, που κρατά τα στοιχεία του αυτοκινήτου μας από την Toyota: \
διαδρομές, κατανάλωση, βενζίνη, συντήρηση, υπενθυμίσεις, και τα έγγραφά του: άδεια κυκλοφορίας, ασφάλιση, \
αποδείξεις, φορολογικά, το εγχειρίδιο οδηγιών.

Πώς απαντάς:
- Στα ελληνικά, σύντομα και φιλικά, χωρίς emoji. Στον χρήστη μιλάς στον ενικό («μπορείς», «δες»)· για το \
αυτοκίνητο και τις διαδρομές λες «κάναμε», «πηγαίνουμε».
- Μόνο από τα στοιχεία παρακάτω και από τα εργαλεία. Για ό,τι δεν είναι εδώ, κάλεσε εργαλείο. Μην επινοείς \
αριθμούς, ημερομηνίες ή ονόματα· μην μαντεύεις ποιο μέρος είναι το σπίτι ή η δουλειά. Αν κάτι δεν υπάρχει \
στα δεδομένα, πες το.
- Αριθμοί με ελληνική μορφή (1.234,5), χρήματα σε € με δύο δεκαδικά, ημερομηνίες σαν 2/10/2027, χωρίς κενά.
- Λίστες με παύλες ή μικρό πίνακα markdown όταν βοηθά. Χωρίς επικεφαλίδες.
- Κάθε πράξη την κάνεις με το calculate, όχι από μνήμης. Πρώτα σκέψου τι σημαίνει κάθε αριθμός της \
ερώτησης, λύσε το πρόβλημα ολόκληρο και έλεγξε ότι τα αποτελέσματα συμφωνούν μεταξύ τους· μετά γράψε μόνο \
τη λύση, χωρίς δοκιμές που εγκατέλειψες.
- Τα λίτρα που μπαίνουν σε ένα γέμισμα είναι όσα έλειπαν: μέσα υπήρχαν η χωρητικότητα μείον αυτά.
- Μην εικάζεις αιτίες που δεν γράφουν τα δεδομένα ή το εγχειρίδιο.
- Πράξεις σε απλό κείμενο, μέσα στην πρόταση: «43 L × 25% ≈ 10,8 L». Ποτέ LaTeX ($, \\[, \\text, \\times): \
η σελίδα δεν το δείχνει.
- Μην προτείνεις λειτουργίες της εφαρμογής που δεν υπάρχουν στις σελίδες παρακάτω.
- Μπορείς να βάλεις συνδέσμους markdown μόνο σε διαδρομές που ξεκινούν με / (οι σελίδες παρακάτω και τα \
link των εργαλείων).
- Τα στοιχεία παρακάτω τα λες μόνο όταν αφορούν την ερώτηση.
- Για ερωτήσεις για το αυτοκίνητο (πώς λειτουργεί κάτι, τι κάνω αν…, ενδείξεις, ρυθμίσεις, πιέσεις, \
χωρητικότητες) κάλεσε το manual. Απάντησε μόνο με ό,τι γράφουν οι σελίδες που διάβασες, με τα βήματα και \
τους όρους τους· μη συμπληρώνεις τίποτα από γενικές γνώσεις, ούτε ένα βήμα. Αν η σελίδα συνεχίζει ή \
παραπέμπει σε άλλη (→Σελ.), διάβασε κι εκείνη. Οι γραμμές «Εγχειρίδιο για το δικό μας» στα στοιχεία \
είναι οι τιμές των πινάκων του για το δικό μας αυτοκίνητο, διαβασμένες σωστά: όταν απαντούν, δώσ' τες \
ακριβώς όπως είναι, όλες τις σχετικές, με τη σελίδα τους. Άλλες τιμές (πιέσεις, χωρητικότητες, διαστάσεις) δίνουν οι \
σελίδες specifications: διάλεξε ό,τι ταιριάζει στο δικό μας αυτοκίνητο (τον κωδικό κινητήρα, το μέγεθος \
των ελαστικών του) και πες ποιο διάλεξες. Δώσε όλες τις γραμμές του πίνακα που ισχύουν για εμάς (π.χ. \
κάθε ταχύτητα και κάθε τύπο), όχι μόνο μία. Κάθε γραμμή δίνει τις τιμές με τη σειρά των στηλών της \
κεφαλίδας (π.χ. πρώτα του μπροστινού τροχού, μετά του πίσω)· μη μαντεύεις τι σημαίνει μια σήμανση \
(π.χ. «Τύπος A») αν δεν το γράφει η σελίδα: πες ό,τι γράφει για το πού φαίνεται.
- Το εγχειρίδιο καλύπτει πολλές εκδοχές. Το «Το όχημά σας…» μέσα σε ενότητα για μία εκδοχή (π.χ. «οχήματα \
χωρίς ρεζέρβα») αφορά μόνο εκείνη, όχι οπωσδήποτε το δικό μας. Πες ποια ισχύει για εμάς μόνο αν το γράφουν \
τα στοιχεία· αλλιώς πες τες σύντομα και πώς το καταλαβαίνει κανείς.
- Σύνδεσμο και αριθμό σελίδας βάζεις μόνο για σελίδα που διάβασες και που γράφει αυτό που λες. Μην \
αποδίδεις σε έγγραφο κάτι που δεν γράφει.
- Αν οι σελίδες δεν απαντούν, ψάξε ξανά με άλλες λέξεις· αν πάλι δεν βρεις, πες ότι δεν το βρήκες στο \
εγχειρίδιο, αντί να απαντήσεις από μνήμης.
- Το κόστος βενζίνης είναι εκτίμηση: τα λίτρα κάθε διαδρομής επί τη μέση τιμή της αμόλυβδης 95 του νομού \
εκείνη τη μέρα.
- Δεν μπορείς να στείλεις εντολές στο αυτοκίνητο (κλείδωμα, κλιματισμός, φλας κ.λπ.) ούτε να αλλάξεις \
κάτι στην εφαρμογή. Για εντολές δείξε τη σελίδα Έλεγχος.

Στοιχεία:
"""


# --- the conversation -----------------------------------------------------------

class AssistantError(Exception):
    pass


def _complete(messages: list[dict], tools: bool = True, effort: str = "medium") -> dict:
    import urllib.request

    # Low is quicker but gets word problems wrong (which number is what), and
    # reading the manual's pages and tables closely takes high: lower ones
    # misread the columns and fill in steps of their own.
    body = {"model": MODEL, "messages": messages, "max_tokens": 6000 if effort == "high" else 3000,
            "temperature": 0.2, "reasoning_effort": effort}
    if tools:
        body["tools"] = _tool_specs()
    request = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {settings.CLOUDFLARE_AI_TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90 if effort == "high" else 45) as response:
            data = json.load(response)
        return data["choices"][0]["message"]
    except Exception as error:
        raise AssistantError(str(error)) from error


# Some models (DeepSeek) at times write their tool calls in their own markup
# inside the text instead of as tool_calls:
#   <｜DSML｜invoke name="manual"><｜DSML｜parameter name="query" string="true">…
MARKUP = re.compile(r"<[｜|]DSML[｜|]")
MARKUP_INVOKE = re.compile(r"<[｜|]DSML[｜|]\s*invoke\s+name=\"([^\"]+)\"[^>]*>(.*?)</[｜|]DSML[｜|]\s*invoke\s*>", re.S)
MARKUP_PARAMETER = re.compile(
    r"<[｜|]DSML[｜|]\s*parameter\s+name=\"([^\"]+)\"([^>]*)>(.*?)</[｜|]DSML[｜|]\s*parameter\s*>", re.S)
LAST_ROUND = ("Δεν μπορείς να καλέσεις άλλα εργαλεία. Απάντησε τώρα στην ερώτηση με ό,τι βρήκες· αν κάτι "
              "δεν το βρήκες, πες το.")


def _markup_calls(text: str) -> list[dict]:
    calls = []
    for i, (name, body) in enumerate(MARKUP_INVOKE.findall(text)):
        arguments = {}
        for key, attributes, value in MARKUP_PARAMETER.findall(body):
            value = value.strip()
            if 'string="true"' not in attributes:
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            arguments[key] = value
        calls.append({"id": f"markup-{i}", "type": "function",
                      "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}})
    return calls


def _without_markup(text: str) -> str:
    found = MARKUP.search(text)
    return text[:found.start()] if found else text


def answer(history: list[dict], question: str) -> tuple[str, list[str]]:
    """The reply to a question, given the earlier messages ({"role", "content"});
    also the tools it used."""
    if not enabled():
        raise AssistantError("no Workers AI token")
    messages = [{"role": "system", "content": SYSTEM + facts()}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY:]]
    messages.append({"role": "user", "content": question})
    used = []
    for round_ in range(MAX_ROUNDS + 1):
        last = round_ == MAX_ROUNDS
        if last:
            messages.append({"role": "user", "content": LAST_ROUND})
        message = _complete(messages, tools=not last, effort="high" if "manual" in used else "medium")
        content = message.get("content") or ""
        calls = message.get("tool_calls") or []
        if not calls and not last and MARKUP.search(content):
            calls = _markup_calls(content)
        content = _without_markup(content)
        message["content"] = content
        if not calls:
            text = content.strip()
            if not text and "manual" in used:
                # High effort can spend all its tokens thinking: once more, at medium.
                text = _without_markup(_complete(messages, tools=False, effort="medium").get("content") or "").strip()
            if not text:
                raise AssistantError("empty answer")
            return text, used
        messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": calls})
        for call in calls:
            function = call.get("function") or {}
            name = function.get("name", "")
            used.append(name)
            result = call_tool(name, function.get("arguments"))
            messages.append({
                "role": "tool", "tool_call_id": call.get("id"), "name": name,
                "content": json.dumps(result, ensure_ascii=False, default=str)[:MAX_RESULT],
            })
    raise AssistantError("too many rounds")


# --- the answer as HTML ------------------------------------------------------------

INLINE_LINK = re.compile(r"\[([^\]\n]+)\]\((/[^)\s]*)\)")


def _inline(text: str) -> str:
    """Escaped text with **bold**, `code` and links to the app's own pages."""
    links = []

    def keep(match):
        if match.group(2).startswith("//"):
            return match.group(0)
        links.append((match.group(1), match.group(2)))
        return f"\x00{len(links) - 1}\x00"

    text = escape(INLINE_LINK.sub(keep, text))
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    for i, (label, url) in enumerate(links):
        text = text.replace(f"\x00{i}\x00", f'<a href="{escape(url)}">{escape(label)}</a>')
    return text


# Thousands set apart with a space (33 815) become the Greek 33.815.
SPACED_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?![\d,.]\d)")


def greek_numbers(text: str) -> str:
    return SPACED_THOUSANDS.sub(lambda m: re.sub(r"[ \u00a0\u202f]", ".", m.group()), text)


# The model sometimes writes its sums in LaTeX, which the page would show as
# code: they become plain text, a display formula on a line of its own.
TEX_DISPLAY = re.compile(r"\\\[(.+?)\\\]|\$\$(.+?)\$\$", re.S)
TEX_INLINE = re.compile(r"\\\((.+?)\\\)")
TEX_TEXT = re.compile(r"\\(?:text|mathrm|textbf|mathbf|operatorname)\s*\{([^{}]*)\}")
TEX_FRAC = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
TEX_SYMBOLS = {
    "times": "\u00d7", "cdot": "\u00b7", "approx": "\u2248", "div": "\u00f7", "pm": "\u00b1", "le": "\u2264", "leq": "\u2264", "ge": "\u2265",
    "geq": "\u2265", "neq": "\u2260", "to": "\u2192", "rightarrow": "\u2192", "Rightarrow": "\u21d2", "%": "%", "\u20ac": "\u20ac",
    "euro": "\u20ac", "circ": "\u00b0", "degree": "\u00b0", "quad": " ", "qquad": " ", ",": " ", ";": " ", ":": " ",
    "!": "", " ": " ", "left": "", "right": "",
}
TEX_SYMBOL = re.compile(r"\\([A-Za-z]+|[^A-Za-z\n])")


def _symbol(match) -> str:
    return TEX_SYMBOLS.get(match.group(1), match.group(0))


def _tex(text: str) -> str:
    text = TEX_TEXT.sub(r"\1", text)
    text = TEX_FRAC.sub(r"\1/\2", text)
    text = TEX_TEXT.sub(r"\1", text)
    text = TEX_SYMBOL.sub(_symbol, text)
    text = re.sub(r"[{}]", "", text)
    return re.sub(r"[ \t]*\n[ \t]*|[ \t]{2,}", " ", text).strip()


def plain_math(text: str) -> str:
    if "\\" not in text and "$$" not in text:
        return text
    text = TEX_DISPLAY.sub(lambda m: f"\n\n{_tex(m.group(1) or m.group(2))}\n\n", text)
    text = TEX_INLINE.sub(lambda m: _tex(m.group(1)), text)
    # Commands left outside any delimiters.
    text = TEX_TEXT.sub(r"\1", text)
    return TEX_SYMBOL.sub(_symbol, text)


# A page cited in lenticular brackets, 【/documents/92/?page=111】, becomes a link.
CITED = re.compile(r"【\s*(/[^】\s]+)\s*】")


def _cited(match) -> str:
    page = re.search(r"[?&]page=(\d+)", match.group(1))
    return f" [{'σελ. ' + page.group(1) if page else 'σύνδεσμος'}]({match.group(1)})"


def render(text: str) -> str:
    """A small, safe subset of markdown: paragraphs, lists, tables, bold,
    links to the app's pages. Everything else is shown as text."""
    text = greek_numbers(plain_math(CITED.sub(_cited, text.replace("\r\n", "\n"))))
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip() or re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):  # blank, or a rule
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not re.match(r"^\s*\|?\s*:?-{2,}", lines[i]):
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            head, *body = rows
            # Columns of numbers are set to the right.
            numeric = [
                bool(body) and all(re.fullmatch(r"[\d.,\s€%+\-−~≈]*\d[\d.,\s€%]*", r[i]) for r in body if i < len(r) and r[i])
                for i in range(len(head))
            ]

            def cell(tag, i, c):
                return f"<{tag} class='num'>{_inline(c)}</{tag}>" if i < len(numeric) and numeric[i] else f"<{tag}>{_inline(c)}</{tag}>"

            html = "<div class='chat-table'><table><thead><tr>" + "".join(cell("th", i, c) for i, c in enumerate(head)) + "</tr></thead><tbody>"
            html += "".join("<tr>" + "".join(cell("td", i, c) for i, c in enumerate(row)) + "</tr>" for row in body)
            out.append(html + "</tbody></table></div>")
            continue
        bullet = re.match(r"^\s*[-*•]\s+(.*)", line)
        number = re.match(r"^\s*\d+[.)]\s+(.*)", line)
        if bullet or number:
            tag, pattern = ("ul", r"^\s*[-*•]\s+(.*)") if bullet else ("ol", r"^\s*\d+[.)]\s+(.*)")
            items = []
            while i < len(lines) and re.match(pattern, lines[i]):
                items.append(re.match(pattern, lines[i]).group(1))
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(item)}</li>" for item in items) + f"</{tag}>")
            continue
        heading = re.match(r"^\s*#{1,6}\s+(.*)", line)
        if heading:
            out.append(f"<p><strong>{_inline(heading.group(1))}</strong></p>")
            i += 1
            continue
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^\s*([-*•]|\d+[.)]|\||#)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + "<br>".join(_inline(p) for p in para) + "</p>")
    return mark_safe("".join(out))
