"""The car's papers: every document with filters, the insurance, and the
registration with the technical details."""

from datetime import date

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404, render

from . import search
from .deadlines import deadlines, first_registration
from .forms import BasecoatMixin
from .models import Document, InsurancePolicy, Vehicle


TEXT_SHOWN = 60_000  # longer texts (manuals) are searched, not printed
MAX_FOUND = 40


class DocumentFilter(BasecoatMixin, forms.Form):
    q = forms.CharField(label="Αναζήτηση", required=False)
    category = forms.ChoiceField(label="Κατηγορία", required=False)
    kind = forms.ChoiceField(label="Είδος", required=False)
    issuer = forms.ChoiceField(label="Εκδότης", required=False)
    year = forms.ChoiceField(label="Έτος", required=False)
    validity = forms.ChoiceField(
        label="Ισχύς", required=False,
        choices=[("", "Όλα"), ("valid", "Σε ισχύ"), ("expired", "Έληξαν"), ("none", "Χωρίς διάρκεια")],
    )
    in_car = forms.ChoiceField(
        label="Στο αυτοκίνητο", required=False,
        choices=[("", "Όλα"), ("yes", "Να υπάρχουν τυπωμένα στο αυτοκίνητο")],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        rows = Document.objects.values_list("category", "kind", "issuer", "date")
        present = {field: {row[i] for row in rows} for i, field in enumerate(["category", "kind", "issuer", "date"])}
        self.fields["category"].choices = [("", "Όλες")] + [c for c in Document.Category.choices if c[0] in present["category"]]
        self.fields["kind"].choices = [("", "Όλα")] + sorted(
            (c for c in Document.Kind.choices if c[0] in present["kind"]), key=lambda c: search.fold(c[1])
        )
        issuers = sorted((i for i in present["issuer"] if i), key=search.fold)
        self.fields["issuer"].choices = [("", "Όλοι")] + [(i, i) for i in issuers]
        years = sorted({d.year for d in present["date"] if d}, reverse=True)
        self.fields["year"].choices = [("", "Όλα")] + [(str(y), str(y)) for y in years]
        self.fields["q"].widget.attrs.update({
            "placeholder": "Λέξεις από τον τίτλο ή το κείμενο", "autocomplete": "off", "class": "input pl-9",
            "type": "search",
        })


def _filtered(data):
    form = DocumentFilter(data)
    documents = (
        Document.objects.select_related("record", "policy")
        .prefetch_related("files")
        .annotate(page_count=Count("pages", distinct=True))
        .order_by("position", "date", "pk")
    )
    if not form.is_valid():
        return form, documents, False, ""
    d = form.cleaned_data
    today = date.today()
    if d["category"]:
        documents = documents.filter(category=d["category"])
    if d["kind"]:
        documents = documents.filter(kind=d["kind"])
    if d["issuer"]:
        documents = documents.filter(issuer=d["issuer"])
    if d["year"]:
        documents = documents.filter(date__year=int(d["year"]))
    if d["validity"] == "valid":
        documents = documents.filter(valid_until__gte=today).filter(Q(valid_from__isnull=True) | Q(valid_from__lte=today))
    elif d["validity"] == "expired":
        documents = documents.filter(valid_until__lt=today)
    elif d["validity"] == "none":
        documents = documents.filter(valid_until__isnull=True)
    if d["in_car"] == "yes":
        documents = documents.filter(copies_in_car__gt=0)
    filters_on = any(value not in (None, "") for value in d.values())
    return form, documents, filters_on, d["q"].strip()


@login_required
def documents(request):
    form, found, filters_on, query = _filtered(request.GET)
    if query:
        hits = search.document_hits(query, found)
        words = search.Query(query).words
        for hit in hits:
            hit.document.hit = hit
            hit.document.snippet_html = search.highlight(hit.snippet, words) if hit.snippet else ""
            hit.document.page_url = search.document_url(hit.document, hit.page)
        groups = [{"name": "", "documents": [h.document for h in hits]}] if hits else []
        count = len(hits)
    else:
        found = list(found)
        order = {value: i for i, (value, _) in enumerate(Document.Category.choices)}
        groups = []
        for value, label in sorted(Document.Category.choices, key=lambda c: order[c[0]]):
            members = [d for d in found if d.category == value]
            if members:
                groups.append({"name": label, "documents": members})
        count = len(found)
    context = {
        "form": form,
        "groups": groups,
        "count": count,
        "total": Document.objects.count(),
        "filters_on": filters_on,
        "query": query,
        "today": date.today(),
    }
    partial = request.headers.get("HX-Target") == "document-results"
    return render(request, "garage/_document_results.html" if partial else "garage/documents.html", context)


@login_required
def document_detail(request, pk):
    document = get_object_or_404(
        Document.objects.select_related("record", "policy").prefetch_related("files", "lines"), pk=pk
    )
    pages = document.pages.order_by("number")
    page_count = pages.count()
    text_length = sum(len(t) for t in pages.values_list("text", flat=True))
    try:
        open_page = int(request.GET.get("page", ""))
    except ValueError:
        open_page = None
    pdf = next((f for f in document.files.all() if not f.is_image), None)
    # Words to find inside this document: the pages that have all of them.
    query = request.GET.get("q", "").strip()[:100]
    found = []
    if query:
        q = search.Query(query)
        matching = pages
        for word in q.words:
            matching = matching.filter(folded__contains=word)
        for page in matching[:MAX_FOUND]:
            found.append({
                "number": page.number,
                "snippet": search.highlight(search._snippet(page.text, q.words[0], 220), q.words),
            })
    return render(request, "garage/document_detail.html", {
        "document": document,
        "pages": list(pages) if text_length <= TEXT_SHOWN else [],
        "page_count": page_count,
        "text_length": text_length,
        "open_page": open_page if pdf else None,
        "pdf": pdf,
        "query": query,
        "found": found,
        "max_found": MAX_FOUND,
        "today": date.today(),
        "on_detail": True,
    })


def _papers(*categories, **filters):
    return (
        Document.objects.filter(category__in=categories, **filters)
        .prefetch_related("files")
        .order_by("position", "date", "pk")
    )


@login_required
def documents_insurance(request):
    vehicle = Vehicle.objects.first()
    today = date.today()
    policies = list(
        InsurancePolicy.objects.filter(vehicle=vehicle)
        .prefetch_related("covers", Prefetch("documents", queryset=Document.objects.prefetch_related("files")))
        .order_by("-ends_on", "kind", "pk")
    )
    current = [p for p in policies if p.is_current(today)] or [p for p in policies if p.starts_on > today]
    if not current and policies:  # all in the past: the latest period
        latest = policies[0].ends_on
        current = [p for p in policies if p.ends_on == latest]
    order = {value: i for i, (value, _) in enumerate(InsurancePolicy.Kind.choices)}
    current.sort(key=lambda p: (order[p.kind], p.pk))
    past = [p for p in policies if p not in current]
    premiums = [p.premium for p in current if p.premium is not None]
    return render(request, "garage/documents_insurance.html", {
        "vehicle": vehicle,
        "policies": current,
        "past": past,
        "premium_total": sum(premiums) if premiums else None,
        "deadlines": [d for d in deadlines(vehicle, today) if d.key.startswith("insurance:")],
        "in_car": Document.objects.filter(copies_in_car__gt=0).prefetch_related("files").order_by("category", "position", "pk"),
        "forms": _papers(Document.Category.INSURANCE, policy__isnull=True),
        "today": today,
    })


@login_required
def documents_registration(request):
    vehicle = Vehicle.objects.first()
    specs = {}
    for item in (vehicle.specs or []) if vehicle else []:
        specs.setdefault(item.get("group") or "Γενικά", []).append(item)
    return render(request, "garage/documents_registration.html", {
        "vehicle": vehicle,
        "registration": (vehicle.registration or []) if vehicle else [],
        "specs": specs,
        "first_registration": first_registration(vehicle) if vehicle else None,
        "deadlines": [d for d in deadlines(vehicle) if d.key.startswith("kteo:")],
        "papers": _papers(Document.Category.REGISTRATION, Document.Category.VIN, Document.Category.MATERIAL),
    })

