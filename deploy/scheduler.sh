#!/bin/sh
# The `sync` container: runs `manage.py sync` at 00, 06, 12 and 18 UTC.
# Sleeping costs no memory; Django loads only while a sync runs.
set -u
while true; do
  now=$(date +%s)
  next=$(( (now / 21600 + 1) * 21600 ))
  echo "next sync at $(date -u -d "@$next" '+%Y-%m-%d %H:%M UTC')"
  sleep $(( next - now ))
  python manage.py sync || echo "sync failed"
done
