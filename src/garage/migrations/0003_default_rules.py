from django.db import migrations

RULES = [
    {
        "name": "Αλλαγή λαδιών",
        "counts_from": "oil_change",
        "interval_km": 7500,
        "interval_months": None,
        "warn_km": 1000,
        "warn_days": 30,
        "notes": "Δική μας επιλογή: κάθε 7.500 km από την τελευταία αλλαγή λαδιών.",
    },
    {
        "name": "Service Toyota",
        "counts_from": "service",
        "interval_km": 15000,
        "interval_months": 12,
        "warn_km": 1000,
        "warn_days": 30,
        "notes": "Πρόγραμμα Toyota για Ευρώπη: 15.000 km ή 12 μήνες, ό,τι έρθει πρώτο. "
        "Να επιβεβαιωθεί από το βιβλιάριο service.",
    },
]


def add_rules(apps, schema_editor):
    rule_model = apps.get_model("garage", "MaintenanceRule")
    for rule in RULES:
        rule_model.objects.get_or_create(name=rule["name"], defaults=rule)


def remove_rules(apps, schema_editor):
    rule_model = apps.get_model("garage", "MaintenanceRule")
    rule_model.objects.filter(name__in=[r["name"] for r in RULES]).delete()


class Migration(migrations.Migration):
    dependencies = [("garage", "0002_reminders_climate")]
    operations = [migrations.RunPython(add_rules, remove_rules)]
