# My Corolla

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
- `sync`: οι τιμές βενζίνης που λείπουν, συγχρονισμός με την Toyota και email υπενθυμίσεων, στις 00, 06, 12 και 18 UTC (`deploy/scheduler.sh`). Όσο περιμένει δεν φορτώνει το Django.
- `caddy`: HTTPS για το corolla.makematter.io, μπροστά από το `web`.

Το image χτίζεται στο droplet: το Node χτίζει την CSS και αντιγράφει τα htmx, Alpine, Basecoat, Leaflet και τη γραμματοσειρά Commissioner, και το uv εγκαθιστά τα πακέτα Python από το `uv.lock`.

## Ρυθμίσεις

Στο `~/corolla/.env` του droplet (εκτός git):

- `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`
- `DATABASE_URL`: το connection string του Neon
- `TOYOTA_USERNAME`, `TOYOTA_PASSWORD`
- `BREVO_API_KEY`: το API key του Brevo (`xkeysib-…`). Η DigitalOcean κόβει το SMTP, γι' αυτό τα email φεύγουν από το HTTP API του Brevo (`src/garage/brevo.py`). Τοπικά πάνε με SMTP στο Mailpit. Χωρίς κανένα από τα δύο γράφονται στο log.
- `EMAIL_FROM`: ο αποστολέας, `My Corolla <corolla@makematter.io>`.
- `R2_ENDPOINT`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`: το ιδιωτικό bucket `corolla-files` του Cloudflare R2 για τα αρχεία των εγγράφων (API token με Object Read & Write μόνο σε αυτό). Χωρίς αυτά, τα αρχεία μένουν σε φάκελο (`media/`, τοπικά).
- `FUEL_PRICE_AREA`: ο νομός του οποίου τη μέση τιμή αμόλυβδης 95 παίρνει το κόστος βενζίνης, όπως τον γράφει το δελτίο (`ΑΤΤΙΚΗΣ`, η προεπιλογή).

## Εντολές στο droplet

```sh
cd ~/corolla
git pull && docker compose -f compose.prod.yaml up -d --build   # νέα έκδοση
docker compose -f compose.prod.yaml logs -f web                 # logs
docker compose -f compose.prod.yaml exec web python manage.py createsuperuser
docker compose -f compose.prod.yaml exec web python manage.py sync
docker compose -f compose.prod.yaml exec web python manage.py routes --limit 300   # χάρτες διαδρομών που λείπουν
```

## Πώς είναι στημένο

- `src/garage/toyota/client.py`: το pytoyoda (async), με `asyncio.run` από τον συγχρονισμό και τις σελίδες. Οι debug logs του μένουν κλειστοί, γιατί γράφουν τον κωδικό.
- `src/garage/sync.py`: ένας συγχρονισμός. Τον τρέχουν το `manage.py sync` και το κουμπί «Φέρε τα στοιχεία τώρα». Μετά φέρνει και τους χάρτες έως 80 νέων διαδρομών (`routes.py`) και δίνει όνομα στους συχνούς προορισμούς.
- `src/garage/routes.py`: η διαδρομή σημείο προς σημείο (περίπου 600 σημεία, με το αν κινούνταν ηλεκτρικά), από το `/v1/trips/{id}` της Toyota. Μια διαδρομή χωρίς χάρτη τον φέρνει και όταν ανοίξει η σελίδα της.
- `src/garage/places.py`: συχνοί προορισμοί (ομαδοποίηση των σημείων άφιξης) και heatmap. Τα ονόματα έρχονται από το Nominatim του OpenStreetMap, μία φορά για κάθε μέρος.
- Χάρτες: Leaflet με τα tiles του OpenStreetMap. Στο σκοτεινό θέμα τα tiles σκουραίνουν με CSS filter.
- PWA: `manifest.webmanifest`, `sw.js` (κρατά μόνο τα static, οι σελίδες έρχονται πάντα από τον server) και σελίδα `offline/` (`views_pwa.py`). Τα εικονίδια είναι στο `src/static/pwa/`.
- Οι σελίδες διαβάζουν μόνο τη βάση. Η Toyota ρωτιέται στον συγχρονισμό (κάθε 6 ώρες ή με το κουμπί, και κρατά μόνο τα νέα, με βάση το id της Toyota ή τη χρονοσφραγίδα), τη διαδρομή μιας διαδρομής την πρώτη φορά που ανοίγει ο χάρτης της, και στις εντολές και τα κουμπιά «Ανανέωση» του Ελέγχου.
- Έλεγχος (`/control/`, και στην αρχική): όλες οι εντολές που δέχεται το αυτοκίνητο. Πόρτες και πορτμπαγκάζ, αλάρμ και βομβητής (`views_commands.py`), κλιματισμός με ξεθάμπωμα τζαμιών (`views_climate.py`). Δεν τις υποστηρίζει το αυτοκίνητο: εκκίνηση κινητήρα, παράθυρα, κόρνα, φώτα, εύρεση (η Toyota την απορρίπτει με `CTP-REMOTE-40006`). Κάθε εντολή θέλει επιβεβαίωση, ο server αρνείται POST χωρίς `confirm=yes`, και καταγράφεται στο `RemoteCommand` (ποιος, πότε, η απάντηση της Toyota). Μετά την εντολή η σελίδα κοιτάζει την κατάσταση του αυτοκινήτου ώσπου να αλλάξει.
- Νέος κωδικός: «Τον ξέχασες;» στη σύνδεση. Το email πάει στο email του λογαριασμού, που ορίζεται στις Ρυθμίσεις.
- `src/garage/reminders.py`: κανόνες service και λαδιών, email όταν κάτι πλησιάζει ή έχει περάσει.
- Σελίδες: Αρχική (πρώτα κλείδωμα, ξεκλείδωμα και κλιματισμός, μετά οδόμετρο και καύσιμο, μετά ο χάρτης), Συντήρηση (`/services/`, ιστορικό με φίλτρα σε κάθε πεδίο, κάθε καταχώρηση με τα έγγραφά της, νέα καταχώρηση σε δική της σελίδα), Υπενθυμίσεις (`/reminders/`, οι κανόνες και τα email που στάλθηκαν), Ρυθμίσεις (εκεί και οι παραλήπτες των email), Στατιστικά (όλα τα έτη στο `/stats/all/`, επιλογή έτους και μήνα), Προορισμοί (`/trips/recent/`, οι αποθηκευμένοι προορισμοί με δικό τους όνομα, π.χ. «Σπίτι», και οι προορισμοί των τελευταίων 30 διαδρομών, με αναζήτηση και πλοήγηση στο Google Maps· ένας αποθηκευμένος δίνει το όνομά του σε όσες διαδρομές τελειώνουν έως 250 m από αυτόν, τα άλλα ονόματα έρχονται από το Nominatim στον συγχρονισμό· οι αποθηκευμένοι φαίνονται και στην Αρχική, κάτω από τον χάρτη).
- `manage.py import_trips <αρχείο>`: περνάει ένα αντίγραφο διαδρομών (εκτός repository). Ό,τι υπάρχει ήδη το προσπερνά.
- Έγγραφα (τιμολόγια, αποδείξεις, εντολές εργασίας, δελτία αποστολής): ανήκουν σε μια καταχώρηση της Συντήρησης και έχουν αρχεία (σελίδες) και γραμμές τιμολογίου. Η σελίδα κάθε καταχώρησης (`/services/<id>/`) τα δείχνει. Τα αρχεία είναι στο R2 (`src/garage/r2.py`, χωρίς SDK, με υπογεγραμμένα URL που λήγουν σε 5 λεπτά) και ανοίγουν μόνο για συνδεδεμένο χρήστη. Οι φωτογραφίες μπαίνουν όρθιες, μέχρι 2400 px και χωρίς metadata (`documents.py`).
- `manage.py import_documents <αρχείο.json>`: περνάει καταχωρήσεις με τα έγγραφά τους (η μορφή στο `management/commands/import_documents.py`). Τα αρχεία και το JSON μένουν εκτός repository. Ό,τι υπάρχει ήδη το προσπερνά.
- Τιμή βενζίνης (`src/garage/fuel.py`): το ημερήσιο δελτίο του Παρατηρητηρίου Τιμών Υγρών Καυσίμων (fuelprices.gr, PDF με τη μέση τιμή ανά νομό). Ο συγχρονισμός διαβάζει τις μέρες που λείπουν από την πρώτη διαδρομή και μετά· με το χέρι, `manage.py fuel_prices`. Τα Στατιστικά δείχνουν λίτρα και κόστος βενζίνης ανά μήνα και έτος: κάθε διαδρομή με την τιμή της ημέρας της (ή της πιο κοντινής ημέρας με δελτίο).
- Πρόβλεψη (`src/garage/forecast.py`): πόσα km κάνει το αυτοκίνητο την ημέρα (σταθμισμένος μέσος όρος των τελευταίων 12 εβδομάδων, οι πρόσφατες μετράνε περισσότερο) και από αυτό η πιθανή ημερομηνία της επόμενης αλλαγής λαδιών και του service, με εύρος από τις πιο αργές και τις πιο γρήγορες εβδομάδες. Φαίνεται στην Αρχική, στις Υπενθυμίσεις και στα email.
- UI: Tailwind 4 + Basecoat + HTMX + Alpine (σερβίρονται από την ίδια την εφαρμογή, χωρίς CDN), components με django-cotton στο `src/templates/cotton/`. Τα static σερβίρει το WhiteNoise.
- Χρώματα: μπλε σημαίνει ηλεκτρικά, κεχριμπαρί κινητήρας, παντού (`assets/css/app.css`). Το σκοτεινό θέμα είναι η κλάση `dark` στο `<html>` και ακολουθεί το σύστημα, εκτός αν διαλέξεις αλλιώς στις Ρυθμίσεις.
- Η σύνδεση με το Neon περνά από τον pooler του (PgBouncer): χωρίς server-side cursors και χωρίς prepared statements (`settings.py`).
- Η διαδρομή κρατάει δικά της `year` και `month`, από την εποχή της D1. Δεν πειράζουν.
