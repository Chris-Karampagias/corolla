"""Maintenance: the history of services with filters, and one record's form."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import BasecoatMixin, ServiceRecordForm
from .models import ServiceRecord, Vehicle
from .store import LOCAL_TZ


class ServiceFilter(BasecoatMixin, forms.Form):
    date_from = forms.DateField(label="Από", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Έως", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    km_min = forms.IntegerField(label="Από", required=False, min_value=0)
    km_max = forms.IntegerField(label="Έως", required=False, min_value=0)
    kind = forms.ChoiceField(label="Είδος", required=False, choices=[("", "Όλα")] + ServiceRecord.Kind.choices)
    oil = forms.ChoiceField(
        label="Αλλαγή λαδιών", required=False,
        choices=[("", "Όλες"), ("yes", "Με αλλαγή λαδιών"), ("no", "Χωρίς αλλαγή λαδιών")],
    )
    title = forms.CharField(label="Τίτλος", required=False)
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
    oil = Q(kind=ServiceRecord.Kind.OIL_CHANGE) | Q(includes_oil_change=True)
    if d["oil"] == "yes":
        records = records.filter(oil)
    elif d["oil"] == "no":
        records = records.exclude(oil)
    filters_on = any(value not in (None, "") for value in d.values())
    return form, records, filters_on


@login_required
def services(request):
    vehicle = Vehicle.objects.first()
    form, records, filters_on = _filtered(request.GET)
    context = {
        "vehicle": vehicle,
        "form": form,
        "records": records,
        "filters_on": filters_on,
        "total": ServiceRecord.objects.count(),
        "cost": records.aggregate(total=Sum("cost"))["total"],
    }
    partial = request.headers.get("HX-Target") == "service-results"
    return render(request, "garage/_service_results.html" if partial else "garage/services.html", context)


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
            return redirect("services")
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
    return redirect("services")
