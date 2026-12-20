"""Search by meaning: the «Σχετικά» of the search box.

Each thing the app can find (a page, a maintenance record, a part, a Toyota
service, a reminder, a destination, a document and each page of the longer
ones, the manual too) is embedded once with bge-m3 on Cloudflare
Workers AI and kept in Postgres with pgvector. A query is embedded as it is
typed and the 25 things nearest to it are read; then a language model on
Workers AI keeps those that really fit, best first, since on short Greek words
the vectors alone are close for everything («λάστιχα» is nearer to «Αλλαγή
λαδιών» than to the tyres). They are offered under the keyword results
(garage.search): «λάστιχα» finds the tyres, «air condition» the A/C filter,
in Greek or English.

reindex() embeds only what is new or changed; it runs after every sync and a
few seconds after a record, a rule or a saved place is saved (garage.signals).
Nothing here may break the app: with no token, or Workers AI down, the box
finds by words only.
"""

import hashlib
import json
import logging
import re
import urllib.request
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.db.models import FloatField
from django.db.models.expressions import RawSQL
from django.urls import reverse
from django.utils.formats import number_format

from . import planned
from .models import (
    Document, DocumentLine, DocumentPage, MaintenanceRule, Place, SavedPlace, SearchEmbedding, ServicePrice, ServiceRecord, VectorField,
    Vehicle,
)

log = logging.getLogger(__name__)

MODEL = "@cf/baai/bge-m3"  # multilingual, 1024 dimensions
CHAT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
BATCH = 50
LIMIT = 6
CANDIDATES = 25
MIN_LENGTH = 3
# Without the language model (it failed): only what is this near, in cosine
# distance (1 - similarity).
NEAR = 0.45
PICK = (
    "Είσαι η αναζήτηση μιας εφαρμογής για ένα αυτοκίνητο, ένα Toyota Corolla Hybrid: service, ανταλλακτικά, "
    "υπενθυμίσεις, σελίδες της εφαρμογής, προορισμοί διαδρομών, έγγραφα (ασφάλιση, άδεια, αποδείξεις) και "
    "σελίδες του εγχειριδίου οδηγιών. Σου δίνω τι έγραψε ο χρήστης και αριθμημένα "
    "αποτελέσματα. Διάλεξε μόνο όσα ταιριάζουν πραγματικά σε αυτό που ψάχνει: με το ίδιο νόημα, συνώνυμο, "
    "μετάφραση, ή κάτι που είναι μέρος του ή το εξυπηρετεί. Όχι κάτι απλώς από την ίδια κατηγορία. Το καλύτερο "
    "πρώτο, το πολύ 6. Στις αγκύλες είναι τι περιέχει το καθένα. Αν δεν ταιριάζει κανένα, κενή λίστα. "
    'Απάντησε μόνο με JSON: {"ids": [αριθμοί]}'
)


class SemanticError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.CLOUDFLARE_ACCOUNT_ID and settings.CLOUDFLARE_AI_TOKEN)


def run(model: str, body: dict, timeout: float) -> dict:
    """One Workers AI call: its result."""
    request = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{settings.CLOUDFLARE_ACCOUNT_ID}/ai/run/{model}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {settings.CLOUDFLARE_AI_TOKEN}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    if not data.get("success"):
        raise SemanticError(str(data.get("errors")))
    return data["result"]


def embed(texts: list[str], timeout: float = 30) -> list[list[float]]:
    """The vectors of the texts, in order."""
    vectors = []
    for start in range(0, len(texts), BATCH):
        vectors += run(MODEL, {"text": texts[start:start + BATCH]}, timeout)["data"]
    if len(vectors) != len(texts):
        raise SemanticError(f"{len(vectors)} vectors for {len(texts)} texts")
    return vectors


# --- what can be found -------------------------------------------------------

@dataclass
class Doc:
    key: str
    icon: str
    title: str
    subtitle: str
    url: str
    text: str


def _when(day) -> str:
    return f"{day.day}/{day.month}/{day.year}"


def _km(value) -> str:
    return f"{number_format(round(value), force_grouping=True)} km"


PAGE_TEXT = 1800  # characters of a document page that are embedded
DOCUMENT_TEXT = 1500  # of a whole document, with its details


