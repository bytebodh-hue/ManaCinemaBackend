"""
Django settings for manaBcinemaBackend project.

Secrets and machine-specific values live in `.env` (see `.env.example`), never in
this file. The Google OAuth client is read from the client-secret JSON that
GOOGLE_CLIENT_SECRET_FILE points to.
"""

import json
import os
from pathlib import Path
from urllib.parse import urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [x.strip() for x in env(name, default).split(",") if x.strip()]


# Off unless .env says otherwise: production must never run with DEBUG on.
DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = env("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY in .env (production).")
    SECRET_KEY = "django-insecure-local-development-only"
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,10.0.2.2")
# Full origins that may POST to the admin, e.g. https://api.example.com
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")


# Application definition

INSTALLED_APPS = [
    "dashboard",  # admin analytics/referral pages; listed first so its admin templates win
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "challenges",
    "notifications",
    "quiz",
    "rewards",
    "user",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "manaBcinemaBackend.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "manaBcinemaBackend.wsgi.application"


# Database: MySQL (set DB_ENGINE=sqlite only for quick local tests)

if env("DB_ENGINE", "mysql") == "sqlite":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": env("DB_NAME", "mana_cinema"),
            "USER": env("DB_USER", "root"),
            "PASSWORD": env("DB_PASSWORD", ""),  # only from .env, never committed
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "3306"),
            "CONN_MAX_AGE": 60,
            "OPTIONS": {
                "charset": "utf8mb4",
                "init_command": "SET sql_mode='STRICT_TRANS_TABLES'",
            },
        }
    }


AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# Uploaded files (question images) go to Cloudflare R2, which speaks the S3 API, and are
# served from the bucket's public URL. Without R2_BUCKET they are kept in ./media, which
# only suits local development.

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
R2_BUCKET = env("R2_BUCKET", "")
R2_PUBLIC_URL = env("R2_PUBLIC_URL", "").rstrip("/")

if R2_BUCKET:
    from botocore.config import Config as BotoConfig

    _public = urlparse(R2_PUBLIC_URL)
    _media_storage = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": R2_BUCKET,
            "access_key": env("R2_ACCESS_KEY_ID"),
            "secret_key": env("R2_SECRET_ACCESS_KEY"),
            "endpoint_url": env("R2_ENDPOINT_URL"),
            "region_name": "auto",
            "signature_version": "s3v4",
            # Folder inside the bucket, so Mana Cinema files stay apart from other apps
            "location": env("R2_LOCATION", "mana-cinema"),
            # Public r2.dev / custom domain URLs, no signed query strings
            "custom_domain": (_public.netloc + _public.path) if R2_PUBLIC_URL else None,
            "url_protocol": (_public.scheme or "https") + ":",
            "querystring_auth": False,
            "default_acl": None,  # R2 has no object ACLs
            "file_overwrite": False,
            "object_parameters": {"CacheControl": "public, max-age=31536000, immutable"},
            # Recent boto3 versions add checksums that R2 may reject; only send them when required
            "client_config": BotoConfig(
                request_checksum_calculation="when_required", response_checksum_validation="when_required"
            ),
        },
    }
else:
    _media_storage = {"BACKEND": "django.core.files.storage.FileSystemStorage"}

STORAGES = {
    "default": _media_storage,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Question images: largest accepted upload, and the size they are resized to
QUESTION_IMAGE_MAX_UPLOAD_MB = 8
QUESTION_IMAGE_MAX_SIDE = 1280
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# REST API: the app sends "Authorization: Token <key>"

# Shared by all gunicorn workers (login rate limits etc.). Local dev uses memory.
if DEBUG:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
            "LOCATION": env("CACHE_DIR", str(BASE_DIR / ".cache")),
        }
    }


# Production security (the app sits behind nginx, which terminates HTTPS)
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"
    # nginx redirects http → https; enable HSTS once HTTPS is confirmed working
    SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", "0"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False

# Admin uploads (question images up to 8 MB)
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024


# Logs go to stdout/stderr → journalctl -u mana-cinema
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False}},
}


REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {"auth": "20/min", "password_reset": "5/hour"},
}

# The app is native, so CORS only matters for the Expo web build
CORS_ALLOW_HEADERS = ("accept", "authorization", "content-type", "x-device-id", "x-device-platform")
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:8081,http://127.0.0.1:8081")


# Google Sign-In, from the OAuth client JSON downloaded from Google Cloud Console

GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", "")
_google_file = env("GOOGLE_CLIENT_SECRET_FILE")
if _google_file and not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
    _path = Path(_google_file)
    _path = _path if _path.is_absolute() else BASE_DIR / _path
    _cfg = json.loads(_path.read_text())
    _cfg = _cfg.get("web") or _cfg.get("installed") or {}
    GOOGLE_CLIENT_ID = GOOGLE_CLIENT_ID or _cfg.get("client_id", "")
    GOOGLE_CLIENT_SECRET = GOOGLE_CLIENT_SECRET or _cfg.get("client_secret", "")
# Extra client IDs (Android / iOS) whose ID tokens the API also accepts
GOOGLE_EXTRA_CLIENT_IDS = env_list("GOOGLE_EXTRA_CLIENT_IDS")
# Must exactly match an "Authorized redirect URI" on the Google OAuth client.
# Leave empty to build it from the incoming request.
GOOGLE_REDIRECT_URI = env("GOOGLE_REDIRECT_URI", "")
# Where the backend may send the user back to after Google (app deep links)
GOOGLE_APP_REDIRECT_PREFIXES = env_list(
    "GOOGLE_APP_REDIRECT_PREFIXES", "manacinema://,exp://,http://localhost:,http://127.0.0.1:"
)


# Game rules

# Coins held by one redemption request; the admin then gives a gift card worth
# GIFT_CARD_MIN_INR to GIFT_CARD_MAX_INR rupees (their choice of brand and value).
MIN_REDEEM_COINS = int(env("MIN_REDEEM_COINS", "1500"))
GIFT_CARD_MIN_INR = int(env("GIFT_CARD_MIN_INR", "20"))
GIFT_CARD_MAX_INR = int(env("GIFT_CARD_MAX_INR", "80"))
# Invites: the inviter gets REFERRAL_REWARD_COINS and the new player REFERRAL_WELCOME_COINS
# once the new player has cleared REFERRAL_QUALIFY_LEVELS levels. A code can be entered at
# sign-up or within REFERRAL_APPLY_DAYS days after (e.g. after Google sign-in).
REFERRAL_REWARD_COINS = int(env("REFERRAL_REWARD_COINS", "100"))
REFERRAL_WELCOME_COINS = int(env("REFERRAL_WELCOME_COINS", "50"))
REFERRAL_QUALIFY_LEVELS = int(env("REFERRAL_QUALIFY_LEVELS", "5"))
REFERRAL_APPLY_DAYS = int(env("REFERRAL_APPLY_DAYS", "7"))
# Different accounts allowed to sign in on one device (admins are exempt)
MAX_ACCOUNTS_PER_DEVICE = int(env("MAX_ACCOUNTS_PER_DEVICE", "3"))


# Push notifications (Firebase Cloud Messaging). Service account JSON from the Firebase
# console: Project settings → Service accounts → Generate new private key.
FIREBASE_CREDENTIALS_FILE = env("FIREBASE_CREDENTIALS_FILE", "")
PUSH_IN_BACKGROUND = env_bool("PUSH_IN_BACKGROUND", True)
# Tell every player when the day's challenges open
PUSH_ANNOUNCE_CHALLENGES = env_bool("PUSH_ANNOUNCE_CHALLENGES", True)
# Daily challenges open and close at these IST times every day (24h "HH:MM").
# If the end is not after the start, it is taken as the next day.
DAILY_CHALLENGE_START = env("DAILY_CHALLENGE_START", "00:00")
DAILY_CHALLENGE_END = env("DAILY_CHALLENGE_END", "23:59")
PASSWORD_RESET_CODE_MINUTES = 15
# Key for data stored encrypted/hashed in the database (gift card numbers + PINs, device
# IDs). It must be IDENTICAL everywhere the database is used (your Mac and the server)
# and must never change, or saved gift cards can't be read. Back it up.
APP_DATA_KEY = env("APP_DATA_KEY", "")
if not APP_DATA_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Set APP_DATA_KEY in .env (same value as on every machine using this database).")
    APP_DATA_KEY = SECRET_KEY
# Optional explicit Fernet key(s) for gift cards; normally derived from APP_DATA_KEY
GIFT_CARD_ENCRYPTION_KEY = env("GIFT_CARD_ENCRYPTION_KEY", "")


# Email (password reset codes). Without EMAIL_HOST, emails print to the console.

DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Mana Cinema <no-reply@manacinema.app>")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = 15
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
