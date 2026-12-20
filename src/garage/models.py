"""The car, what Toyota reports about it, and what we record ourselves.

D1 notes: no transactions, at most 100 parameters per query (django-cf sets
that, so bulk_create batches itself), and no date lookups such as __month or
Trunc. That is why Trip keeps its own year and month (Europe/Athens).
"""

import uuid
from decimal import Decimal
from pathlib import PurePath

from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver


class Vehicle(models.Model):
    vin = models.CharField("VIN", max_length=32, unique=True)
    name = models.CharField("Όνομα", max_length=100, blank=True)
    model_name = models.CharField("Μοντέλο", max_length=100, blank=True)
    model_year = models.CharField("Έτος μοντέλου", max_length=10, blank=True)
    first_use = models.DateField("Πρώτη χρήση", null=True, blank=True)

    # Latest values, copied from the newest snapshot for quick display.
    odometer_km = models.FloatField("Χιλιόμετρα", null=True, blank=True)
    fuel_level = models.IntegerField("Καύσιμο %", null=True, blank=True)
    range_km = models.FloatField("Αυτονομία km", null=True, blank=True)
    last_synced_at = models.DateTimeField("Τελευταίος συγχρονισμός", null=True, blank=True)

    # As Toyota returned them on the last sync. Nullable without a default on
    # purpose: D1 cannot rebuild a table other tables point to, and that is
    # what Django does to add a NOT NULL column with a default.
    climate_settings = models.JSONField("Ρυθμίσεις κλιματισμού", null=True, blank=True)
    climate_status = models.JSONField("Κατάσταση κλιματισμού", null=True, blank=True)

    class Meta:
        verbose_name = "Αυτοκίνητο"
        verbose_name_plural = "Αυτοκίνητα"

    def __str__(self):
        return self.name or self.model_name or self.vin


class TelemetrySnapshot(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="telemetry")
    recorded_at = models.DateTimeField("Χρόνος μέτρησης")
    odometer_km = models.FloatField("Χιλιόμετρα", null=True)
    fuel_level = models.IntegerField("Καύσιμο %", null=True)
    range_km = models.FloatField("Αυτονομία km", null=True)

    class Meta:
        verbose_name = "Μέτρηση τηλεμετρίας"
        verbose_name_plural = "Τηλεμετρία"
        ordering = ["-recorded_at"]
        constraints = [
            models.UniqueConstraint(fields=["vehicle", "recorded_at"], name="uniq_telemetry_time"),
        ]


class StatusSnapshot(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="statuses")
    recorded_at = models.DateTimeField("Χρόνος")
    overall_status = models.CharField("Κατάσταση", max_length=40, blank=True)
    warning_count = models.IntegerField("Προειδοποιήσεις", default=0)
    all_locked = models.BooleanField("Όλα κλειδωμένα", null=True)
    anything_open = models.BooleanField("Κάτι ανοιχτό", null=True)
    warnings = models.JSONField("Λυχνίες", default=list, blank=True)
    doors = models.JSONField("Πόρτες", default=dict, blank=True)
    windows = models.JSONField("Παράθυρα", default=dict, blank=True)
    lights = models.JSONField("Φώτα", default=dict, blank=True)

    class Meta:
        verbose_name = "Κατάσταση"
        verbose_name_plural = "Καταστάσεις"
        ordering = ["-recorded_at"]
        constraints = [
            models.UniqueConstraint(fields=["vehicle", "recorded_at"], name="uniq_status_time"),
        ]


class ParkingLocation(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="locations")
    recorded_at = models.DateTimeField("Χρόνος")
    latitude = models.FloatField("Πλάτος")
    longitude = models.FloatField("Μήκος")

    class Meta:
        verbose_name = "Θέση στάθμευσης"
        verbose_name_plural = "Θέσεις στάθμευσης"
        ordering = ["-recorded_at"]
        constraints = [
            models.UniqueConstraint(fields=["vehicle", "recorded_at"], name="uniq_location_time"),
        ]


class RecordedTrips(models.Manager):
    """Toyota's own trips, without the estimates."""

    def get_queryset(self):
        return super().get_queryset().filter(estimated=False)


