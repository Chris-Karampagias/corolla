"""Maintenance: an overview, the scheduled services ahead with Toyota's prices,
the history of services with filters, and one record's form."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Prefetch, Q, Sum, Value
from django.db.models.functions import Replace, Upper
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import planned, service_prices
from .forms import BasecoatMixin, ServiceRecordForm
from .models import Document, DocumentFile, DocumentLine, InsurancePolicy, ServiceRecord, Vehicle
from .r2 import R2Storage
from .reminders import evaluate_all
from .store import LOCAL_TZ


class ServiceFilter(BasecoatMixin, forms.Form):
    date_from = forms.DateField(label="Από", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Έως", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    km_min = forms.IntegerField(label="Από", required=False, min_value=0)
    km_max = forms.IntegerField(label="Έως", required=False, min_value=0)
    kind = forms.ChoiceField(label="Ενέργεια", required=False, choices=[("", "Όλες")] + ServiceRecord.Kind.choices)
    oil = forms.ChoiceField(
        label="Αλλαγή λαδιών", required=False,
        choices=[("", "Όλες"), ("yes", "Με αλλαγή λαδιών"), ("no", "Χωρίς αλλαγή λαδιών")],
    )
    part = forms.CharField(label="Κωδικός ανταλλακτικού", required=False)
    title = forms.CharField(label="Περιγραφή", required=False)
    paid = forms.ChoiceField(
        label="Ποιος πλήρωσε", required=False,
        choices=[("", "Όλοι"), ("us", "Εμείς"), ("other", "Τιμολογήθηκε σε άλλον")],
    )
    provider = forms.CharField(label="Συνεργείο", required=False)
    notes = forms.CharField(label="Σημειώσεις", required=False)
    cost_min = forms.DecimalField(label="Από", required=False, min_value=0)
    cost_max = forms.DecimalField(label="Έως", required=False, min_value=0)
    source = forms.ChoiceField(label="Πηγή", required=False, choices=[("", "Όλες")] + ServiceRecord.Source.choices)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field, (forms.IntegerField, forms.DecimalField)):
                field.widget.attrs.update({"inputmode": "decimal", "placeholder": "—", "step": "any"})
            elif isinstance(field, forms.CharField):
                field.widget.attrs["placeholder"] = "Περιέχει…"
        self.fields["part"].widget.attrs.update(
            {"placeholder": "Κωδικός ανταλλακτικού", "autocomplete": "off", "class": "input pl-9"}
        )


def _plain_code(text):
    """A part code without case, spaces, dashes or dots: «90915-yzzd3» = «90915YZZD3»."""
    return "".join(c for c in text.upper() if c not in " -./")


def part_lines(code):
    """The invoice lines whose part code contains `code`, written any way."""
    plain = Upper("code")
    for mark in (" ", "-", ".", "/"):
        plain = Replace(plain, Value(mark), Value(""))
    return DocumentLine.objects.annotate(plain_code=plain).filter(plain_code__contains=_plain_code(code))


def _filtered(data):
    records = ServiceRecord.objects.all()
    form = ServiceFilter(data)
    if not form.is_valid():
        return form, records, False
    d = form.cleaned_data
    for field, lookup, value in (
        ("date", "gte", d["date_from"]),
        ("date", "lte", d["date_to"]),
        ("odometer_km", "gte", d["km_min"]),
        ("odometer_km", "lte", d["km_max"]),
        ("cost", "gte", d["cost_min"]),
        ("cost", "lte", d["cost_max"]),
        ("kind", "exact", d["kind"] or None),
        ("source", "exact", d["source"] or None),
        ("title", "icontains", d["title"] or None),
        ("provider", "icontains", d["provider"] or None),
        ("notes", "icontains", d["notes"] or None),
    ):
        if value is not None:
            records = records.filter(**{f"{field}__{lookup}": value})
    if d["part"] and _plain_code(d["part"]):
        records = records.filter(pk__in=part_lines(d["part"]).values("document__record"))
    oil = Q(kind=ServiceRecord.Kind.OIL_CHANGE) | Q(includes_oil_change=True)
    if d["paid"] == "us":
        records = records.filter(billed_to="")
    elif d["paid"] == "other":
        records = records.exclude(billed_to="")
    if d["oil"] == "yes":
        records = records.filter(oil)
    elif d["oil"] == "no":
        records = records.exclude(oil)
    filters_on = any(value not in (None, "") for value in d.values())
    return form, records, filters_on


def _with_parts(records, form):
    """The records to list; with a part code filter, each one also gets the
    invoice lines that matched it (`matched_parts`)."""
    # An aggregate drops Meta.ordering, so the order is given again.
    records = list(records.annotate(document_count=Count("documents")).order_by("-date", "-odometer_km"))
    code = form.cleaned_data.get("part") if form.is_valid() else ""
    if code and _plain_code(code):
        matched = {}
        for line in part_lines(code).select_related("document").order_by("document__date", "position"):
            matched.setdefault(line.document.record_id, []).append(line)
        for record in records:
            record.matched_parts = matched.get(record.pk, [])
    return records


def _header(vehicle) -> dict:
    """What every tab shows on top: the next service and oil change."""
    dues = evaluate_all(vehicle) if vehicle else []
    return {"vehicle": vehicle, "dues": dues, "pace": dues[0].pace if dues else None}


@login_required
def services(request):
    """Overview: what was spent, the last service, the next one and its cost."""
    vehicle = Vehicle.objects.first()
    context = _header(vehicle)
    records = ServiceRecord.objects.all()
    running = records.exclude(kind=ServiceRecord.Kind.PURCHASE)
    purchase = records.filter(kind=ServiceRecord.Kind.PURCHASE).order_by("date").first()
    ahead = planned.planned(vehicle, context["pace"]) if vehicle else []
    spent = running.aggregate(total=Sum("cost"))["total"]
    kinds = dict(ServiceRecord.Kind.choices)
    driven = (
        vehicle.odometer_km - purchase.odometer_km
        if vehicle and vehicle.odometer_km and purchase and purchase.odometer_km is not None
        else None
    )
    policies = InsurancePolicy.objects.filter(vehicle=vehicle)
    insurance = policies.aggregate(total=Sum("premium"))["total"]
    context |= {
        "spent": spent,
        "insurance": insurance,
        "insurance_count": policies.exclude(premium=None).count(),
        "with_insurance": (spent or 0) + insurance if insurance else None,
        "records_count": records.count(),
        "documents_count": Document.objects.count(),
        "driven": driven,
        "per_km": float(spent) / driven if spent and driven else None,
        "last_service": records.filter(kind=ServiceRecord.Kind.SERVICE).order_by("-date").first(),
        "next_planned": ahead[0] if ahead else None,
        "year_cost": planned.total(ahead, 365, oil=planned.oil_changes(vehicle, context["pace"], ahead)),
        "recent": running.annotate(document_count=Count("documents")).order_by("-date", "-odometer_km")[:4],
        "by_kind": [
            row | {"label": kinds.get(row["kind"], row["kind"])}
            for row in running.exclude(cost__isnull=True).exclude(cost=0).values("kind")
            .annotate(total=Sum("cost"), count=Count("id")).order_by("-total")
        ],
    }
    return render(request, "garage/services_overview.html", context)


@login_required
def services_planned(request):
    """The scheduled services ahead, with Toyota's prices."""
    vehicle = Vehicle.objects.first()
    context = _header(vehicle)
    ahead = planned.planned(vehicle, context["pace"]) if vehicle else []
    oil = planned.oil_changes(vehicle, context["pace"], ahead)
    rule = planned.oil_rule()
    oil_cost, oil_source = planned.oil_change_cost(rule)
    prices = service_prices.price_list()
    today = timezone.now().astimezone(LOCAL_TZ).date()

    def within(day, days):
        return day is not None and (day - today).days <= days

    context |= {
        "planned": ahead,
        "rows": planned.with_oil(ahead, oil, today),
        "last_km": ahead[-1].price.km if ahead else None,
        "year_cost": planned.total(ahead, 365, today, oil),
        "five_years_cost": planned.total(ahead, 5 * 365, today, oil),
        "five_years_services": sum(1 for i in ahead if i.estimate and within(i.estimate.day, 5 * 365)),
        "five_years_oil": sum(1 for o in oil if within(o.day, 5 * 365)),
        "oil_rule": rule,
        "oil_cost": oil_cost,
        "oil_source": oil_source,
        "fetched_at": max((p.fetched_at for p in prices), default=None),
        "dealer": prices[0].dealer if prices else "",
        "every_days": service_prices.EVERY_DAYS,
    }
    return render(request, "garage/services_planned.html", context)


