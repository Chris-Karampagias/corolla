"""`manage.py sync`: the fuel price bulletins not read yet, one Toyota sync,
then the reminder emails.

The `sync` container (deploy/scheduler.sh) runs it every 6 hours.
"""

import logging

from django.core.management.base import BaseCommand, CommandError

from garage import fuel
from garage.models import SyncRun
from garage.sync import SyncBusy, sync

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Read the fuel prices, sync with Toyota and send the reminder emails that are due."

    def handle(self, *args, **options):
        try:
            self.stdout.write(f"fuel prices: {fuel.update()}")
        except Exception:  # the prices must never stop the sync
            log.exception("fuel prices failed")
        try:
            run = sync(trigger=SyncRun.Trigger.CRON)
        except SyncBusy as busy:
            self.stdout.write(str(busy))
            return
        if not run.ok:
            raise CommandError(f"sync failed: {run.error}")
        self.stdout.write(f"sync ok: {run.stats}")
