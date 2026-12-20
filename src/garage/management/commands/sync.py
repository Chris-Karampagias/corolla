"""`manage.py sync`: one Toyota sync, then the reminder emails.

The systemd timer (deploy/corolla-sync.timer) runs it every 6 hours.
"""

from django.core.management.base import BaseCommand, CommandError

from garage.models import SyncRun
from garage.sync import SyncBusy, sync


class Command(BaseCommand):
    help = "Sync with Toyota and send the reminder emails that are due."

    def handle(self, *args, **options):
        try:
            run = sync(trigger=SyncRun.Trigger.CRON)
        except SyncBusy as busy:
            self.stdout.write(str(busy))
            return
        if not run.ok:
            raise CommandError(f"sync failed: {run.error}")
        self.stdout.write(f"sync ok: {run.stats}")
