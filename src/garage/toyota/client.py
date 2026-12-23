"""Reads everything Toyota has about the account's cars, through pytoyoda.

Async (pytoyoda is); callers run it with asyncio.run. Returns plain dicts, so
storing them (store.py) needs neither pytoyoda nor the network.
"""

import asyncio
import json
from datetime import date, timedelta

from loguru import logger

# pytoyoda's debug logs print the login request (password) and tokens.
logger.disable("pytoyoda")

TRIPS_PAGE_SIZE = 50  # Toyota's maximum
TRIPS_DEFAULT_DAYS = 90
PAUSE_BETWEEN_PAGES_S = 1  # Toyota answers 429 to bursts


def _dump(model):
    return None if model is None else json.loads(model.model_dump_json())


async def _fetch_trips(vehicle, since: date | None) -> list[dict]:
    """Raw trips (Toyota's own JSON) from `since` until today, all pages."""
    from pytoyoda.const import VEHICLE_TRIPS_ENDPOINT

    controller = vehicle._api.controller
    to_date = date.today()
    from_date = since or to_date - timedelta(days=TRIPS_DEFAULT_DAYS)
    trips, offset = [], 0
    while True:
        endpoint = VEHICLE_TRIPS_ENDPOINT.format(
            from_date=from_date,
            to_date=to_date,
            summary=False,
            limit=TRIPS_PAGE_SIZE,
            offset=offset,
        )
        page = await controller.request_json("GET", endpoint, vin=vehicle.vin)
        payload = page.get("payload") or {}
        trips.extend(payload.get("trips") or [])
        next_offset = ((payload.get("_metadata") or {}).get("pagination") or {}).get(
            "nextOffset"
        )
        if not next_offset or next_offset <= offset:
            return trips
        offset = next_offset
        await asyncio.sleep(PAUSE_BETWEEN_PAGES_S)


async def fetch_all(username: str, password: str, trips_since: date | None) -> list[dict]:
    """One dict per car: vin, info, endpoints (by pytoyoda name), trips."""
    from pytoyoda import MyT

    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    cars = []
    for vehicle in [v for v in await client.get_vehicles() if v]:
        # Endpoints one after the other (pytoyoda does that on purpose).
        await vehicle.update(skip=["trip_history"])
        cars.append(
            {
                "vin": vehicle.vin,
                "info": _dump(vehicle._vehicle_info),
                "endpoints": {
                    name: _dump(data) for name, data in vehicle._endpoint_data.items()
                },
                "trips": await _fetch_trips(vehicle, trips_since),
                "lights": await _lights(vehicle),
            }
        )
    return cars


async def _lights(vehicle) -> dict:
    try:
        return (await _status(vehicle)).get("lights") or {}
    except Exception:  # noqa: BLE001 - the rest of the sync is still good
        return {}


async def _vehicle(client, vin):
    for vehicle in await client.get_vehicles():
        if vehicle and vehicle.vin == vin:
            return vehicle
    raise LookupError("Το αυτοκίνητο δεν βρέθηκε στον λογαριασμό Toyota.")


async def climate(
    username: str,
    password: str,
    vin: str,
    command: str,
    temperature: float | None = None,
    duration: int | None = None,
    heating: dict | None = None,
) -> dict:
    """Starts or stops remote climate. `heating` turns the front defroster and
    rear defogger on or off (the car has both). Returns Toyota's return code
    ("000000" = accepted) and the climate status read right after."""
    from pytoyoda import MyT
    from pytoyoda.models.endpoints.climate import (
        HeatingOptionsModel,
        V2RemoteClimateControlRequestModel,
    )
    from pytoyoda.models.endpoints.common import UnitValueModel

    if command not in ("start", "stop"):
        raise ValueError(command)
    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    vehicle = await _vehicle(client, vin)
    if command == "start":
        request = V2RemoteClimateControlRequestModel(
            command="start",
            duration=duration,
            temperature=UnitValueModel(unit="C", value=temperature),
            heating_options=HeatingOptionsModel(
                front_defroster="on" if (heating or {}).get("front_defroster") else "off",
                rear_defogger="on" if (heating or {}).get("rear_defogger") else "off",
            ),
            save_settings=False,
        )
    else:
        request = V2RemoteClimateControlRequestModel(command="stop")
    response = await vehicle.set_climate(request)
    payload = response.payload
    await asyncio.sleep(2)
    status = await vehicle._api.get_climate_status(vin)
    return {
        "return_code": payload.return_code if payload else None,
        "status": _dump(status.payload) or {},
    }


async def climate_status(username: str, password: str, vin: str) -> dict:
    from pytoyoda import MyT

    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    vehicle = await _vehicle(client, vin)
    status = await vehicle._api.get_climate_status(vin)
    return _dump(status.payload) or {}


PAUSE_BETWEEN_ROUTES_S = 0.6


