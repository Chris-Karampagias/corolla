from django.contrib import admin

from . import models


@admin.register(models.Vehicle)
class VehicleAdmin(admin.ModelAdmin):
    list_display = ["__str__", "odometer_km", "fuel_level", "range_km", "last_synced_at"]
    readonly_fields = ["climate_settings", "climate_status"]


@admin.register(models.ServiceRecord)
class ServiceRecordAdmin(admin.ModelAdmin):
    list_display = ["date", "kind", "odometer_km", "includes_oil_change", "cost", "source", "toyota_category"]
    list_filter = ["kind", "source", "includes_oil_change"]


@admin.register(models.Trip)
class TripAdmin(admin.ModelAdmin):
    list_display = ["start_at", "distance_km", "fuel_l", "ev_distance_km", "score"]
    list_filter = ["year", "month"]
    exclude = ["raw"]


@admin.register(models.TelemetrySnapshot)
class TelemetryAdmin(admin.ModelAdmin):
    list_display = ["recorded_at", "odometer_km", "fuel_level", "range_km"]


@admin.register(models.StatusSnapshot)
class StatusAdmin(admin.ModelAdmin):
    list_display = ["recorded_at", "overall_status", "warning_count", "all_locked", "anything_open"]


@admin.register(models.ParkingLocation)
class ParkingLocationAdmin(admin.ModelAdmin):
    list_display = ["recorded_at", "latitude", "longitude"]


@admin.register(models.ToyotaNotification)
class ToyotaNotificationAdmin(admin.ModelAdmin):
    list_display = ["date", "category", "message", "is_read"]
    list_filter = ["category"]


@admin.register(models.SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    list_display = ["started_at", "trigger", "ok", "finished_at"]
    list_filter = ["trigger", "ok"]


@admin.register(models.MaintenanceRule)
class MaintenanceRuleAdmin(admin.ModelAdmin):
    list_display = ["name", "active", "counts_from", "interval_km", "interval_months", "warn_km", "warn_days"]


@admin.register(models.NotificationRecipient)
class NotificationRecipientAdmin(admin.ModelAdmin):
    list_display = ["email", "name", "active"]
    list_editable = ["active"]


@admin.register(models.ReminderNotice)
class ReminderNoticeAdmin(admin.ModelAdmin):
    list_display = ["sent_at", "rule", "level", "ok"]
    list_filter = ["level", "ok"]


@admin.register(models.RemoteCommand)
class RemoteCommandAdmin(admin.ModelAdmin):
    """The command history: read only, it is the record of what was sent."""

    list_display = ["sent_at", "kind", "user", "accepted", "return_code"]
    list_filter = ["kind", "accepted"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class DocumentFileInline(admin.TabularInline):
    model = models.DocumentFile
    extra = 0
    fields = ["position", "file", "content_type", "size"]
    readonly_fields = ["content_type", "size"]


class DocumentLineInline(admin.TabularInline):
    model = models.DocumentLine
    extra = 0
    fields = ["position", "kind", "code", "description", "quantity", "unit_price", "discount", "net", "vat_rate"]


@admin.register(models.Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ["date", "kind", "number", "issuer", "amount", "record"]
    list_filter = ["kind"]
    inlines = [DocumentFileInline, DocumentLineInline]


@admin.register(models.FuelPrice)
class FuelPriceAdmin(admin.ModelAdmin):
    list_display = ("day", "area", "unleaded_95", "fetched_at")
    list_filter = ("area",)
    date_hierarchy = "day"


@admin.register(models.SavedPlace)
class SavedPlaceAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "created_at")
    search_fields = ("name", "address")


@admin.register(models.ServicePrice)
class ServicePriceAdmin(admin.ModelAdmin):
    list_display = ("name", "km", "total", "labour_hours", "dealer", "fetched_at", "changed_at")
    readonly_fields = ("fetched_at", "changed_at", "previous_total")
