"""Records with their documents (scans and invoice lines) from a JSON file.

    python manage.py import_documents /import/documents.json [--dry-run]

The file is a list of entries:

    {"record": {"match": {"date": "2026-01-15", "source": "toyota", "kind": "service"}},
     "update": {"provider": "...", "cost": "0"},
     "documents": [{"kind": "invoice", "date": "2026-01-15", "number": "...",
                    "issuer": "...", "amount": "120.00", "odometer_km": 15000, "notes": "...",
                    "files": ["page-1.jpg", {"path": "page-2.jpg", "rotate": 90}],
                    "lines": [{"kind": "part", "code": "...", "description": "...",
                               "quantity": "1", "unit_price": "10.00", "discount": "2.00",
                               "net": "8.00", "vat_rate": "24"}]}]}

"record" is either {"match": {...}}, an existing record, or {"create": {...}},
a manual record found by date, kind and title or else created. "update" sets
fields on the record. File paths are relative to the JSON file. A document the
record already has (same kind and number, or same kind and date without a
number) is skipped, so the import can run again.
"""

import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from garage.documents import attach, prepared
from garage.models import Document, DocumentLine, ServiceRecord, Vehicle


class _DryRun(Exception):
    pass


class Command(BaseCommand):
    help = "Καταχωρήσεις με έγγραφα (αρχεία και γραμμές τιμολογίου) από αρχείο JSON."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true", help="Έλεγχος χωρίς αποθήκευση.")

    def handle(self, path, dry_run, **options):
        source = Path(path)
        entries = json.loads(source.read_text(encoding="utf-8"))
        vehicle = Vehicle.objects.first()
        if not vehicle:
            raise CommandError("Δεν υπάρχει αυτοκίνητο ακόμα: τρέξε πρώτα τον συγχρονισμό.")
        for entry in entries:
            for spec in entry.get("documents", []):
                for page in spec.get("files", []):
                    file = source.parent / (page["path"] if isinstance(page, dict) else page)
                    if not file.is_file():
                        raise CommandError(f"Λείπει το αρχείο {file.name}.")

        self.stored = []
        try:
            with transaction.atomic():
                for entry in entries:
                    record = self._record(entry, vehicle)
                    for spec in entry.get("documents", []):
                        self._document(record, spec, source.parent, dry_run)
                if dry_run:
                    raise _DryRun
        except _DryRun:
            self.stdout.write("Δοκιμή: δεν αποθηκεύτηκε τίποτα.")
            return
        except BaseException:
            # The rows are rolled back; the files already in storage go too.
            from django.core.files.storage import default_storage

            for name in self.stored:
                default_storage.delete(name)
            raise
        self.stdout.write(self.style.SUCCESS("Έτοιμο."))

    def _record(self, entry, vehicle):
        spec = entry["record"]
        if "match" in spec:
            try:
                record = ServiceRecord.objects.get(vehicle=vehicle, **spec["match"])
            except (ServiceRecord.DoesNotExist, ServiceRecord.MultipleObjectsReturned) as error:
                raise CommandError(f"Καταχώρηση {spec['match']}: {error}") from error
            state = "υπάρχει"
        else:
            fields = spec["create"]
            record = ServiceRecord.objects.filter(
                vehicle=vehicle, date=fields["date"], kind=fields["kind"], title=fields.get("title", "")
            ).first()
            state = "υπάρχει"
            if not record:
                record = ServiceRecord(vehicle=vehicle, source=ServiceRecord.Source.MANUAL, **fields)
                self._save(record)
                state = "νέα"
        if entry.get("update"):
            for name, value in entry["update"].items():
                setattr(record, name, value)
            self._save(record)
            state += ", ενημερώθηκε"
        self.stdout.write(f"{record} ({state})")
        return record

    def _document(self, record, spec, folder, dry_run):
        fields = {k: v for k, v in spec.items() if k not in ("files", "lines")}
        same = record.documents.filter(kind=fields["kind"])
        same = same.filter(number=fields["number"]) if fields.get("number") else same.filter(date=fields["date"])
        if same.exists():
            self.stdout.write(f"  = {same.first()}: υπάρχει ήδη")
            return
        document = Document(record=record, **fields)
        self._save(document)
        for position, line in enumerate(spec.get("lines", []), 1):
            self._save(DocumentLine(document=document, position=position, **line))
        pages = spec.get("files", [])
        if not dry_run:
            for position, page in enumerate(pages, 1):
                page = page if isinstance(page, dict) else {"path": page}
                file = folder / page["path"]
                stored = attach(document, prepared(file.read_bytes(), file.name, page.get("rotate", 0)), position)
                self.stored.append(stored.file.name)
        self.stdout.write(
            f"  + {document}, {document.date:%d/%m/%Y}: {len(spec.get('lines', []))} γραμμές, {len(pages)} αρχεία"
        )

    @staticmethod
    def _save(instance):
        try:
            instance.full_clean()
        except ValidationError as error:
            raise CommandError(f"{type(instance).__name__}: {error.message_dict}") from error
        instance.save()
