from django.core.management.base import BaseCommand

from garage import semantic


class Command(BaseCommand):
    help = "Embed for the search by meaning what is new or changed (Cloudflare Workers AI)."

    def add_arguments(self, parser):
        parser.add_argument("--query", help="Show the nearest things to this text, with their distance.")

    def handle(self, *args, **options):
        if options["query"]:
            for row in semantic.nearest(options["query"].lower(), 12):
                self.stdout.write(f"{row.distance:.3f}  {row.key:28}  {row.title}")
            return
        self.stdout.write(str(semantic.reindex()))
