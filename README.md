# Corolla

Django σε docker compose στο droplet της DigitalOcean, με βάση Postgres στο Neon και email μέσω του API του Brevo. Οι προδιαγραφές είναι στο [SPEC.md](SPEC.md).

## Τοπικά (Docker Desktop)

```sh
docker compose up --build        # http://localhost:8000, τα email στο http://localhost:8025 (Mailpit)
docker compose exec web python manage.py createsuperuser
docker compose run --rm assets   # ξαναχτίζει την CSS μετά από αλλαγές στα templates
```

Τοπικά τρέχουν Postgres και Mailpit (`compose.yaml`). Στο `.env` χρειάζονται μόνο τα `TOYOTA_USERNAME` και `TOYOTA_PASSWORD` (δες `.env.example`).

## Στον server (`compose.prod.yaml`)

- `web`: Django με gunicorn (1 worker, 2 threads, όριο 300 MB), στο `127.0.0.1:8000` του droplet. Σε κάθε εκκίνηση τρέχει τα migrations.
- `sync`: συγχρονισμός με την Toyota και email υπενθυμίσεων, στις 00, 06, 12 και 18 UTC (`deploy/scheduler.sh`). Όσο περιμένει δεν φορτώνει το Django.
- `caddy`: HTTPS για το corolla.makematter.io, μπροστά από το `web`.

Το image χτίζεται στο droplet: το Node χτίζει την CSS και αντιγράφει τα htmx, Alpine και Basecoat, και το uv εγκαθιστά τα πακέτα Python από το `uv.lock`.

## Ρυθμίσεις

Στο `~/corolla/.env` του droplet (εκτός git):

- `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`
- `DATABASE_URL`: το connection string του Neon
- `TOYOTA_USERNAME`, `TOYOTA_PASSWORD`
- `BREVO_API_KEY`: το API key του Brevo (`xkeysib-…`). Η DigitalOcean κόβει το SMTP, γι' αυτό τα email φεύγουν από το HTTP API του Brevo (`src/garage/brevo.py`). Τοπικά πάνε με SMTP στο Mailpit. Χωρίς κανένα από τα δύο γράφονται στο log.
- `EMAIL_FROM`: ο αποστολέας, `Corolla Hybrid <corolla@makematter.io>`.

## Εντολές στο droplet

```sh
cd ~/corolla
git pull && docker compose -f compose.prod.yaml up -d --build   # νέα έκδοση
docker compose -f compose.prod.yaml logs -f web                 # logs
docker compose -f compose.prod.yaml exec web python manage.py createsuperuser
docker compose -f compose.prod.yaml exec web python manage.py sync
```

## Πώς είναι στημένο

- `src/garage/toyota/client.py`: το pytoyoda (async), με `asyncio.run` από τον συγχρονισμό και τις σελίδες. Οι debug logs του μένουν κλειστοί, γιατί γράφουν τον κωδικό.
- `src/garage/sync.py`: ένας συγχρονισμός. Τον τρέχουν το `manage.py sync` και το κουμπί «Συγχρονισμός».
- `src/garage/reminders.py`: κανόνες service και λαδιών, email όταν κάτι πλησιάζει ή έχει περάσει.
- `manage.py import_trips <αρχείο>`: περνάει ένα αντίγραφο διαδρομών (εκτός repository). Ό,τι υπάρχει ήδη το προσπερνά.
- UI: Tailwind 4 + Basecoat + HTMX + Alpine (σερβίρονται από την ίδια την εφαρμογή, χωρίς CDN), components με django-cotton στο `src/templates/cotton/`. Τα static σερβίρει το WhiteNoise.
- Το sidebar του Basecoat ανοιγοκλείνει με `element.toggle()`. Δεν δένεται μόνο του στο `aria-controls`.
- Η σύνδεση με το Neon περνά από τον pooler του (PgBouncer): χωρίς server-side cursors και χωρίς prepared statements (`settings.py`).
- Η διαδρομή κρατάει δικά της `year` και `month`, από την εποχή της D1. Δεν πειράζουν.
