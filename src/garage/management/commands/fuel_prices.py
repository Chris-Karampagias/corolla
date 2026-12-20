"""`manage.py fuel_prices`: reads the daily fuel price bulletins not stored yet.

`manage.py sync` runs it too, after the Toyota sync.
"""

from django.core.management.base import BaseCommand

from garage import fuel


class Command(BaseCommand):
    help = "Read the Ministry's daily fuel price bulletins that are missing."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=fuel.MAX_PER_RUN, help="most bulletins to read")

    def handle(self, *args, limit, **options):
        self.stdout.write(f"fuel prices: {fuel.update(limit=limit)}")
