"""`manage.py service_prices [--force]`: Toyota's price list of the scheduled
services, read again when 15 days have passed (`sync` runs it too)."""

from django.core.management.base import BaseCommand

from garage import service_prices


class Command(BaseCommand):
    help = "Read Toyota Hellas' service price list (every 15 days, or now with --force)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Read it now, however recent the last reading.")

    def handle(self, *args, **options):
        result = service_prices.update(force=options["force"])
        self.stdout.write("not due yet" if result is None else str(result))
