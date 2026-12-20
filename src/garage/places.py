"""Where the car goes: frequent destinations and a heat map of the routes.

Destinations are the trips' end points, grouped when closer than RADIUS_M.
Their names come from OpenStreetMap's Nominatim, once per place (cached in
Place), at most one request a second as its usage policy asks.
"""

import json
import math
import time
import urllib.request
from collections import Counter

from django.utils import timezone

from .models import Place, Trip, TripRoute

RADIUS_M = 250
CELL_DEG = 0.003  # the cache key's grid, about 300 m
HEAT_CELL_DEG = 0.0015  # about 150 m
NOMINATIM = (
    "https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=17"
    "&accept-language=el&lat={lat:.5f}&lon={lon:.5f}"
)


def _metres(a_lat, a_lon, b_lat, b_lon):
    x = math.radians(b_lon - a_lon) * math.cos(math.radians((a_lat + b_lat) / 2))
    y = math.radians(b_lat - a_lat)
    return math.hypot(x, y) * 6_371_000


def _key(lat, lon):
    return f"{round(lat / CELL_DEG)}:{round(lon / CELL_DEG)}"


def frequent(trips=None, limit=10) -> list[dict]:
    """The most visited destinations: lat, lon, visits, km, last visit, place."""
    trips = Trip.objects.all() if trips is None else trips
    clusters = []
    rows = trips.exclude(end_lat=None).order_by("end_at").values_list(
        "end_lat", "end_lon", "end_at"
    )
    for lat, lon, end_at in rows:
        best, best_d = None, RADIUS_M
        for cluster in clusters:
            d = _metres(lat, lon, cluster["lat"], cluster["lon"])
            if d < best_d:
                best, best_d = cluster, d
        if best:
            n = best["visits"]
            best["lat"] = (best["lat"] * n + lat) / (n + 1)
            best["lon"] = (best["lon"] * n + lon) / (n + 1)
            best["visits"] = n + 1
            best["last"] = end_at
        else:
            clusters.append({"lat": lat, "lon": lon, "visits": 1, "last": end_at})
    clusters.sort(key=lambda c: (-c["visits"], -c["last"].timestamp()))
    top = clusters[:limit]
    for cluster in top:
        cluster["key"] = _key(cluster["lat"], cluster["lon"])
    names = {p.key: p for p in Place.objects.filter(key__in=[c["key"] for c in top])}
    for cluster in top:
        cluster["place"] = names.get(cluster["key"])
    return top


def heat() -> list[list]:
    """[[lat, lon, count], ...]: route points per ~150 m cell."""
    counts = Counter()
    for points in TripRoute.objects.values_list("points", flat=True).iterator():
        for lat, lon, _ev in points[::2]:
            counts[(round(lat / HEAT_CELL_DEG), round(lon / HEAT_CELL_DEG))] += 1
    if not counts:  # no routes yet: the trips' ends will do
        for lat, lon in Trip.objects.exclude(end_lat=None).values_list("end_lat", "end_lon"):
            counts[(round(lat / HEAT_CELL_DEG), round(lon / HEAT_CELL_DEG))] += 1
    return [
        [round(a * HEAT_CELL_DEG, 5), round(b * HEAT_CELL_DEG, 5), n]
        for (a, b), n in counts.items()
    ]


def _first(address, *keys):
    for key in keys:
        if address.get(key):
            return address[key]
    return ""


def lookup(lat, lon) -> tuple[str, str]:
    request = urllib.request.Request(
        NOMINATIM.format(lat=lat, lon=lon),
        headers={"User-Agent": "corolla-car-app/1.0 (personal use)"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        data = json.load(response)
    address = data.get("address") or {}
    name = data.get("name") or _first(address, "road", "pedestrian", "square")
    area = _first(
        address, "suburb", "neighbourhood", "quarter", "village", "town", "city_district",
        "city", "municipality",
    )
    return name, area


def name_frequent(limit=12) -> int:
    """Looks up the names of the top places that have none yet."""
    named = 0
    for cluster in frequent(limit=limit):
        if cluster["place"] and cluster["place"].looked_up_at:
            continue
        try:
            name, area = lookup(cluster["lat"], cluster["lon"])
        except Exception:  # noqa: BLE001 - a name is a nicety
            continue
        Place.objects.update_or_create(
            key=cluster["key"],
            defaults={
                "latitude": cluster["lat"],
                "longitude": cluster["lon"],
                "name": name[:200],
                "area": area[:200],
                "looked_up_at": timezone.now(),
            },
        )
        named += 1
        time.sleep(1.1)
    return named
