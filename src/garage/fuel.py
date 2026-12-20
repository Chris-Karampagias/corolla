"""The price of unleaded 95, from the Ministry of Development's daily bulletin.

The Παρατηρητήριο Τιμών Υγρών Καυσίμων publishes a PDF every day with the
average retail price per prefecture (fuelprices.gr, «ημερήσιο δελτίο ανά
νομό»), usually the next morning. The sync reads the days it does not have
yet and keeps the price of one prefecture (settings.FUEL_PRICE_AREA).

A trip's petrol costs its litres at the price of its day, or of the closest
day with a bulletin.
"""

import io
import logging
import re
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

from .models import FuelPrice, Trip
from .store import LOCAL_TZ

log = logging.getLogger(__name__)

BULLETIN_URL = "https://www.fuelprices.gr/files/deltia/IMERISIO_DELTIO_ANA_NOMO_{day:%d_%m_%Y}.pdf"
USER_AGENT = "Mozilla/5.0 (compatible; corolla-fuel-prices/1.0)"
TIMEOUT_S = 30
PAUSE_S = 0.5  # between bulletins, to go easy on the Ministry's server
MAX_PER_RUN = 120
GIVE_UP_DAYS = 7  # a day still without a bulletin after a week has none
NEAREST_DAYS = 15  # how far a trip's day looks for a price


class BulletinError(Exception):
    pass


def _plain(text: str) -> str:
    """Upper case without accents or extra spaces, for matching names."""
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(text.upper().split())


def parse(pdf: bytes, area: str) -> Decimal | None:
    """The unleaded 95 price of one prefecture, or None if it has no price."""
    target = _plain(f"ΝΟΜΟΣ {area}") + " "
    before = ""  # the text above the row, where the column names are
    from pypdf import PdfReader  # only the sync needs it

    for page in PdfReader(io.BytesIO(pdf)).pages:
        for line in (page.extract_text() or "").splitlines():
            plain = _plain(line)
            if plain.startswith(target):
                # The first price column must be unleaded 95.
                at_95, at_100 = before.find("ΑΜΟΛΥΒΔΗ 95"), before.find("ΑΜΟΛΥΒΔΗ 100")
                if at_95 < 0 or at_100 < 0 or at_95 > at_100:
                    raise BulletinError("the columns are not the expected ones")
                first = plain[len(target):].split()[:1]
                if not first or not re.fullmatch(r"\d+,\d+", first[0]):
                    return None  # «-»: no price that day
                try:
                    price = Decimal(first[0].replace(",", "."))
                except InvalidOperation:
                    return None
                if not Decimal("0.5") < price < Decimal("5"):
                    raise BulletinError(f"implausible price {price}")
                return price
            before += " " + plain
    raise BulletinError(f"no row for ΝΟΜΟΣ {area}")


def download(day: date) -> bytes | None:
    """The bulletin of a day, or None if there is none (yet)."""
    request = urllib.request.Request(BULLETIN_URL.format(day=day), headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    return body if body.startswith(b"%PDF") else None


def _first_day() -> date:
    first = Trip.objects.order_by("start_at").values_list("start_at", flat=True).first()
    today = timezone.now().astimezone(LOCAL_TZ).date()
    return first.astimezone(LOCAL_TZ).date() if first else today - timedelta(days=30)


def update(area: str | None = None, limit: int = MAX_PER_RUN) -> dict:
    """Reads the bulletins of the days not stored yet, oldest first."""
    area = area or settings.FUEL_PRICE_AREA
    today = timezone.now().astimezone(LOCAL_TZ).date()
    start = _first_day() - timedelta(days=NEAREST_DAYS)
    known = set(FuelPrice.objects.filter(area=area, day__gte=start).values_list("day", flat=True))
    days = [start + timedelta(days=n) for n in range((today - start).days + 1)]
    missing = [d for d in days if d not in known][:limit]
    found = absent = failed = 0
    for index, day in enumerate(missing):
        if index:
            time.sleep(PAUSE_S)
        try:
            pdf = download(day)
            price = parse(pdf, area) if pdf else None
        except (urllib.error.URLError, TimeoutError, BulletinError, ValueError) as error:
            log.warning("fuel bulletin %s: %s", day, error)
            failed += 1
            continue
        if price is not None:
            FuelPrice.objects.update_or_create(day=day, area=area, defaults={"unleaded_95": price})
            found += 1
        else:
            absent += 1
            if (today - day).days > GIVE_UP_DAYS:
                FuelPrice.objects.update_or_create(day=day, area=area, defaults={"unleaded_95": None})
    return {"found": found, "absent": absent, "failed": failed}


def prices(start: date, end: date, area: str | None = None) -> dict[date, Decimal]:
    area = area or settings.FUEL_PRICE_AREA
    return dict(
        FuelPrice.objects.filter(
            area=area,
            unleaded_95__isnull=False,
            day__gte=start - timedelta(days=NEAREST_DAYS),
            day__lte=end + timedelta(days=NEAREST_DAYS),
        ).values_list("day", "unleaded_95")
    )


def price_on(day: date, table: dict[date, Decimal]) -> Decimal | None:
    """The day's price, else the closest earlier one, else the closest later one."""
    for offset in range(NEAREST_DAYS + 1):
        if day - timedelta(days=offset) in table:
            return table[day - timedelta(days=offset)]
    for offset in range(1, NEAREST_DAYS + 1):
        if day + timedelta(days=offset) in table:
            return table[day + timedelta(days=offset)]
    return None


AREA_NAMES = {"ΑΤΤΙΚΗΣ": "Αττικής", "ΘΕΣΣΑΛΟΝΙΚΗΣ": "Θεσσαλονίκης"}


def area_label(area: str | None = None) -> str:
    """The prefecture for people: «Αττικής» rather than «ΑΤΤΙΚΗΣ»."""
    area = area or settings.FUEL_PRICE_AREA
    return AREA_NAMES.get(area, area.capitalize())
