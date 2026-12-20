"""Stores what Toyota returned (client.fetch_all, or a backup file).

Plain Django, no network, so it runs (and is testable) outside the Worker.
Everything is idempotent: running it twice on the same data adds nothing.
Records the user may edit (services) are created once and never overwritten.
"""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.utils.dateparse import parse_date, parse_datetime

from .models import (
    ParkingLocation,
    ServiceRecord,
    StatusSnapshot,
    TelemetrySnapshot,
    ToyotaNotification,
    Trip,
    Vehicle,
)

LOCAL_TZ = ZoneInfo("Europe/Athens")
IN_CHUNK = 90  # D1 takes at most 100 parameters per query

# Toyota's service categories, as seen on this car.
TOYOTA_SERVICE_KINDS = {
    "MNT": ServiceRecord.Kind.SERVICE,  # scheduled maintenance
    "HSC": ServiceRecord.Kind.CHECK,  # health / safety check
    "VDE": ServiceRecord.Kind.DELIVERY,  # delivery of the new car
}


def _payload(endpoints, name):
    return ((endpoints or {}).get(name) or {}).get("payload")


def _value(measure):
    return (measure or {}).get("value")


def _dt(text):
    return parse_datetime(text) if text else None


def store_vehicle(vin: str, info: dict | None) -> Vehicle:
    info = info or {}
    first_use = info.get("date_of_first_use")
    vehicle, _ = Vehicle.objects.get_or_create(vin=vin)
    vehicle.model_name = info.get("car_line_name") or vehicle.model_name
    vehicle.model_year = str(info.get("car_model_year") or vehicle.model_year or "")
    vehicle.first_use = parse_date(first_use) if first_use else vehicle.first_use
    vehicle.save()
    return vehicle


def store_telemetry(vehicle, payload) -> bool:
    recorded_at = _dt((payload or {}).get("timestamp"))
    if not recorded_at:
        return False
    snapshot, created = TelemetrySnapshot.objects.get_or_create(
        vehicle=vehicle,
        recorded_at=recorded_at,
        defaults={
            "odometer_km": _value(payload.get("odometer")),
            "fuel_level": payload.get("fuel_level"),
            "range_km": _value(payload.get("distance_to_empty")),
        },
    )
    latest = vehicle.telemetry.first()
    if latest:
        vehicle.odometer_km = latest.odometer_km
        vehicle.fuel_level = latest.fuel_level
        vehicle.range_km = latest.range_km
        vehicle.save(update_fields=["odometer_km", "fuel_level", "range_km"])
    return created


def store_status(vehicle, payload, health, lights=None) -> bool:
    recorded_at = _dt((payload or {}).get("last_update_timestamp"))
    if not recorded_at:
        return False
    doors = payload.get("doors") or {}
    windows = payload.get("windows") or {}
    locks = [
        (d.get("lock_status") or {}).get("status")
        for d in doors.values()
        if d and d.get("lock_status")
    ]
    open_states = [(d.get("open_status") or {}).get("status") for d in doors.values() if d]
    open_states += [w.get("status") for w in windows.values() if w]
    _, created = StatusSnapshot.objects.get_or_create(
        vehicle=vehicle,
        recorded_at=recorded_at,
        defaults={
            "overall_status": payload.get("overall_status") or "",
            "warning_count": payload.get("overall_warning_counts") or 0,
            "all_locked": all(s == "locked" for s in locks) if locks else None,
            "anything_open": any(s not in (None, "close") for s in open_states),
            "warnings": (health or {}).get("warning") or [],
            "doors": doors,
            "windows": windows,
            "lights": lights if lights is not None else payload.get("lights") or {},
        },
    )
    return created


def store_location(vehicle, payload) -> bool:
    place = (payload or {}).get("vehicle_location") or {}
    recorded_at = _dt(payload.get("last_timestamp")) if payload else None
    if not recorded_at or place.get("latitude") is None:
        return False
    _, created = ParkingLocation.objects.get_or_create(
        vehicle=vehicle,
        recorded_at=recorded_at,
        defaults={"latitude": place["latitude"], "longitude": place["longitude"]},
    )
    return created


def store_services(vehicle, payload) -> int:
    created = 0
    for record in (payload or {}).get("service_histories") or []:
        toyota_id = record.get("service_history_id")
        if not toyota_id or not record.get("service_date"):
            continue
        category = record.get("service_category") or ""
        kind = TOYOTA_SERVICE_KINDS.get(category, ServiceRecord.Kind.OTHER)
        dealer = record.get("servicing_dealer") or {}
        _, was_created = ServiceRecord.objects.get_or_create(
            toyota_id=str(toyota_id),
            defaults={
                "vehicle": vehicle,
                "date": parse_date(record["service_date"]),
                "odometer_km": record.get("mileage"),
                "kind": kind,
                # Assumption until the user edits it: a Toyota maintenance
                # service includes the oil change.
                "includes_oil_change": kind == ServiceRecord.Kind.SERVICE,
                "provider": (dealer.get("name") if isinstance(dealer, dict) else "") or "",
                "notes": record.get("notes") or "",
                "source": ServiceRecord.Source.TOYOTA,
                "toyota_category": category,
            },
        )
        created += was_created
    return created