async def fetch_routes(
    username: str, password: str, vin: str, trip_ids: list[str]
) -> dict[str, list | None]:
    """Each trip's GPS route (Toyota's trip detail). None for a trip whose
    request failed, so it is tried again next time."""
    from pytoyoda import MyT
    from pytoyoda.const import VEHICLE_TRIP_DETAIL_ENDPOINT

    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    vehicle = await _vehicle(client, vin)
    controller = vehicle._api.controller
    routes, failures = {}, 0
    for index, trip_id in enumerate(trip_ids):
        if index:
            await asyncio.sleep(PAUSE_BETWEEN_ROUTES_S)
        try:
            page = await controller.request_json(
                "GET", VEHICLE_TRIP_DETAIL_ENDPOINT.format(trip_id=trip_id), vin=vin
            )
        except Exception:  # noqa: BLE001 - one bad trip should not stop the rest
            routes[trip_id] = None
            failures += 1
            if failures >= 3:  # Toyota is refusing: stop and try later
                break
            continue
        failures = 0
        routes[trip_id] = (page.get("payload") or {}).get("route") or []
    return routes


# Remote commands this car accepts: door and trunk locks, hazard lights and
# buzzer. Toyota's vehicle info also promises a vehicle finder, but its
# European service refuses "find-vehicle" (400, CTP-REMOTE-40006;
# github.com/pytoyoda/pytoyoda/issues/274): the buzzer does that job. The page
# asks for confirmation; the server refuses a POST without it. Toyota's
# "000000" means the command reached the car.
REMOTE_COMMANDS = {
    "lock": "door-lock",
    "unlock": "door-unlock",
    "trunk-lock": "trunk-lock",
    "trunk-unlock": "trunk-unlock",
    "hazard-on": "hazard-on",
    "hazard-off": "hazard-off",
    "buzzer": "buzzer-warning",
}


async def remote_command(username: str, password: str, vin: str, command: str) -> dict:
    """Sends one remote command. Returns Toyota's return code and raw answer."""
    from pytoyoda import MyT
    from pytoyoda.const import VEHICLE_COMMAND_ENDPOINT

    if command not in REMOTE_COMMANDS:
        raise ValueError(command)
    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    vehicle = await _vehicle(client, vin)
    # No automatic retry: a command is sent once.
    answer = await vehicle._api.controller.request_json(
        "POST", VEHICLE_COMMAND_ENDPOINT, vin=vin,
        body={"command": REMOTE_COMMANDS[command]}, retry_transient=False,
    )
    payload = answer.get("payload") or {}
    return {"return_code": payload.get("returnCode"), "answer": answer}


async def _status(vehicle) -> dict:
    """Doors, windows and lights. pytoyoda's model drops the lights, so this
    reads Toyota's JSON and keeps them."""
    from pytoyoda.const import VEHICLE_GLOBAL_REMOTE_STATUS_ENDPOINT
    from pytoyoda.models.endpoints.status import RemoteStatusModel

    raw = await vehicle._api.controller.request_json(
        "GET", VEHICLE_GLOBAL_REMOTE_STATUS_ENDPOINT, vin=vehicle.vin
    )
    payload = (raw or {}).get("payload") or {}
    status = _dump(RemoteStatusModel.model_validate(payload)) or {}
    status["lights"] = {
        name: (light or {}).get("status") for name, light in (payload.get("lights") or {}).items()
    }
    return status


class Follower:
    """One Toyota session that looks at the car again and again after a
    command: its climate or doors, and Toyota's notifications, where the car's
    answer to the command arrives. Sync: each look runs on the session's own
    event loop and returns, so the caller can use the database between looks
    (Django refuses it while a loop is running)."""

    def __init__(self, username: str, password: str, vin: str):
        self.loop = asyncio.new_event_loop()
        self.vin = vin
        self.vehicle = self.loop.run_until_complete(self._login(username, password))

    async def _login(self, username, password):
        from pytoyoda import MyT

        client = MyT(username=username, password=password, use_metric=True)
        await client.login()
        return await _vehicle(client, self.vin)

    async def _look(self, climate: bool, doors: bool, wake: bool) -> dict:
        api = self.vehicle._api
        out = {}
        if climate:
            out["climate"] = _dump((await api.get_climate_status(self.vin)).payload) or {}
        if doors:
            if wake:
                try:
                    await api.refresh_vehicle_status(self.vin)
                    await asyncio.sleep(4)
                except Exception:  # noqa: BLE001 - the plain read still works
                    pass
            out["status"] = await _status(self.vehicle)
        # As the sync stores them (store.store_notifications).
        out["notifications"] = (_dump(await api.get_notifications(self.vin)) or {}).get("payload") or []
        return out

    def look(self, climate: bool = False, doors: bool = False, wake: bool = False) -> dict:
        """{"climate": …, "status": …, "notifications": […]}, as asked."""
        return self.loop.run_until_complete(self._look(climate, doors, wake))

    def close(self):
        self.loop.close()


async def door_status(username: str, password: str, vin: str, wake: bool = False) -> dict:
    """Doors, windows and lights as the car last reported them. `wake` first
    asks the car to report afresh (Toyota's app does this too); it changes
    nothing on the car."""
    from pytoyoda import MyT

    client = MyT(username=username, password=password, use_metric=True)
    await client.login()
    vehicle = await _vehicle(client, vin)
    if wake:
        try:
            await vehicle._api.refresh_vehicle_status(vin)
            await asyncio.sleep(4)
        except Exception:  # noqa: BLE001 - the plain read below still works
            pass
    return await _status(vehicle)