class Trip(models.Model):
    """A trip from Toyota, or an estimate: one per day without trips, for the
    km the odometer shows but Toyota has no trip for (manage.py estimate_gap).
    `objects` has Toyota's trips only (lists, maps, places); `counted` adds the
    estimates, for the totals (statistics, the overview, the forecast)."""

    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="trips")
    toyota_id = models.CharField("Toyota id", max_length=64, unique=True)
    start_at = models.DateTimeField("Αναχώρηση")
    end_at = models.DateTimeField("Άφιξη")
    year = models.PositiveSmallIntegerField("Έτος")
    month = models.PositiveSmallIntegerField("Μήνας")

    distance_km = models.FloatField("Απόσταση km")
    duration_s = models.PositiveIntegerField("Διάρκεια (s)")
    average_speed_kmh = models.FloatField("Μέση ταχύτητα", null=True)
    fuel_l = models.FloatField("Καύσιμο (l)", null=True)
    ev_distance_km = models.FloatField("Ηλεκτρικά km", null=True)
    ev_duration_s = models.PositiveIntegerField("Ηλεκτρικός χρόνος (s)", null=True)

    score = models.PositiveSmallIntegerField("Βαθμολογία", null=True)
    score_acceleration = models.PositiveSmallIntegerField("Επιτάχυνση", null=True)
    score_braking = models.PositiveSmallIntegerField("Φρενάρισμα", null=True)
    score_constant_speed = models.PositiveSmallIntegerField("Σταθερή ταχύτητα", null=True)

    start_lat = models.FloatField(null=True)
    start_lon = models.FloatField(null=True)
    end_lat = models.FloatField(null=True)
    end_lon = models.FloatField(null=True)

    raw = models.JSONField("Δεδομένα Toyota", default=dict)
    estimated = models.BooleanField(
        "Εκτίμηση", default=False, db_default=False,
        help_text="Χιλιόμετρα χωρίς διαδρομή από την Toyota, από το οδόμετρο και τους μέσους όρους.",
    )

    objects = RecordedTrips()
    counted = models.Manager()

    class Meta:
        verbose_name = "Διαδρομή"
        verbose_name_plural = "Διαδρομές"
        ordering = ["-start_at"]
        indexes = [models.Index(fields=["vehicle", "year", "month"], name="trip_month_idx")]

    @property
    def consumption_l_100km(self):
        if self.fuel_l is None or not self.distance_km:
            return None
        return self.fuel_l / self.distance_km * 100

    @property
    def ev_share(self):
        if self.ev_distance_km is None or not self.distance_km:
            return None
        return self.ev_distance_km / self.distance_km



class RemoteCommand(models.Model):
    """Every command sent to the car from the app: who, what, and Toyota's answer."""

    class Kind(models.TextChoices):
        LOCK = "lock", "Κλείδωμα"
        UNLOCK = "unlock", "Ξεκλείδωμα"
        TRUNK_LOCK = "trunk-lock", "Κλείδωμα πορτμπαγκάζ"
        TRUNK_UNLOCK = "trunk-unlock", "Ξεκλείδωμα πορτμπαγκάζ"
        HAZARD_ON = "hazard-on", "Άναμμα αλάρμ"
        HAZARD_OFF = "hazard-off", "Σβήσιμο αλάρμ"
        BUZZER = "buzzer", "Βομβητής"
        FIND = "find", "Εύρεση αυτοκινήτου"
        CLIMATE_START = "climate-start", "Έναρξη κλιματισμού"
        CLIMATE_STOP = "climate-stop", "Διακοπή κλιματισμού"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="commands")
    user = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True)
    sent_at = models.DateTimeField("Στάλθηκε", auto_now_add=True)
    kind = models.CharField("Εντολή", max_length=20, choices=Kind.choices)
    accepted = models.BooleanField("Η Toyota τη δέχτηκε", default=False)
    return_code = models.CharField("Κωδικός", max_length=20, blank=True)
    error = models.TextField("Σφάλμα", blank=True)

    class Meta:
        verbose_name = "Εντολή"
        verbose_name_plural = "Εντολές"
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.sent_at:%Y-%m-%d %H:%M}"