@login_required
def services_history(request):
    vehicle = Vehicle.objects.first()
    form, records, filters_on = _filtered(request.GET)
    partial = request.headers.get("HX-Target") == "service-results"
    # The filters only redraw the list; the expected days are for the full page.
    context = {"vehicle": vehicle} if partial else _header(vehicle)
    context |= {
        "form": form,
        "records": _with_parts(records, form),
        "filters_on": filters_on,
        "total": ServiceRecord.objects.count(),
        # The purchase of the car is not a running cost.
        "cost": records.exclude(kind=ServiceRecord.Kind.PURCHASE).aggregate(total=Sum("cost"))["total"],
        "has_purchase": records.filter(kind=ServiceRecord.Kind.PURCHASE, cost__isnull=False).exists(),
    }
    return render(request, "garage/_service_results.html" if partial else "garage/services_history.html", context)


@login_required
def service_edit(request, pk=None):
    vehicle = Vehicle.objects.first()
    record = get_object_or_404(ServiceRecord, pk=pk) if pk else None
    if not vehicle:
        return redirect("services")
    if request.method == "POST":
        form = ServiceRecordForm(request.POST, instance=record)
        if form.is_valid():
            saved = form.save(commit=False)
            if not record:
                saved.vehicle = vehicle
            saved.save()
            messages.success(request, "Η καταχώρηση αποθηκεύτηκε." if record else "Η νέα καταχώρηση αποθηκεύτηκε.")
            return redirect("service-detail", saved.pk)
    else:
        initial = {"date": timezone.now().astimezone(LOCAL_TZ).date()}
        if vehicle.odometer_km and not record:
            initial["odometer_km"] = round(vehicle.odometer_km)
        form = ServiceRecordForm(instance=record, initial=None if record else initial)
    return render(request, "garage/service_form.html", {"form": form, "record": record})


