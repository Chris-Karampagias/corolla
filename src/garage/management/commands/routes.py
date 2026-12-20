from django.core.management.base import BaseCommand

from garage import places, routes
from garage.sync import _credentials


class Command(BaseCommand):
    help = "Fetches the routes of trips that have none yet, then names the frequent and recent places."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100)

    def handle(self, *args, limit, **options):
        stored = routes.fetch_missing(limit, _credentials())
        left = len(routes.missing(10_000))
        named = places.name_frequent() + places.name_recent()
        self.stdout.write(f"routes stored: {stored}, still missing: {left}, places named: {named}")