class TripRoute(models.Model):
    """A trip's GPS route from Toyota's trip detail: [[lat, lon, ev], ...],
    ev 1 where the car drove on electricity. Empty when Toyota had none."""

    trip = models.OneToOneField(Trip, on_delete=models.CASCADE, primary_key=True, related_name="route")
    points = models.JSONField("Σημεία", default=list)
    fetched_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Διαδρομή στον χάρτη"
        verbose_name_plural = "Διαδρομές στον χάρτη"


class FuelPrice(models.Model):
    """The average price of unleaded 95 in one prefecture on one day.

    From the daily bulletin of the Παρατηρητήριο Τιμών Υγρών Καυσίμων. A day
    without a bulletin is kept with no price, so it is not asked for again.
    """

    day = models.DateField("Ημέρα")
    area = models.CharField("Νομός", max_length=60)
    unleaded_95 = models.DecimalField("Αμόλυβδη 95 (€/l)", max_digits=5, decimal_places=3, null=True)
    fetched_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-day"]
        constraints = [models.UniqueConstraint(fields=["day", "area"], name="fuel_price_day_area")]
        verbose_name = "Τιμή βενζίνης"
        verbose_name_plural = "Τιμές βενζίνης"

    def __str__(self):
        return f"{self.day:%d/%m/%Y} {self.area}: {self.unleaded_95}"


class ServicePrice(models.Model):
    """What one scheduled service costs, by Toyota Hellas' service cost
    calculator (local.toyota.gr) for one model at one dealer: the parts at
    Toyota's highest retail prices, the labour at that dealer's rate."""

    model_code = models.CharField("Κωδικός μοντέλου", max_length=20)
    dealer_id = models.CharField("Κωδικός συνεργείου", max_length=10)
    dealer = models.CharField("Συνεργείο", max_length=120)
    service_id = models.CharField(max_length=30)
    name = models.CharField("Service", max_length=120)
    km = models.PositiveIntegerField("Χιλιόμετρα")
    years = models.PositiveSmallIntegerField("Χρόνια", null=True)
    parts = models.JSONField("Ανταλλακτικά", default=list)  # [{code, description, quantity, price}]
    labour_hours = models.DecimalField("Εργατοώρες", max_digits=6, decimal_places=2, null=True)
    labour = models.DecimalField("Εργασία (€)", max_digits=8, decimal_places=2, null=True)
    parts_total = models.DecimalField("Ανταλλακτικά (€)", max_digits=8, decimal_places=2, null=True)
    vat = models.DecimalField("ΦΠΑ (€)", max_digits=8, decimal_places=2, null=True)
    total = models.DecimalField("Σύνολο με ΦΠΑ (€)", max_digits=8, decimal_places=2)
    previous_total = models.DecimalField("Προηγούμενο σύνολο (€)", max_digits=8, decimal_places=2, null=True)
    changed_at = models.DateTimeField("Άλλαξε", null=True)
    fetched_at = models.DateTimeField("Ενημερώθηκε")

    class Meta:
        ordering = ["km"]
        constraints = [
            models.UniqueConstraint(fields=["model_code", "dealer_id", "km"], name="service_price_model_dealer_km")
        ]
        verbose_name = "Τιμή service Toyota"
        verbose_name_plural = "Τιμές service Toyota"

    def __str__(self):
        return f"{self.name}: {self.total} €"


