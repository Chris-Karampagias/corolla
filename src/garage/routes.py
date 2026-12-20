"""Trip routes on the map: fetched from Toyota once per trip, stored compact."""

import asyncio

from .models import Trip, TripRoute, Vehicle


def compact(route: list[dict]) -> list[list]:
    """[[lat, lon, ev], ...] with 5 decimals (about 1 m); repeated points dropped."""
    points, last = [], None
    for point in route or []:
        lat, lon = point.get("lat"), point.get("lon")
        if lat is None or lon is None:
            continue
        item = [round(lat, 5), round(lon, 5), 1 if point.get("isEv") else 0]
        if item != last:
            points.append(item)
            last = item
    return points


def missing(limit: int) -> list[Trip]:
    return list(Trip.objects.filter(route__isnull=True).order_by("-start_at")[:limit])


def fetch_missing(limit: int, credentials: tuple[str, str]) -> int:
    """Fetches up to `limit` routes not stored yet, newest first."""
    from .toyota.client import fetch_routes

    trips = missing(limit)
    vehicle = Vehicle.objects.first()
    if not trips or not vehicle:
        return 0
    routes = asyncio.run(
        fetch_routes(*credentials, vehicle.vin, [t.toyota_id for t in trips])
    )
    stored = 0
    for trip in trips:
        route = routes.get(trip.toyota_id)
        if route is None:
            continue
        TripRoute.objects.update_or_create(trip=trip, defaults={"points": compact(route)})
        stored += 1
    return stored


def fetch_one(trip: Trip, credentials: tuple[str, str]) -> bool:
    from .toyota.client import fetch_routes

    vehicle = trip.vehicle
    route = asyncio.run(fetch_routes(*credentials, vehicle.vin, [trip.toyota_id])).get(trip.toyota_id)
    if route is None:
        return False
    TripRoute.objects.update_or_create(trip=trip, defaults={"points": compact(route)})
    return True