@login_required
@require_POST
def service_delete(request, pk):
    record = get_object_or_404(ServiceRecord, pk=pk, source=ServiceRecord.Source.MANUAL)
    record.delete()
    messages.success(request, "Η καταχώρηση διαγράφηκε.")
    return redirect("services-history")


@login_required
def service_detail(request, pk):
    record = get_object_or_404(
        ServiceRecord.objects.prefetch_related(
            Prefetch("documents", queryset=Document.objects.prefetch_related("files", "lines"))
        ),
        pk=pk,
    )
    return render(request, "garage/service_detail.html", {"record": record})


@login_required
def document_file(request, pk):
    """A page of a document, only for a logged-in user: from R2 through a
    link that expires in a few minutes, locally straight from the folder."""
    page = get_object_or_404(DocumentFile, pk=pk)
    storage = page.file.storage
    if isinstance(storage, R2Storage):
        return redirect(storage.url(page.file.name))
    response = FileResponse(page.file.open("rb"), content_type=page.content_type or None)
    response["Cache-Control"] = "private, max-age=300"
    return response


@login_required
@require_POST
def document_delete(request, pk):
    document = get_object_or_404(Document, pk=pk)
    record_pk = document.record_id
    document.delete()
    messages.success(request, "Το έγγραφο διαγράφηκε.")
    if record_pk and request.POST.get("next") != "documents":
        return redirect("service-detail", record_pk)
    return redirect("documents")