def store_notifications(vehicle, payload) -> int:
    created = 0
    for group in payload or []:
        for item in group.get("notifications") or []:
            if not item.get("message_id"):
                continue
            notification, was_created = ToyotaNotification.objects.get_or_create(
                toyota_id=item["message_id"],
                defaults={
                    "vehicle": vehicle,
                    "date": _dt(item.get("notification_date")),
                    "category": item.get("display_category") or item.get("category") or "",
                    "type": item.get("type") or "",
                    "message": item.get("message") or "",
                    "is_read": bool(item.get("is_read")),
                },
            )
            if not was_created and notification.is_read != bool(item.get("is_read")):
                notification.is_read = bool(item.get("is_read"))
                notification.save(update_fields=["is_read"])
            created += was_created
    return created


def _trip(vehicle, raw) -> Trip | None:
    summary = raw.get("summary") or {}
    start, end = _dt(summary.get("startTs")), _dt(summary.get("endTs"))
    if not raw.get("id") or not start or not end:
        return None
    scores = raw.get("scores") or {}
    hdc = raw.get("hdc") or {}
    local_start = start.astimezone(LOCAL_TZ)
    fuel_ml = summary.get("fuelConsumption")
    ev_m = hdc.get("evDistance")
    return Trip(
        vehicle=vehicle,
        toyota_id=str(raw["id"]),
        start_at=start,
        end_at=end,
        year=local_start.year,
        month=local_start.month,
        distance_km=(summary.get("length") or 0) / 1000,
        duration_s=summary.get("duration") or 0,
        average_speed_kmh=summary.get("averageSpeed"),
        fuel_l=fuel_ml / 1000 if fuel_ml is not None else None,
        ev_distance_km=ev_m / 1000 if ev_m is not None else None,
        ev_duration_s=hdc.get("evTime"),
        score=scores.get("global"),
        score_acceleration=scores.get("acceleration"),
        score_braking=scores.get("braking"),
        score_constant_speed=scores.get("constantSpeed"),
        start_lat=summary.get("startLat"),
        start_lon=summary.get("startLon"),
        end_lat=summary.get("endLat"),
        end_lon=summary.get("endLon"),
        raw=raw,
    )


def store_trips(vehicle, raw_trips) -> int:
    trips = {}
    for raw in raw_trips or []:
        trip = _trip(vehicle, raw)
        if trip:
            trips[trip.toyota_id] = trip
    ids = list(trips)
    existing = set()
    for i in range(0, len(ids), IN_CHUNK):
        existing.update(
            Trip.objects.filter(toyota_id__in=ids[i : i + IN_CHUNK]).values_list(
                "toyota_id", flat=True
            )
        )
    new = [trip for toyota_id, trip in trips.items() if toyota_id not in existing]
    Trip.objects.bulk_create(new)
    return len(new)


def store_climate(vehicle, settings, status):
    vehicle.climate_settings = settings or vehicle.climate_settings or {}
    vehicle.climate_status = status or vehicle.climate_status or {}
    vehicle.save(update_fields=["climate_settings", "climate_status"])


def store_car(car: dict) -> dict:
    endpoints = car.get("endpoints") or {}
    vehicle = store_vehicle(car["vin"], car.get("info"))
    store_climate(
        vehicle, _payload(endpoints, "climate_settings"), _payload(endpoints, "climate_status")
    )
    return {
        "vehicle": vehicle.pk,
        "telemetry": store_telemetry(vehicle, _payload(endpoints, "telemetry")),
        "status": store_status(
            vehicle,
            _payload(endpoints, "status"),
            _payload(endpoints, "health_status"),
            lights=car.get("lights"),
        ),
        "location": store_location(vehicle, _payload(endpoints, "location")),
        "services": store_services(vehicle, _payload(endpoints, "service_history")),
        "notifications": store_notifications(vehicle, _payload(endpoints, "notifications")),
        "trips": store_trips(vehicle, car.get("trips")),
    }


def trips_since() -> date | None:
    """Where the next trips request starts: a day before the newest stored
    trip, so a trip Toyota processed late is still picked up."""
    newest = Trip.objects.order_by("-start_at").values_list("start_at", flat=True).first()
    if not newest:
        return None
    return newest.astimezone(LOCAL_TZ).date() - timedelta(days=1)
