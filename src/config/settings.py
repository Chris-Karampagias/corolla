"""Django settings.

Settings come from the environment: on the server from the systemd
EnvironmentFile (/etc/corolla/env), locally from the `.env` file next to
pyproject.toml. Without DATABASE_URL the database is a local SQLite file.
"""

import os
from pathlib import Path

import dj_database_url

SRC_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = SRC_DIR.parent


def _load_dotenv(path: Path) -> None:
    """KEY=value lines; the real environment wins over the file."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


_load_dotenv(PROJECT_DIR / ".env")


def setting(name, default=None):
    return os.environ.get(name, default)


DEBUG = setting("DEBUG", "0") == "1"

SECRET_KEY = setting("DJANGO_SECRET_KEY") or ("local-only-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY is not set")

ALLOWED_HOSTS = [
    h.strip() for h in setting("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()
]
CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in (setting("CSRF_TRUSTED_ORIGINS") or "").split(",") if o.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_cotton",
    "garage",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [SRC_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "garage.context.nav",
                "garage.context.notices",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.parse(
        setting("DATABASE_URL") or f"sqlite:///{PROJECT_DIR / '.local' / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}
if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    # Neon's pooled endpoint is PgBouncer in transaction mode: no server-side
    # cursors, and no prepared statements kept across transactions.
    DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = True
    DATABASES["default"].setdefault("OPTIONS", {})["prepare_threshold"] = None

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"

# Django logs server errors to the console only with DEBUG on. Send them there
# always, so a 500 on the server shows its traceback in journalctl.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}

LANGUAGE_CODE = "el"
TIME_ZONE = "Europe/Athens"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [SRC_DIR / "static"]
STATIC_ROOT = PROJECT_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Uploaded files (scans of invoices and receipts): a private Cloudflare R2
# bucket when it is configured, else a folder (local development).
R2_ENDPOINT = setting("R2_ENDPOINT", "")
R2_BUCKET = setting("R2_BUCKET", "")
R2_ACCESS_KEY_ID = setting("R2_ACCESS_KEY_ID", "")
R2_SECRET_ACCESS_KEY = setting("R2_SECRET_ACCESS_KEY", "")

# Search by meaning (garage.semantic): Cloudflare Workers AI, with a token
# that may only use Workers AI. Without them the search finds by words only.
CLOUDFLARE_ACCOUNT_ID = setting("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_AI_TOKEN = setting("CLOUDFLARE_AI_TOKEN", "")
# The Βοηθός's model on Workers AI.
ASSISTANT_MODEL = setting("ASSISTANT_MODEL", "@cf/deepseek-ai/deepseek-v4.1-flash-1214")

# The prefecture whose average petrol price the fuel costs use, as the
# Ministry's daily bulletin names it (ΝΟΜΟΣ …).
FUEL_PRICE_AREA = setting("FUEL_PRICE_AREA", "ΑΤΤΙΚΗΣ")
# Toyota Hellas' service price list: the model and the dealer, by the codes of
# its calculator (local.toyota.gr/servicecostcalculator). ZWE219L: Corolla
# HB/TS 1.8 Hybrid (2023 - ); 11: Πλέστης Α.Ε., Ελευσίνα.
TOYOTA_SERVICE_MODEL = setting("TOYOTA_SERVICE_MODEL", "ZWE219L")
TOYOTA_SERVICE_DEALER = setting("TOYOTA_SERVICE_DEALER", "11")
if R2_BUCKET:
    STORAGES["default"] = {"BACKEND": "garage.r2.R2Storage"}
MEDIA_ROOT = PROJECT_DIR / "media"
MEDIA_URL = "/media/"  # never served directly: files go through a login-checked view
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

# Behind Caddy (HTTPS); plain http only locally.
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Email: Brevo's HTTP API on the server (DigitalOcean blocks SMTP there),
# SMTP to Mailpit locally. With neither, emails are printed to the console.
DEFAULT_FROM_EMAIL = setting("EMAIL_FROM", "My Corolla <corolla@makematter.io>")
BREVO_API_KEY = setting("BREVO_API_KEY", "")
if BREVO_API_KEY:
    EMAIL_BACKEND = "garage.brevo.EmailBackend"
elif setting("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = setting("EMAIL_HOST")
    EMAIL_PORT = int(setting("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = setting("EMAIL_USE_TLS", "1") == "1"
    EMAIL_HOST_USER = setting("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = setting("EMAIL_HOST_PASSWORD", "")
    EMAIL_TIMEOUT = 20
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
