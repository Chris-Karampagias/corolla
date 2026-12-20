"""The car's papers (registration, insurance, manuals, receipts) from a JSON
file prepared from its archive, with the text of every page.

    python manage.py import_archive /import/archive.json [--dry-run] [--no-files]

Every part of the file is optional:

    {"pages": "text/pages.json",        # texts read from the PDFs: {name: {"pages": ["…", …]}}
     "vehicle": {"plate": "…", "registration": [{"code", "label", "value"}],
                 "specs": [{"group", "label", "value"}]},
     "records": [{"match": {"date": "2026-10-10", "kind": "tires"}, "update": {…}}],
     "policies": [{"ref": "car", "kind": "car", "insurer": "…", "number": "…",
                   "starts_on": "…", "ends_on": "…", "premium": "…", "phones": […],
                   "covers": [{"name", "limit", "deductible", "note"}]}],
     "documents": [{"key": "insurance-policy", "find": {"number": "…"},
                    "record": {"date": "…", "kind": "…"}, "policy": "car",
                    "category": "…", "kind": "…", "title": "…", …other Document fields,
                    "facts": [["label", "value"]], "lines": [{…}],
                    "files": ["a.pdf", {"path": "b.jpg", "rotate": 90, "name": "…"}],
                    "text": {"pdf": "<name in pages>"} or {"files": ["texts/a.txt", …]}}]}

A document is found by "find" (one already in the app) or else by "key",
and updated; otherwise it is created. Its lines and its page texts are
replaced when the entry has them. A file is added unless the document
already has one with the same original name, so the import can run again.
Policies are found by kind and number, and their covers replaced. Paths are
relative to the JSON file. All of it is one transaction: on an error the
rows roll back and the files already stored are deleted.
"""

import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from garage.documents import attach, prepared
from garage.models import (
    Document,
    DocumentLine,
    DocumentPage,
    InsuranceCover,
    InsurancePolicy,
    ServiceRecord,
    Vehicle,
)
from garage.search import fold

DOCUMENT_ONLY = ("key", "find", "record", "policy", "files", "text", "lines")


class _DryRun(Exception):
    pass


def _clean(text: str) -> str:
    """Postgres keeps no NUL characters; trailing spaces say nothing."""
    return "\n".join(line.rstrip() for line in text.replace("\x00", "").splitlines()).strip()


