"""The search box in the header: one query, everything in the app.

There is one car, so every source is small: candidates are read and matched
in Python. Accents, case and the final sigma do not matter ("συντηρηση" finds
"Συντήρηση"), every word typed must appear, and part codes also match
without dashes, dots or spaces, with Greek capitals read as the Latin ones
they look like. Each result links to the page that shows it.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import Count, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.html import escape
from django.utils.http import urlencode
from django.utils.safestring import mark_safe

from . import planned, stats
from .models import (
    DocumentLine, MaintenanceRule, NotificationRecipient, Place, SavedPlace, ServiceRecord, Trip,
    Vehicle,
)
from .places import ended_near
from .store import LOCAL_TZ

MIN_LENGTH = 2
PER_GROUP = 6

# The app's pages, with the words people may use for what is on them.
PAGES = [
    ("Αρχική", "Θέση, χιλιόμετρα, βενζίνη, πρόσφατοι προορισμοί", "home", "home",
     "home αρχικη θεση χαρτης παρκαρισμενο που ειναι οδομετρο χιλιομετρα καυσιμο βενζινη αυτονομια συγχρονισμος"),
    ("Πρόσφατοι προορισμοί", "Οι τελευταίες διαδρομές, με πλοήγηση", "trip-recent", "navigation",
     "διαδρομες προορισμοι πλοηγηση google maps waze"),
    ("Όλες οι διαδρομές", "Πίνακας με φίλτρα και ταξινόμηση", "trips", "route",
     "διαδρομες ταξιδια φιλτρα πινακας λιστα"),
    ("Πού πηγαίνω", "Χάρτης, συχνοί προορισμοί και αποθηκευμένα μέρη", "trip-places", "map",
     "χαρτης heatmap συχνοι προορισμοι αποθηκευμενα μερη"),
    ("Στατιστικά", "Χιλιόμετρα, κατανάλωση, ηλεκτρικά, κόστος", "stats", "chart",
     "στατιστικα καταναλωση ηλεκτρικα βαθμολογια κοστος βενζινης λιτρα μηνας ετος"),
    ("Στατιστικά, όλα τα έτη", "Όλοι οι μήνες μαζί", "stats-all", "chart", "στατιστικα συνολο ολα"),
    ("Συντήρηση", "Επισκόπηση: έξοδα, επόμενο service", "services", "wrench",
     "συντηρηση service σερβις εξοδα επισκοπηση λαδια"),
    ("Προβλεπόμενα service", "Τα service που έρχονται, με τις τιμές της Toyota", "services-planned", "wrench",
     "service σερβις τιμες toyota κοστος επομενο προβλεπομενα τιμοκαταλογος"),
    ("Ιστορικό service", "Όλες οι καταχωρήσεις, με φίλτρα", "services-history", "file",
     "service σερβις ιστορικο καταχωρησεις τιμολογια εγγραφα αποδειξεις ανταλλακτικα"),
    ("Νέα καταχώρηση συντήρησης", "Service, επισκευή, ελαστικά, ανταλλακτικά", "service-new", "plus",
     "νεα προσθηκη καταχωρηση service"),
    ("Υπενθυμίσεις", "Service και λάδια: πότε, και ποιοι παίρνουν email", "reminders", "bell",
     "υπενθυμισεις λαδια αλλαγη λαδιων κανονες email ειδοποιησεις"),
    ("Νέος κανόνας υπενθύμισης", "Κάθε πόσα km ή μήνες", "rule-new", "plus", "κανονας υπενθυμιση νεος"),
    ("Έλεγχος", "Κλείδωμα, κλιματισμός, αλάρμ, βομβητής", "control", "fan",
     "ελεγχος εντολες κλειδωμα ξεκλειδωμα πορτες πορτμπαγκαζ αλαρμ φλας βομβητης κορνα ευρεση "
     "κλιματισμος θερμανση air condition παραθυρα"),
    ("Ρυθμίσεις", "Λογαριασμός, κωδικός, παραλήπτες email", "settings", "settings",
     "ρυθμισεις λογαριασμος κωδικος password email παραληπτες δοκιμαστικο"),
    ("Βοηθός", "Ρώτα για το αυτοκίνητο με δικά σου λόγια", "assistant", "chat",
     "βοηθος chatbot ερωτηση ρωτα συζητηση ai τεχνητη νοημοσυνη απαντηση"),
    ("Έγγραφα", "Άδεια, ασφάλεια, αποδείξεις, εγχειρίδια", "documents", "folder",
     "εγγραφα χαρτια αρχεια φακελος αποδειξεις τιμολογια εγχειριδιο οδηγιες χρησης manual βιβλιο φορολογικα δωρεα"),
    ("Ασφάλιση", "Συμβόλαια, καλύψεις, τηλέφωνα βοήθειας", "documents-insurance", "shield",
     "ασφαλεια ασφαλιστηριο συμβολαιο καλυψεις οδικη βοηθεια θραυση κρυσταλλων νομικη προστασια ατυχημα "
     "φιλικος διακανονισμος δηλωση ατυχηματος τηλεφωνο interlife"),
    ("Άδεια & στοιχεία", "Άδεια κυκλοφορίας, πινακίδα, πλαίσιο, τεχνικά", "documents-registration", "card",
     "αδεια κυκλοφοριας πινακιδα αριθμος κυκλοφοριας πλαισιο vin κινητηρας κυβικα ιπποι εκπομπες co2 "
     "τεχνικα χαρακτηριστικα ελαστικα διαστασεις βαρος ρεζερβουαρ kteo κτεο"),
    ("Νέο αποθηκευμένο μέρος", "Δώσε όνομα σε ένα μέρος", "saved-place-new", "bookmark",
     "αποθηκευση μερος ονομα σπιτι δουλεια"),
]
QUICK = ["home", "trip-recent", "stats", "services", "reminders", "control"]

# Greek capitals that look like Latin ones, as typed in part codes.
LOOKALIKE = str.maketrans("αβεζηικμνοπρτυχ", "abezhikmnoprtyx")


def _fold_char(char: str) -> str:
    base = unicodedata.normalize("NFD", char)[0].lower()
    if base == "ς":
        base = "σ"
    return base if len(base) == 1 else char


def fold(text) -> str:
    """Lower case, no accents, σ for ς; one character for each one in."""
    return "".join(_fold_char(c) for c in str(text or ""))


def code(text) -> str:
    """A part code as compared: letters and digits only, Latin."""
    return re.sub(r"[^0-9a-z]", "", fold(text).translate(LOOKALIKE))


ENDINGS = sorted(
    ["ων", "ου", "οσ", "εσ", "ασ", "ησ", "ια", "εισ", "οι", "α", "ε", "η", "ι", "ο", "υ", "ω"], key=len, reverse=True
)


def stem(word: str) -> str:
    """A folded word without its Greek ending, so "λαδια" finds "λαδιών"
    and "οκτωβριος" finds "Οκτωβρίου"; short words stay whole."""
    if len(word) >= 5 and not re.search(r"\d", word):
        for ending in ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                return word[: -len(ending)]
    return word


def highlight(text: str, words: list[str]) -> str:
    """The text with each word found in it marked (fold keeps positions)."""
    folded = fold(text)
    spans = []
    for word in words:
        start = folded.find(word)
        while word and start >= 0:
            spans.append((start, start + len(word)))
            start = folded.find(word, start + len(word))
    if not spans:
        return escape(text)
    spans.sort()
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, last = [], 0
    for start, end in merged:
        out += [escape(text[last:start]), "<mark>", escape(text[start:end]), "</mark>"]
        last = end
    out.append(escape(text[last:]))
    return mark_safe("".join(out))


@dataclass
class Result:
    title: str
    url: str
    icon: str
    subtitle: str = ""
    score: float = 0
    order: float = 0  # ties: newer first
    title_html: str = ""
    point: tuple | None = None  # a destination's lat, lon


@dataclass
class Query:
    text: str
    words: list[str] = field(init=False)
    folded: str = field(init=False)
    code: str = field(init=False)

    def __post_init__(self):
        self.folded = " ".join(fold(self.text).split())
        self.words = [stem(w) for w in self.folded.split()]
        compact = code(self.text)
        # Looks like a part code: long enough and has a digit.
        self.code = compact if len(compact) >= 4 and re.search(r"\d", compact) else ""

    def score(self, title: str, *rest) -> float:
        """0 if a word is missing; more when they hit the title, its start
        or the start of its words."""
        title_f = fold(title)
        haystack = " ".join([title_f, *(fold(r) for r in rest if r)])
        if not all(w in haystack for w in self.words):
            return 0
        score = 1.0
        if title_f == self.folded:
            score += 100
        elif title_f.startswith(self.folded):
            score += 40
        for word in self.words:
            if re.search(r"(^|\W)" + re.escape(word), title_f):
                score += 10
            elif word in title_f:
                score += 4
        return score

    def code_hit(self, *values) -> bool:
        return bool(self.code) and any(self.code in code(v) for v in values if v)


def _km(value) -> str:
    return f"{number_format(round(value), force_grouping=True)} km"


def trips_to_url(lat, lon) -> str:
    return f"{reverse('trips')}?{urlencode({'to': f'{lat:.5f},{lon:.5f}'})}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


# --- the sources -----------------------------------------------------------

def _pages(q: Query) -> list[Result]:
    out = []
    for title, subtitle, name, icon, words in PAGES:
        score = q.score(title, subtitle, words)
        if score:
            out.append(Result(title, reverse(name), icon, subtitle, score))
    return out


def _destinations(q: Query) -> list[Result]:
    out, seen = [], set()
    for place in SavedPlace.objects.all():
        score = q.score(place.name, place.address)
        if score:
            out.append(Result(place.name, trips_to_url(place.latitude, place.longitude), "bookmark",
                              place.address, score + 5, point=(place.latitude, place.longitude)))
            seen.add(fold(place.name))
    for place in Place.objects.exclude(name="", area=""):
        title = place.name or place.area
        score = q.score(title, place.area if place.name else "")
        if score and fold(title) not in seen:
            seen.add(fold(title))
            out.append(Result(title, trips_to_url(place.latitude, place.longitude), "pin",
                              place.area if place.name else "", score, point=(place.latitude, place.longitude)))
    out.sort(key=lambda r: -r.score)
    out = out[:PER_GROUP]
    for result in out:  # how often, only for what is shown
        visits = ended_near(Trip.objects.all(), *result.point).count()
        result.subtitle = " · ".join(filter(None, [_count(visits, "διαδρομή", "διαδρομές"), result.subtitle]))
    return out


DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2}|\d{4}))?$")


def _day_of(text: str, today: date) -> date | None:
    folded = fold(text).strip()
    if folded in ("σημερα", "today"):
        return today
    if folded in ("χθεσ", "χτεσ", "yesterday"):
        return today - timedelta(days=1)
    match = DATE.match(folded)
    if not match:
        return None
    day, month, year = int(match[1]), int(match[2]), match[3]
    try:
        if year:
            return date(int(year) + (2000 if len(year) == 2 else 0), month, day)
        guess = date(today.year, month, day)
        return guess if guess <= today else date(today.year - 1, month, day)
    except ValueError:
        return None


def _trips_on(q: Query) -> list[Result]:
    today = timezone.now().astimezone(LOCAL_TZ).date()
    day = _day_of(q.text, today)
    if not day:
        return []
    totals = Trip.objects.filter(start_at__date=day).aggregate(n=Count("id"), km=Sum("distance_km"))
    url = f"{reverse('trips')}?{urlencode({'date_from': day.isoformat(), 'date_to': day.isoformat()})}"
    if not totals["n"]:
        return [Result(f"Διαδρομές {day:%d/%m/%Y}", url, "route", "Καμία διαδρομή εκείνη τη μέρα", 50)]
    return [Result(
        f"Διαδρομές {day:%d/%m/%Y}", url, "route",
        f"{_count(totals['n'], 'διαδρομή', 'διαδρομές')}, {_km(totals['km'] or 0)}", 50,
    )]


def _records(q: Query) -> list[Result]:
    out = []
    kinds = dict(ServiceRecord.Kind.choices)
    for record in ServiceRecord.objects.prefetch_related("documents"):
        title = record.title or kinds.get(record.kind, "")
        documents = list(record.documents.all())
        extra = [
            kinds.get(record.kind, ""), record.provider, record.notes,
            f"{record.date:%d/%m/%Y} {record.date.day}/{record.date.month}/{record.date.year}",
            f"{record.odometer_km} {_km(record.odometer_km)}" if record.odometer_km else "",
            *(f"{d.get_kind_display()} {d.number} {d.issuer} {d.notes}" for d in documents),
        ]
        score = q.score(title, *extra)
        if not score and q.code_hit(*(d.number for d in documents)):
            score = 20
        if score:
            parts = [f"{record.date.day}/{record.date.month}/{record.date.year}"]
            if record.odometer_km:
                parts.append(_km(record.odometer_km))
            if record.provider:
                parts.append(record.provider)
            out.append(Result(title, reverse("service-detail", args=[record.pk]), "wrench",
                              ", ".join(parts), score, record.date.toordinal()))
    return out


def _parts(q: Query) -> list[Result]:
    out, seen = [], set()
    lines = DocumentLine.objects.select_related("document__record").order_by("-document__date")
    for line in lines:
        record = line.document.record
        key = (code(line.code) or fold(line.description), record.pk)
        if key in seen:
            continue
        score = 30 if q.code_hit(line.code) else q.score(line.description, line.code)
        if score:
            seen.add(key)
            title = f"{line.code} · {line.description}" if line.code else line.description
            out.append(Result(
                title, reverse("service-detail", args=[record.pk]), "paperclip",
                f"{record.title or record.get_kind_display()}, {record.date.day}/{record.date.month}/{record.date.year}",
                score, record.date.toordinal(),
            ))
    return out


def _planned(q: Query) -> list[Result]:
    out = []
    ahead = [item.price for item in planned.planned(Vehicle.objects.first(), None)]
    for price in ahead:
        title = f"Service {number_format(price.km, force_grouping=True)} km"
        years = f"{price.years} χρόνια" if price.years else ""
        part = next((p for p in price.parts if q.code_hit(p.get("code"))), None)
        score = 25 if part else q.score(title, price.name, years, f"{price.km}",
                                        *(f"{p.get('code')} {p.get('description')}" for p in price.parts))
        if not score:
            continue
        if not part:
            part = next((p for p in price.parts if all(w in fold(f"{p.get('code')} {p.get('description')}")
                                                        for w in q.words)), None)
        subtitle = f"{number_format(price.total, 2, force_grouping=True)} € με τις τιμές της Toyota"
        if part:
            subtitle = f"Έχει {part.get('code')} {part.get('description')} · {subtitle}"
        out.append(Result(title, f"{reverse('services-planned')}#service-{price.km}", "wrench", subtitle, score, -price.km))
    return out


def _rules(q: Query) -> list[Result]:
    out = []
    for rule in MaintenanceRule.objects.all():
        every = " ή ".join(filter(None, [
            f"κάθε {_km(rule.interval_km)}" if rule.interval_km else "",
            f"{rule.interval_months} μήνες" if rule.interval_months else "",
        ]))
        score = q.score(rule.name, rule.notes, rule.get_counts_from_display(), every, "υπενθυμιση κανονας")
        if score:
            out.append(Result(rule.name, reverse("rule-edit", args=[rule.pk]), "bell",
                              every[:1].upper() + every[1:], score))
    return out


def _stats(q: Query) -> list[Result]:
    out = []
    months = list(Trip.counted.order_by().values_list("year", "month").distinct())
    for year in sorted({y for y, _ in months}, reverse=True):
        score = q.score(f"Στατιστικά {year}", f"{year} ετος χρονια")
        if score:
            out.append(Result(f"Στατιστικά {year}", reverse("stats-year", args=[year]), "chart",
                              "Όλο το έτος, μήνα μήνα", score + 5, year * 100 + 13))
    for year, month in months:
        name = stats.MONTHS[month - 1]
        title = f"{name} {year}"
        score = q.score(title, stats.MONTHS_GENITIVE[month - 1], stats.MONTHS_SHORT[month - 1],
                        f"{month}/{year} {month:02d}/{year} {year}-{month:02d} στατιστικα")
        if score:
            out.append(Result(title, reverse("stats-month", args=[year, month]), "chart",
                              "Στατιστικά του μήνα, μέρα μέρα", score, year * 100 + month))
    return out


# --- documents ---------------------------------------------------------------

@dataclass
class DocumentHit:
    document: object
    page: int | None  # the page whose text has the words, when the details alone don't
    snippet: str  # plain text around the first word on that page
    score: float


def _meta(document) -> str:
    return " ".join([
        document.name, document.get_kind_display(), document.get_category_display(), document.number,
        document.issuer, document.notes,
        f"{document.date:%d/%m/%Y} {document.date.year}" if document.date else "",
        *(f"{label} {value}" for label, value in document.facts or []),
    ])


def _snippet(text: str, word: str, width: int = 170) -> str:
    folded = fold(text)
    at = max(folded.find(word), 0)
    start = max(at - width // 3, 0)
    piece = " ".join(text[start:start + width].split())
    return ("…" if start else "") + piece + ("…" if start + width < len(text) else "")


def document_hits(text: str, documents=None) -> list[DocumentHit]:
    """The documents whose details or text have every word of the query, best
    first: in the title, then in the details, then in a page."""
    from .models import Document, DocumentPage

    q = Query(text.strip()[:100])
    if len(q.folded) < MIN_LENGTH:
        return []
    documents = list(documents if documents is not None else Document.objects.all())
    by_pk = {d.pk: d for d in documents}
    metas = {d.pk: fold(_meta(d)) for d in documents}
    # Per word, the documents that have it in their details or in some page.
    in_pages = {
        word: set(DocumentPage.objects.filter(document__in=by_pk, folded__contains=word)
                  .values_list("document_id", flat=True))
        for word in q.words
    }
    found = [
        pk for pk in by_pk
        if all(word in metas[pk] or pk in in_pages[word] for word in q.words)
    ]
    hits = []
    for pk in found:
        document = by_pk[pk]
        score = q.score(document.name, _meta(document))
        missing = [w for w in q.words if w not in metas[pk]]
        page, snippet = None, ""
        if missing or not score:
            # The page with most of the words, the first of those.
            pages = DocumentPage.objects.filter(document_id=pk, folded__contains=missing[0] if missing else q.words[0])
            best = max(pages.order_by("number"), key=lambda p: sum(w in p.folded for w in q.words), default=None)
            if best:
                page, snippet = best.number, _snippet(best.text, missing[0] if missing else q.words[0])
            score = score or 2
        hits.append(DocumentHit(document, page, snippet, score))
    hits.sort(key=lambda h: (-h.score, h.document.category, h.document.position, h.document.pk))
    return hits


def document_url(document, page=None) -> str:
    url = reverse("document-detail", args=[document.pk])
    return f"{url}?page={page}" if page else url


def _documents(q: Query) -> list[Result]:
    from .models import Document

    out = []
    for hit in document_hits(q.text, Document.objects.annotate(page_count=Count("pages"))):
        d = hit.document
        where = ", ".join(filter(None, [d.get_category_display(), f"{d.date.day}/{d.date.month}/{d.date.year}" if d.date else ""]))
        subtitle = f"σελ. {hit.page}: {hit.snippet}" if hit.page and d.page_count > 1 else hit.snippet or where
        out.append(Result(d.name, document_url(d, hit.page), "file", subtitle, hit.score,
                          d.date.toordinal() if d.date else 0))
    return out


def _recipients(q: Query) -> list[Result]:
    out = []
    for person in NotificationRecipient.objects.all():
        title = person.name or person.email
        score = q.score(title, person.email, "παραληπτης email υπενθυμισεων")
        if score:
            out.append(Result(title, reverse("settings"), "settings",
                              f"Παραλήπτης υπενθυμίσεων · {person.email}" if person.name else "Παραλήπτης υπενθυμίσεων",
                              score))
    return out


GROUPS = [
    ("Σελίδες", _pages),
    ("Διαδρομές", _trips_on),
    ("Προορισμοί", _destinations),
    ("Συντήρηση", _records),
    ("Ανταλλακτικά", _parts),
    ("Έγγραφα", _documents),
    ("Service Toyota", _planned),
    ("Υπενθυμίσεις", _rules),
    ("Στατιστικά", _stats),
    ("Ρυθμίσεις", _recipients),
]


def run(text: str) -> list[dict]:
    """The results, in groups: [{"name", "items", "more"}], best first in each."""
    q = Query(text.strip()[:100])
    if len(q.folded) < MIN_LENGTH:
        return quick()
    groups = []
    for name, source in GROUPS:
        items = sorted(source(q), key=lambda r: (-r.score, -r.order))
        if not items:
            continue
        more = None
        if name == "Ανταλλακτικά" and (q.code or len(items) > PER_GROUP):
            more = (f"{reverse('services-history')}?{urlencode({'part': text.strip()})}",
                    "Όλες οι καταχωρήσεις με αυτό το ανταλλακτικό")
        for item in items[:PER_GROUP]:
            item.title_html = highlight(item.title, q.words)
        groups.append({"name": name, "items": items[:PER_GROUP], "more": more, "best": items[0].score})
    # Groups whose titles start with the query first, then those with a word
    # that does, then the rest; the order above within each.
    order = {name: i for i, (name, _) in enumerate(GROUPS)}
    groups.sort(key=lambda g: (-(2 if g["best"] >= 40 else 1 if g["best"] >= 10 else 0), order[g["name"]]))
    return groups


def quick() -> list[dict]:
    """Before typing: the main pages and the saved places."""
    pages = {name: (title, subtitle, icon) for title, subtitle, name, icon, _ in PAGES}
    items = [Result(pages[n][0], reverse(n), pages[n][2], pages[n][1]) for n in QUICK]
    groups = [{"name": "Σελίδες", "items": items, "more": None}]
    saved = [
        Result(p.name, trips_to_url(p.latitude, p.longitude), "bookmark", p.address)
        for p in SavedPlace.objects.all()[:PER_GROUP]
    ]
    if saved:
        groups.append({"name": "Αποθηκευμένα μέρη", "items": saved, "more": None})
    for group in groups:
        for item in group["items"]:
            item.title_html = escape(item.title)
    return groups