class Place(models.Model):
    """The name of a frequent place (reverse geocoding, cached).
    `key` is the place's cell on a ~300 m grid."""

    key = models.CharField(max_length=32, unique=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    name = models.CharField("Όνομα", max_length=200, blank=True)
    area = models.CharField("Περιοχή", max_length=200, blank=True)
    looked_up_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Μέρος"
        verbose_name_plural = "Μέρη"

    def __str__(self):
        return self.name or self.key


class SavedPlace(models.Model):
    """A destination named by the owner («Σπίτι», «Δουλειά»), to find it with
    search and navigate there. A trip that ends within RADIUS_M of it gets
    its name (garage.places)."""

    name = models.CharField("Όνομα", max_length=80)
    latitude = models.FloatField()
    longitude = models.FloatField()
    address = models.CharField("Διεύθυνση", max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Αποθηκευμένος προορισμός"
        verbose_name_plural = "Αποθηκευμένοι προορισμοί"

    def __str__(self):
        return self.name


class ServiceRecord(models.Model):
    class Kind(models.TextChoices):
        SERVICE = "service", "Service"
        OIL_CHANGE = "oil_change", "Αλλαγή λαδιών"
        CHECK = "check", "Έλεγχος"
        REPAIR = "repair", "Επισκευή / εγγύηση"
        TIRES = "tires", "Ελαστικά"
        PARTS = "parts", "Ανταλλακτικά / αξεσουάρ"
        PURCHASE = "purchase", "Αγορά αυτοκινήτου"
        DELIVERY = "delivery", "Παράδοση"
        OTHER = "other", "Άλλο"

    class Source(models.TextChoices):
        MANUAL = "manual", "Καταχώρηση"
        TOYOTA = "toyota", "Toyota"

    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="services")
    date = models.DateField("Ημερομηνία")
    odometer_km = models.PositiveIntegerField("Χιλιόμετρα", null=True, blank=True)
    kind = models.CharField("Είδος", max_length=20, choices=Kind.choices, default=Kind.SERVICE)
    title = models.CharField("Τίτλος", max_length=200, blank=True)
    includes_oil_change = models.BooleanField("Περιλαμβάνει αλλαγή λαδιών", default=False)
    cost = models.DecimalField("Κόστος €", max_digits=8, decimal_places=2, null=True, blank=True)
    provider = models.CharField("Συνεργείο", max_length=200, blank=True)
    notes = models.TextField("Σημειώσεις", blank=True)

    source = models.CharField("Πηγή", max_length=10, choices=Source.choices, default=Source.MANUAL)
    toyota_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    toyota_category = models.CharField("Κατηγορία Toyota", max_length=20, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Service / εργασία"
        verbose_name_plural = "Service και εργασίες"
        ordering = ["-date", "-odometer_km"]

    def __str__(self):
        return f"{self.date} · {self.get_kind_display()}"

    @property
    def counts_as_oil_change(self):
        return self.kind == self.Kind.OIL_CHANGE or self.includes_oil_change


class Document(models.Model):
    """A paper behind a record: an invoice, a receipt, a work order."""

    class Kind(models.TextChoices):
        INVOICE = "invoice", "Τιμολόγιο"
        RECEIPT = "receipt", "Απόδειξη"
        PAYMENT = "payment", "Απόδειξη είσπραξης"
        WORK_ORDER = "work_order", "Εντολή εργασίας"
        DELIVERY_NOTE = "delivery_note", "Δελτίο αποστολής"
        OTHER = "other", "Άλλο"

    record = models.ForeignKey(ServiceRecord, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField("Είδος", max_length=20, choices=Kind.choices)
    date = models.DateField("Ημερομηνία")
    number = models.CharField("Αριθμός", max_length=60, blank=True)
    issuer = models.CharField("Εκδότης", max_length=200, blank=True)
    amount = models.DecimalField("Σύνολο €", max_digits=10, decimal_places=2, null=True, blank=True)
    odometer_km = models.PositiveIntegerField("Χιλιόμετρα", null=True, blank=True)
    notes = models.TextField("Σημειώσεις", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Έγγραφο"
        verbose_name_plural = "Έγγραφα"
        ordering = ["date", "pk"]

    def __str__(self):
        return f"{self.get_kind_display()} {self.number}".strip()

    @property
    def has_prices(self):
        return any(line.net is not None for line in self.lines.all())

    @property
    def net_total(self):
        return sum((line.net for line in self.lines.all() if line.net is not None), start=Decimal(0))


def _document_path(instance, filename):
    """A random name: the bucket keys say nothing about what is inside."""
    return f"documents/{uuid.uuid4().hex}{PurePath(filename).suffix.lower()}"


class DocumentFile(models.Model):
    """One page (a photo or a PDF) of a document, kept in R2."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="files")
    file = models.FileField("Αρχείο", upload_to=_document_path, max_length=200)
    position = models.PositiveSmallIntegerField("Σελίδα", default=1)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Αρχείο εγγράφου"
        verbose_name_plural = "Αρχεία εγγράφων"
        ordering = ["position", "pk"]

    @property
    def is_image(self):
        return self.content_type.startswith("image/")


class DocumentLine(models.Model):
    """A line of an invoice or receipt. Amounts as printed; net is after the
    discount and before VAT."""

    class Kind(models.TextChoices):
        LABOUR = "labour", "Εργασία"
        PART = "part", "Ανταλλακτικό"
        OTHER = "other", "Άλλο"

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField(default=1)
    kind = models.CharField("Είδος", max_length=10, choices=Kind.choices, default=Kind.PART)
    code = models.CharField("Κωδικός", max_length=40, blank=True)
    description = models.CharField("Περιγραφή", max_length=200)
    quantity = models.DecimalField("Ποσότητα", max_digits=10, decimal_places=3, null=True, blank=True)
    unit_price = models.DecimalField("Τιμή μονάδας €", max_digits=10, decimal_places=2, null=True, blank=True)
    discount = models.DecimalField("Έκπτωση €", max_digits=10, decimal_places=2, null=True, blank=True)
    net = models.DecimalField("Αξία €", max_digits=10, decimal_places=2, null=True, blank=True)
    vat_rate = models.DecimalField("ΦΠΑ %", max_digits=5, decimal_places=2, null=True, blank=True)

    class Meta:
        verbose_name = "Γραμμή εγγράφου"
        verbose_name_plural = "Γραμμές εγγράφων"
        ordering = ["position", "pk"]

    def __str__(self):
        return self.description

    @property
    def quantity_display(self):
        """1.000 as 1, 0.500 as 0,5."""
        if self.quantity is None:
            return ""
        return f"{self.quantity.normalize():f}".replace(".", ",")


class ToyotaNotification(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="notifications")
    toyota_id = models.CharField(max_length=64, unique=True)
    date = models.DateTimeField("Ημερομηνία")
    category = models.CharField("Κατηγορία", max_length=60, blank=True)
    type = models.CharField("Τύπος", max_length=30, blank=True)
    message = models.TextField("Μήνυμα")
    is_read = models.BooleanField("Διαβασμένη", default=False)

    class Meta:
        verbose_name = "Ειδοποίηση Toyota"
        verbose_name_plural = "Ειδοποιήσεις Toyota"
        ordering = ["-date"]


class SyncRun(models.Model):
    class Trigger(models.TextChoices):
        CRON = "cron", "Αυτόματος"
        MANUAL = "manual", "Χειροκίνητος"
        IMPORT = "import", "Εισαγωγή"

    started_at = models.DateTimeField("Έναρξη", auto_now_add=True)
    finished_at = models.DateTimeField("Λήξη", null=True, blank=True)
    trigger = models.CharField("Αφορμή", max_length=10, choices=Trigger.choices)
    ok = models.BooleanField("Επιτυχία", null=True)
    error = models.TextField("Σφάλμα", blank=True)
    stats = models.JSONField("Αποτελέσματα", default=dict, blank=True)

    class Meta:
        verbose_name = "Συγχρονισμός"
        verbose_name_plural = "Συγχρονισμοί"
        ordering = ["-started_at"]


class MaintenanceRule(models.Model):
    """Something due every N km and/or every N months, counted from the
    latest record of `counts_from`. Whichever limit comes first wins."""

    class CountsFrom(models.TextChoices):
        OIL_CHANGE = "oil_change", "Την τελευταία αλλαγή λαδιών"
        SERVICE = "service", "Το τελευταίο service"

    name = models.CharField("Όνομα", max_length=100)
    active = models.BooleanField("Ενεργός", default=True)
    counts_from = models.CharField(
        "Μετράει από", max_length=20, choices=CountsFrom.choices, default=CountsFrom.SERVICE
    )
    interval_km = models.PositiveIntegerField("Κάθε (km)", null=True, blank=True)
    interval_months = models.PositiveSmallIntegerField("Κάθε (μήνες)", null=True, blank=True)
    warn_km = models.PositiveIntegerField("Ειδοποίηση πριν (km)", default=1000)
    warn_days = models.PositiveSmallIntegerField("Ειδοποίηση πριν (ημέρες)", default=30)
    cost = models.DecimalField(
        "Κόστος κάθε φορά (€)", max_digits=8, decimal_places=2, null=True, blank=True,
        help_text="Για την εκτίμηση των εξόδων. Τα service της Toyota παίρνουν την τιμή τους από τον "
                  "τιμοκατάλογο. Για τα λάδια, αν μείνει άδειο, μετράει η τιμή της Toyota για λάδι, φίλτρο "
                  "και φλάντζα κάρτερ, με μισή ώρα εργασία.",
    )
    notes = models.TextField("Σημειώσεις", blank=True)

    class Meta:
        verbose_name = "Κανόνας συντήρησης"
        verbose_name_plural = "Κανόνες συντήρησης"
        ordering = ["name"]

    def __str__(self):
        return self.name


class NotificationRecipient(models.Model):
    email = models.EmailField("Email", unique=True)
    name = models.CharField("Όνομα", max_length=100, blank=True)
    active = models.BooleanField("Ενεργός", default=True)

    class Meta:
        verbose_name = "Παραλήπτης ειδοποιήσεων"
        verbose_name_plural = "Παραλήπτες ειδοποιήσεων"
        ordering = ["email"]

    def __str__(self):
        return f"{self.name} <{self.email}>" if self.name else self.email


class ReminderNotice(models.Model):
    """One email about one rule at one level, so it is sent once: again only
    after a new service (new baseline) or when it becomes overdue."""

    class Level(models.TextChoices):
        SOON = "soon", "Πλησιάζει"
        OVERDUE = "overdue", "Έχει περάσει"

    rule = models.ForeignKey(MaintenanceRule, on_delete=models.CASCADE, related_name="notices")
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="notices")
    baseline = models.CharField("Βάση", max_length=40)
    level = models.CharField("Επίπεδο", max_length=10, choices=Level.choices)
    sent_at = models.DateTimeField("Στάλθηκε", auto_now_add=True)
    recipients = models.JSONField("Παραλήπτες", default=list)
    ok = models.BooleanField("Επιτυχία", default=True)
    error = models.TextField("Σφάλμα", blank=True)

    class Meta:
        verbose_name = "Ειδοποίηση που στάλθηκε"
        verbose_name_plural = "Ειδοποιήσεις που στάλθηκαν"
        ordering = ["-sent_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "vehicle", "baseline", "level"], name="uniq_notice"
            ),
        ]


@receiver(post_delete, sender=DocumentFile)
def _delete_stored_file(sender, instance, **kwargs):
    """The file goes with its row (also when a record or document is deleted)."""
    if instance.file:
        instance.file.storage.delete(instance.file.name)


class VectorField(models.Field):
    """A pgvector column, written from a list of floats (the extension is
    enabled by the migration that adds the first one)."""

    description = "Vector"

    def __init__(self, *args, dimensions=None, **kwargs):
        self.dimensions = dimensions
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        kwargs["dimensions"] = self.dimensions
        return name, path, args, kwargs

    def db_type(self, connection):
        return f"vector({self.dimensions})"

    def get_prep_value(self, value):
        if value is None or isinstance(value, str):
            return value
        return "[" + ",".join(f"{float(x):.7g}" for x in value) + "]"

    def get_placeholder(self, value, compiler, connection):
        return "%s::vector"

    def from_db_value(self, value, expression, connection):
        if not value:
            return None
        return [float(x) for x in value.strip("[]").split(",")]


class SearchEmbedding(models.Model):
    """One thing the search box can find by meaning (garage.semantic): what
    it shows and links to, the text that was embedded and its vector."""

    key = models.CharField(max_length=120, unique=True)  # e.g. "record:12", "page:home"
    icon = models.CharField(max_length=30)
    title = models.CharField(max_length=300)
    subtitle = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=500)
    text = models.TextField()
    digest = models.CharField(max_length=40)  # of the text, to embed again only what changed
    embedding = VectorField(dimensions=1024)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.key
