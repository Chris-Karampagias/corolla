"""Toyota Hellas' price list of the scheduled services.

Toyota's service cost calculator (local.toyota.gr/servicecostcalculator)
answers two plain POSTs: the services of a model, and the cost of one of them
at one dealer, as a small HTML table: the parts with their code, quantity and
highest retail price, the labour hours and their cost at that dealer, the VAT
and the total. `update()` reads all of them again every 15 days; the `sync`
command calls it every 6 hours and it does nothing in between.
"""

import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from django.conf import settings
from django.utils import timezone

from .models import ServicePrice

log = logging.getLogger(__name__)

BASE_URL = "https://local.toyota.gr/servicecostcalculator/actions/"
USER_AGENT = "Mozilla/5.0 (compatible; corolla-service-prices/1.0)"
TIMEOUT_S = 30
PAUSE_S = 1.0
EVERY_DAYS = 15


class PriceListError(Exception):
    pass


def _post(action: str, data: dict) -> dict:
    request = urllib.request.Request(
        BASE_URL + action,
        data=urllib.parse.urlencode(data).encode(),
        headers={
            "User-Agent": USER_AGENT,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        answer = json.load(response)
    if not answer.get("success"):
        raise PriceListError(f"{action}: {answer.get('error') or 'no success'}")
    return answer


def _amount(text: str) -> Decimal | None:
    """«1.234,56 €» → 1234.56."""
    text = text.replace("€", "").replace("\xa0", "").strip()
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


class _Rows(HTMLParser):
    """The text of every table row, cell by cell, and of the labelled boxes
    above the table (Μοντέλο, Τύπος service, Εξουσιοδοτημένος Επισκευαστής)."""

    def __init__(self):
        super().__init__()
        self.rows, self.texts = [], []
        self._row = self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        elif data.strip():
            self.texts.append(" ".join(data.split()))


def parse(html: str) -> dict:
    """The cost of one service from the calculator's HTML."""
    rows = _Rows()
    rows.feed(html)
    found = {"parts": [], "dealer": ""}
    for label, value in zip(rows.texts, rows.texts[1:]):
        if label.startswith("Εξουσιοδοτημένος"):
            found["dealer"] = value
    for cells in rows.rows:
        if len(cells) != 4 or cells[0] == "Ανταλλακτικά":
            continue
        code, description, quantity, price = cells
        if code:
            found["parts"].append({
                "code": code,
                "description": description,
                "quantity": quantity,
                "price": str(_amount(price) or ""),
            })
        elif description == "" and quantity.startswith("Εργατοώρες"):
            found["labour_hours"] = Decimal(quantity.split(":", 1)[1].strip())
            found["labour"] = _amount(price)
        elif quantity.startswith("Σύν. Ανταλλακτικών"):
            found["parts_total"] = _amount(price)
        elif quantity.startswith("Σύνολο ΦΠΑ"):
            found["vat"] = _amount(price)
        elif quantity.startswith("Σύνολο Service"):
            found["total"] = _amount(price)
    if found.get("total") is None:
        raise PriceListError("no total in the answer")
    return found


def _km_years(service: dict, model: str) -> tuple[int, int | None]:
    """«30,000 KM SERVICE ή 2 ΧΡΟΝΙΑ» → (30000, 2)."""
    name = service.get("name", "")
    km = re.search(r"([\d.,]+)\s*KM", name)
    years = re.search(r"(\d+)\s*ΧΡΟΝ", name)
    if km:
        kilometres = int(re.sub(r"\D", "", km.group(1)))
    else:  # the id is «<thousands><model>», e.g. 30ZWE219L
        kilometres = int(service["id"][: -len(model)]) * 1000
    return kilometres, int(years.group(1)) if years else None


def due(model=None, dealer=None) -> bool:
    model = model or settings.TOYOTA_SERVICE_MODEL
    dealer = dealer or settings.TOYOTA_SERVICE_DEALER
    last = ServicePrice.objects.filter(model_code=model, dealer_id=dealer).order_by("-fetched_at").first()
    return last is None or timezone.now() - last.fetched_at >= timedelta(days=EVERY_DAYS)


def update(force: bool = False, model=None, dealer=None) -> dict | None:
    """Reads the whole price list again when 15 days have passed (or `force`).
    None when it was not time yet."""
    model = model or settings.TOYOTA_SERVICE_MODEL
    dealer = dealer or settings.TOYOTA_SERVICE_DEALER
    if not force and not due(model, dealer):
        return None
    services = _post("getmodelservices", {"modelId": model}).get("services") or {}
    now = timezone.now()
    done = changed = 0
    for service in services.values():
        km, years = _km_years(service, model)
        time.sleep(PAUSE_S)
        try:
            cost = parse(_post("calculateservice", {
                "modelId": model, "serviceId": service["id"], "dealerId": dealer,
            })["html"])
        except (PriceListError, OSError, ValueError) as error:
            log.warning("service price %s: %s", service.get("id"), error)
            continue
        old = ServicePrice.objects.filter(model_code=model, dealer_id=dealer, km=km).first()
        values = {
            "dealer": cost["dealer"],
            "service_id": service["id"],
            "name": service.get("name", ""),
            "years": years,
            "parts": cost["parts"],
            "labour_hours": cost.get("labour_hours"),
            "labour": cost.get("labour"),
            "parts_total": cost.get("parts_total"),
            "vat": cost.get("vat"),
            "total": cost["total"],
            "fetched_at": now,
        }
        if old and old.total != cost["total"]:
            values |= {"previous_total": old.total, "changed_at": now}
            changed += 1
        ServicePrice.objects.update_or_create(model_code=model, dealer_id=dealer, km=km, defaults=values)
        done += 1
    if services and not done:
        raise PriceListError("no service could be read")
    return {"services": done, "changed": changed}


def price_list(model=None, dealer=None) -> list[ServicePrice]:
    return list(ServicePrice.objects.filter(
        model_code=model or settings.TOYOTA_SERVICE_MODEL,
        dealer_id=dealer or settings.TOYOTA_SERVICE_DEALER,
    ))
