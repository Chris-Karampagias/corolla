"""Keep the search by meaning up to date: a few seconds after a maintenance
record, a document or its lines, a reminder rule or a saved place is saved
or deleted, garage.semantic.reindex() runs once in the background (the sync
reindexes too, for what it brings: places, Toyota's prices)."""

import logging
import threading

from django.db import connections
from django.db.models.signals import post_delete, post_save

from . import semantic
from .models import Document, DocumentLine, MaintenanceRule, SavedPlace, ServiceRecord

log = logging.getLogger(__name__)
DELAY_S = 3

_lock = threading.Lock()
_timer = None


def _run():
    global _timer
    with _lock:
        _timer = None
    try:
        semantic.reindex()
    except Exception:
        log.warning("search index update failed", exc_info=True)
    finally:
        connections.close_all()


def schedule(**kwargs):
    global _timer
    if not semantic.enabled():
        return
    with _lock:
        if _timer is None:
            _timer = threading.Timer(DELAY_S, _run)
            _timer.daemon = True
            _timer.start()


for model in (ServiceRecord, Document, DocumentLine, MaintenanceRule, SavedPlace):
    post_save.connect(schedule, sender=model, dispatch_uid=f"semantic-save-{model.__name__}")
    post_delete.connect(schedule, sender=model, dispatch_uid=f"semantic-delete-{model.__name__}")
