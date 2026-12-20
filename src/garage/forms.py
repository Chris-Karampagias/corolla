from django import forms

from .models import MaintenanceRule, NotificationRecipient, ServiceRecord


class BasecoatMixin:
    """Basecoat's classes on every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                css = "input"
            elif isinstance(widget, forms.Select):
                css = "select w-full"
            elif isinstance(widget, forms.Textarea):
                css = "textarea w-full"
                widget.attrs.setdefault("rows", 3)
            else:
                css = "input w-full"
            widget.attrs["class"] = css


class ServiceRecordForm(BasecoatMixin, forms.ModelForm):
    class Meta:
        model = ServiceRecord
        fields = [
            "date",
            "odometer_km",
            "kind",
            "includes_oil_change",
            "title",
            "provider",
            "cost",
            "parts_cost",
            "labour_cost",
            "billed_to",
            "notes",
        ]
        widgets = {"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class MaintenanceRuleForm(BasecoatMixin, forms.ModelForm):
    class Meta:
        model = MaintenanceRule
        fields = [
            "name",
            "active",
            "counts_from",
            "interval_km",
            "interval_months",
            "warn_km",
            "warn_days",
            "cost",
            "notes",
        ]

    def clean(self):
        data = super().clean()
        if not data.get("interval_km") and not data.get("interval_months"):
            raise forms.ValidationError("Βάλε χιλιόμετρα, μήνες ή και τα δύο.")
        return data


class RecipientForm(BasecoatMixin, forms.ModelForm):
    class Meta:
        model = NotificationRecipient
        fields = ["email", "name"]
        widgets = {
            "email": forms.EmailInput(attrs={"placeholder": "όνομα@example.com"}),
            "name": forms.TextInput(attrs={"placeholder": "Όνομα (προαιρετικό)"}),
        }


class ClimateForm(BasecoatMixin, forms.Form):
    TEMPERATURES = [(f"{t / 2:.1f}", f"{t / 2:.1f} °C".replace(".", ",")) for t in range(36, 59)]
    DURATIONS = [(10, "10 λεπτά"), (20, "20 λεπτά"), (30, "30 λεπτά")]

    temperature = forms.TypedChoiceField(
        label="Θερμοκρασία", choices=TEMPERATURES, coerce=float, initial="22.0"
    )
    duration = forms.TypedChoiceField(label="Διάρκεια", choices=DURATIONS, coerce=int, initial=10)
    front_defroster = forms.BooleanField(label="Ξεθάμπωμα παρμπρίζ", required=False)
    rear_defogger = forms.BooleanField(label="Ξεθάμπωμα πίσω τζαμιού", required=False)


class AccountForm(BasecoatMixin, forms.ModelForm):
    """The login email: where a password reset link is sent."""

    class Meta:
        from django.contrib.auth import get_user_model

        model = get_user_model()
        fields = ["email"]
        labels = {"email": "Email λογαριασμού"}
        help_texts = {"email": "Εδώ έρχεται ο σύνδεσμος αν ξεχάσεις τον κωδικό."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True


from django.contrib.auth import forms as auth_forms  # noqa: E402


class PasswordChangeForm(BasecoatMixin, auth_forms.PasswordChangeForm):
    pass


class PasswordResetForm(BasecoatMixin, auth_forms.PasswordResetForm):
    pass


class SetPasswordForm(BasecoatMixin, auth_forms.SetPasswordForm):
    pass