def _papers() -> list[Doc]:
    """Each document (its details and the start of its text) and, for those
    of more than one page, each page."""
    from . import search

    docs = []
    pages = {}
    for page in DocumentPage.objects.only("document_id", "number", "text").order_by("document_id", "number"):
        pages.setdefault(page.document_id, []).append(page)
    for document in Document.objects.order_by("pk"):
        own = pages.get(document.pk, [])
        when = _when(document.date) if document.date else ""
        text = ". ".join(filter(None, [
            f"Έγγραφο: {document.name}",
            f"Είδος: {document.get_kind_display()}, κατηγορία: {document.get_category_display()}",
            f"Εκδότης: {document.issuer}" if document.issuer else "",
            f"Αριθμός: {document.number}" if document.number else "",
            f"Ημερομηνία: {when}" if when else "",
            f"Ισχύει έως {_when(document.valid_until)}" if document.valid_until else "",
            "; ".join(f"{label}: {value}" for label, value in document.facts or []),
            document.notes,
            " ".join(" ".join(p.text.split()) for p in own[:3]),
        ]))[:DOCUMENT_TEXT]
        docs.append(Doc(f"doc:{document.pk}", "file", document.name,
                        ", ".join(filter(None, [document.get_category_display(), when])),
                        search.document_url(document), text))
        if len(own) > 1:
            for page in own:
                body = " ".join(page.text.split())
                if len(body) < 40:  # a blank or a picture
                    continue
                first = next((line.strip() for line in page.text.splitlines() if len(line.strip()) > 3), "")
                docs.append(Doc(f"docpage:{document.pk}:{page.number}", "book" if document.kind == "manual" else "file",
                                f"{document.name}, σελ. {page.number}", first[:120],
                                search.document_url(document, page.number),
                                f"{document.name}, σελίδα {page.number}: {body}"[:PAGE_TEXT]))
    return docs


def documents() -> list[Doc]:
    """Everything the search box finds by meaning: all of it, as the owner
    asked, personal details in the documents too."""
    from . import search  # search imports this module

    docs = []
    for title, subtitle, name, icon, words in search.PAGES:
        docs.append(Doc(f"page:{name}", icon, title, subtitle, reverse(name),
                        f"Σελίδα της εφαρμογής: {title}. {subtitle}. ({words})"))

    kinds = dict(ServiceRecord.Kind.choices)
    for record in ServiceRecord.objects.prefetch_related("documents__lines"):
        title = record.title or kinds.get(record.kind, "")
        documents_ = list(record.documents.all())
        lines = [line.description for d in documents_ for line in d.lines.all() if line.description]
        text = ". ".join(filter(None, [
            f"Καταχώρηση συντήρησης: {title}",
            f"Είδος: {kinds.get(record.kind, '')}" + (", με αλλαγή λαδιών" if record.includes_oil_change else ""),
            f"Συνεργείο: {record.provider}" if record.provider else "",
            record.notes,
            "Έγγραφα: " + ", ".join(d.get_kind_display() for d in documents_) if documents_ else "",
            "Περιλαμβάνει: " + ", ".join(dict.fromkeys(lines)) if lines else "",
        ]))[:2000]
        subtitle = ", ".join(filter(None, [
            _when(record.date), _km(record.odometer_km) if record.odometer_km else "", record.provider,
        ]))
        docs.append(Doc(f"record:{record.pk}", "wrench", title, subtitle,
                        reverse("service-detail", args=[record.pk]), text))

    seen = set()
    lines = DocumentLine.objects.select_related("document__record").order_by("-document__date")
    for line in lines:
        if not line.description or line.kind == DocumentLine.Kind.LABOUR:
            continue
        key = search.code(line.code) or hashlib.sha1(search.fold(line.description).encode()).hexdigest()[:20]
        if key in seen:
            continue
        seen.add(key)
        record = line.document.record
        title = f"{line.code} · {line.description}" if line.code else line.description
        docs.append(Doc(f"part:{key}", "paperclip", title,
                        f"{record.title or record.get_kind_display()}, {_when(record.date)}",
                        reverse("service-detail", args=[record.pk]),
                        f"Ανταλλακτικό αυτοκινήτου: {line.description}" + (f" (κωδικός {line.code})" if line.code else "")))

    for price in ServicePrice.objects.all():
        km = number_format(price.km, force_grouping=True)
        parts = ", ".join(p.get("description") or "" for p in price.parts)
        docs.append(Doc(
            f"toyota:{price.km}", "wrench", f"Service {km} km",
            f"{number_format(price.total, 2, force_grouping=True)} € με τις τιμές της Toyota",
            f"{reverse('services-planned')}#service-{price.km}",
            f"Προγραμματισμένο service της Toyota στα {km} km"
            + (f" ή {price.years} χρόνια" if price.years else "") + f". Περιλαμβάνει: {parts}",
        ))

    for rule in MaintenanceRule.objects.all():
        every = " ή ".join(filter(None, [
            f"κάθε {_km(rule.interval_km)}" if rule.interval_km else "",
            f"{rule.interval_months} μήνες" if rule.interval_months else "",
        ]))
        docs.append(Doc(f"rule:{rule.pk}", "bell", rule.name, every[:1].upper() + every[1:],
                        reverse("rule-edit", args=[rule.pk]),
                        f"Υπενθύμιση συντήρησης: {rule.name}, {every}. {rule.notes}".strip()))

    names = set()
    for place in SavedPlace.objects.all():
        names.add(search.fold(place.name))
        docs.append(Doc(f"saved:{place.pk}", "bookmark", place.name, "Αποθηκευμένο μέρος",
                        search.trips_to_url(place.latitude, place.longitude),
                        f"Προορισμός, αποθηκευμένο μέρος: {place.name}"))
    for place in Place.objects.exclude(name="", area="").order_by("pk"):
        title = place.name or place.area
        folded = search.fold(title)
        if folded in names:
            continue
        names.add(folded)
        area = place.area if place.name else ""
        docs.append(Doc(f"place:{hashlib.sha1(folded.encode()).hexdigest()[:20]}", "pin", title, area,
                        search.trips_to_url(place.latitude, place.longitude),
                        f"Προορισμός διαδρομής: {title}" + (f", {area}" if area else "")))
    return docs + _papers()