class Command(BaseCommand):
    help = "Τα έγγραφα του αυτοκινήτου (με το κείμενο κάθε σελίδας) από αρχείο JSON."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true", help="Έλεγχος χωρίς αποθήκευση.")
        parser.add_argument("--no-files", action="store_true", help="Χωρίς ανέβασμα αρχείων (μόνο στοιχεία και κείμενα).")

    def handle(self, path, dry_run, no_files, **options):
        source = Path(path)
        self.folder = source.parent
        data = json.loads(source.read_text(encoding="utf-8"))
        self.vehicle = Vehicle.objects.first()
        if not self.vehicle:
            raise CommandError("Δεν υπάρχει αυτοκίνητο ακόμα: τρέξε πρώτα τον συγχρονισμό.")
        self.texts = {}
        if data.get("pages"):
            self.texts = json.loads((self.folder / data["pages"]).read_text(encoding="utf-8"))
        self._check(data)

        self.upload = not (dry_run or no_files)
        self.stored = []
        try:
            with transaction.atomic():
                if data.get("vehicle"):
                    self._vehicle(data["vehicle"])
                for entry in data.get("records", []):
                    self._record(entry)
                self.policies = {}
                for spec in data.get("policies", []):
                    self._policy(spec)
                for spec in data.get("documents", []):
                    self._document(spec)
                if dry_run:
                    raise _DryRun
        except _DryRun:
            self.stdout.write("Δοκιμή: δεν αποθηκεύτηκε τίποτα.")
            return
        except BaseException:
            from django.core.files.storage import default_storage

            for name in self.stored:
                default_storage.delete(name)
            raise
        self.stdout.write(self.style.SUCCESS("Έτοιμο."))

    def _check(self, data):
        """Every file and text is there before anything is saved."""
        refs = {spec["ref"] for spec in data.get("policies", [])}
        keys = set()
        for spec in data.get("documents", []):
            if not spec.get("key"):
                raise CommandError(f"Έγγραφο χωρίς key: {spec.get('title')}")
            if spec["key"] in keys:
                raise CommandError(f"Το key {spec['key']} υπάρχει δύο φορές.")
            keys.add(spec["key"])
            if spec.get("policy") and spec["policy"] not in refs:
                raise CommandError(f"{spec['key']}: δεν υπάρχει ασφαλιστήριο {spec['policy']}.")
            paths = [f["path"] if isinstance(f, dict) else f for f in spec.get("files", [])]
            paths += spec.get("text", {}).get("files", [])
            for name in paths:
                if not (self.folder / name).is_file():
                    raise CommandError(f"{spec['key']}: λείπει το αρχείο {name}.")
            pdf = spec.get("text", {}).get("pdf")
            if pdf and pdf not in self.texts:
                raise CommandError(f"{spec['key']}: δεν υπάρχει κείμενο για {pdf}.")

    def _vehicle(self, fields):
        for name, value in fields.items():
            setattr(self.vehicle, name, value)
        self._save(self.vehicle)
        self.stdout.write(
            f"Αυτοκίνητο: {len(fields.get('registration') or [])} πεδία άδειας, "
            f"{len(fields.get('specs') or [])} τεχνικά χαρακτηριστικά"
        )

    def _find_record(self, match):
        try:
            return ServiceRecord.objects.get(vehicle=self.vehicle, **match)
        except (ServiceRecord.DoesNotExist, ServiceRecord.MultipleObjectsReturned) as error:
            raise CommandError(f"Καταχώρηση {match}: {error}") from error

    def _record(self, entry):
        record = self._find_record(entry["match"])
        for name, value in entry.get("update", {}).items():
            setattr(record, name, value)
        self._save(record)
        self.stdout.write(f"Καταχώρηση {record.date:%d/%m/%Y}: {record.get_kind_display()}, ενημερώθηκε")

    def _policy(self, spec):
        fields = {k: v for k, v in spec.items() if k not in ("ref", "covers")}
        policy = InsurancePolicy.objects.filter(
            vehicle=self.vehicle, kind=fields["kind"], number=fields.get("number", "")
        ).first() or InsurancePolicy(vehicle=self.vehicle)
        state = "υπάρχει" if policy.pk else "νέο"
        for name, value in fields.items():
            setattr(policy, name, value)
        self._save(policy)
        if "covers" in spec:
            policy.covers.all().delete()
            for position, cover in enumerate(spec["covers"], 1):
                self._save(InsuranceCover(policy=policy, position=position, **cover))
        self.policies[spec["ref"]] = policy
        self.stdout.write(f"Ασφαλιστήριο {policy} ({state}): {len(spec.get('covers', []))} καλύψεις")

    def _document(self, spec):
        document = None
        if spec.get("find"):
            document = Document.objects.filter(**spec["find"]).first()
        if not document:
            document = Document.objects.filter(key=spec["key"]).first()
        state = "υπάρχει" if document else "νέο"
        document = document or Document()
        for name, value in spec.items():
            if name not in DOCUMENT_ONLY:
                setattr(document, name, value)
        document.key = spec["key"]
        if "record" in spec:
            document.record = self._find_record(spec["record"]) if spec["record"] else None
        if "policy" in spec:
            document.policy = self.policies[spec["policy"]] if spec["policy"] else None
        self._save(document)

        if "lines" in spec:
            document.lines.all().delete()
            for position, line in enumerate(spec["lines"], 1):
                self._save(DocumentLine(document=document, position=position, **line))

        pages = self._texts(spec.get("text"))
        if pages is not None:
            document.pages.all().delete()
            DocumentPage.objects.bulk_create(
                DocumentPage(document=document, number=n, text=text, folded=fold(text))
                for n, text in enumerate(pages, 1)
                if text
            )

        added = 0
        have = set(document.files.values_list("original_name", flat=True))
        position = document.files.count()
        for entry in spec.get("files", []):
            entry = entry if isinstance(entry, dict) else {"path": entry}
            file = self.folder / entry["path"]
            name = entry.get("name") or file.name
            if name in have:
                continue
            added += 1
            if self.upload:
                position += 1
                content = prepared(file.read_bytes(), file.name, entry.get("rotate", 0))
                self.stored.append(attach(document, content, position, original_name=name).file.name)
        self.stdout.write(
            f"  {'+' if state == 'νέο' else '='} {document.name}: "
            f"{len(pages or [])} σελίδες κειμένου, {added} νέα αρχεία"
        )

    def _texts(self, spec):
        if not spec:
            return None
        if "pdf" in spec:
            return [_clean(page) for page in self.texts[spec["pdf"]]["pages"]]
        return [_clean((self.folder / name).read_text(encoding="utf-8")) for name in spec["files"]]

    @staticmethod
    def _save(instance):
        try:
            instance.full_clean()
        except ValidationError as error:
            raise CommandError(f"{type(instance).__name__}: {error.message_dict}") from error
        instance.save()
