"""`manage.py import_trips <backup.json>`: store the trips of a backup file
(backups/toyota-trips-*.json). Trips already stored are skipped. Needs the
car, so run `manage.py sync` once first."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from garage.models import SyncRun, Vehicle
from garage.store import store_trips


class Command(BaseCommand):
    help = "Import trips from a backup file."

    def add_arguments(self, parser):
        parser.add_argument("backup", type=Path)

    def handle(self, *args, backup: Path, **options):
        vehicles = list(Vehicle.objects.all()[:2])
        if len(vehicles) != 1:
            raise CommandError("needs exactly one car: run `manage.py sync` first")
        data = json.loads(backup.read_text(encoding="utf-8"))
        raw = [
            trip
            for page in data.get("pages") or []
            for trip in (page.get("payload") or {}).get("trips") or []
        ]
        run = SyncRun.objects.create(trigger=SyncRun.Trigger.IMPORT)
        added = store_trips(vehicles[0], raw)
        run.ok, run.stats, run.finished_at = True, {"in_file": len(raw), "added": added}, timezone.now()
        run.save()
        self.stdout.write(f"{added} new trips of {len(raw)} in the file")