def _digest(text: str) -> str:
    return hashlib.sha1(f"{MODEL}\n{text}".encode()).hexdigest()


def reindex() -> dict:
    """Embed what is new or changed, drop what is gone."""
    if not enabled():
        return {"skipped": "no Workers AI token"}
    docs = {d.key: d for d in documents()}
    existing = {e.key: e for e in SearchEmbedding.objects.defer("embedding")}
    gone = [key for key in existing if key not in docs]
    changed = [d for key, d in docs.items() if key not in existing or existing[key].digest != _digest(d.text)]
    shown = [
        d for key, d in docs.items()
        if key in existing and existing[key].digest == _digest(d.text)
        and (existing[key].icon, existing[key].title, existing[key].subtitle, existing[key].url)
        != (d.icon, d.title[:300], d.subtitle[:300], d.url)
    ]
    vectors = embed([d.text for d in changed]) if changed else []
    with transaction.atomic():
        SearchEmbedding.objects.filter(key__in=gone).delete()
        for doc, vector in zip(changed, vectors):
            SearchEmbedding.objects.update_or_create(key=doc.key, defaults={
                "icon": doc.icon, "title": doc.title[:300], "subtitle": doc.subtitle[:300], "url": doc.url,
                "text": doc.text, "digest": _digest(doc.text), "embedding": vector,
            })
        for doc in shown:
            SearchEmbedding.objects.filter(key=doc.key).update(
                icon=doc.icon, title=doc.title[:300], subtitle=doc.subtitle[:300], url=doc.url)
    return {"embedded": len(changed), "updated": len(shown), "removed": len(gone), "total": len(docs)}


# --- the query ---------------------------------------------------------------

@lru_cache(maxsize=256)
def _vector(text: str) -> str:
    """The query's vector, in pgvector's text form; the same query is asked
    once per process."""
    return VectorField().get_prep_value(embed([text], timeout=4)[0])


def nearest(text: str, limit: int = CANDIDATES):
    """The stored things nearest to the text, with their distance."""
    vector = _vector(text)
    return list(
        SearchEmbedding.objects.defer("embedding")
        .annotate(distance=RawSQL(f'"{SearchEmbedding._meta.db_table}"."embedding" <=> %s::vector',
                                  (vector,), output_field=FloatField()))
        .order_by("distance")[:limit]
    )


@lru_cache(maxsize=256)
def _pick(text: str, listing: str) -> tuple[int, ...]:
    """The numbers of the listed things that fit the query, best first."""
    result = run(CHAT_MODEL, {
        "messages": [
            {"role": "system", "content": PICK},
            {"role": "user", "content": f"Αναζήτηση: {text}\n\nΑποτελέσματα:\n{listing}"},
        ],
        "max_tokens": 60,
        "temperature": 0,
    }, timeout=8)
    answer = result.get("response")
    if not isinstance(answer, dict):
        match = re.search(r"\{.*\}", str(answer or ""), re.S)
        answer = json.loads(match.group(0)) if match else {}
    return tuple(i for i in answer.get("ids") or [] if isinstance(i, int))


def related(text: str, shown_urls=()) -> list:
    """What the query means, beyond what its words found: search Results."""
    from .search import Result

    text = " ".join(text.split())[:200]
    if not enabled() or len(text) < MIN_LENGTH:
        return []
    try:
        rows = nearest(text.lower())
    except Exception:
        log.warning("search by meaning failed", exc_info=True)
        return []
    # What the words already found, and the Toyota services already done, are left out.
    upcoming = {f"toyota:{item.price.km}" for item in planned.planned(Vehicle.objects.first(), None)}
    rows = [
        r for r in rows
        if r.url not in set(shown_urls) and not (r.key.startswith("toyota:") and r.key not in upcoming)
    ]
    if not rows:
        return []
    listing = "\n".join(
        f"{i}. {r.title}" + (f" — {r.subtitle}" if r.subtitle else "") + f" [{r.text[:160]}]"
        for i, r in enumerate(rows, 1)
    )
    try:
        picked = [rows[i - 1] for i in dict.fromkeys(_pick(text, listing)) if 0 < i <= len(rows)]
    except Exception:
        log.warning("picking the related results failed", exc_info=True)
        picked = [r for r in rows if r.distance <= NEAR]
    out, toyota = [], 0
    for row in picked:
        if row.key.startswith("toyota:"):  # they share most parts: the nearest two are enough
            toyota += 1
            if toyota > 2:
                continue
        out.append(Result(row.title, row.url, row.icon, row.subtitle, score=1 - row.distance))
    return out[:LIMIT]
