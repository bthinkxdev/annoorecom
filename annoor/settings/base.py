"""
Base Django settings shared across all environments for annoor.
"""

from pathlib import Path
from celery.schedules import crontab

import environ

env = environ.Env(
    DEBUG=(bool, False),
    USE_S3=(bool, False),
)

BASE_DIR = Path(__file__).resolve().parent.parent.parent

environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="django-insecure-dev-only-change-in-production")

DEBUG = env.bool("DEBUG", default=False)

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

LOCAL_APPS = [
    "core",
    "accounts",
    "catalog",
    "cart",
    "checkout",
    "orders",
    "payments",
    "marketing",
    "cms",
    "notifications",
    "reports",
    "dashboard",
    "vendors",
    "finance",
    "coupons",
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
] + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "core.i18n.StaffEnglishMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.security_headers.SecurityHeadersMiddleware",
    "core.audit.AuditContextMiddleware",
]

# Where "the client" is when behind proxies (see core/net.py). 0 = no proxy: use REMOTE_ADDR.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER", default="")      # e.g. CF-Connecting-IP, only if the origin accepts traffic from that edge alone

# Sessions: staff and customers are signed out after two idle-free days; sessions are cookies-only HttpOnly + SameSite
SESSION_COOKIE_AGE = env.int("SESSION_COOKIE_AGE", default=60 * 60 * 24 * 2)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False      # the page's JS reads the token from the meta tag, not the cookie; keep False so HTMX can fall back to it

ROOT_URLCONF = "annoor.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                "django.template.context_processors.csrf",
                "core.context_processors.storefront",
                "dashboard.context_processors.dashboard_chrome",
            ],
        },
    },
]

WSGI_APPLICATION = "annoor.wsgi.application"
ASGI_APPLICATION = "annoor.asgi.application"

_database_url = env(
    "DATABASE_URL",
    default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
)

if _database_url.startswith("sqlite"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    DATABASES = {"default": env.db("DATABASE_URL")}
    # The psycopg pool below manages connection lifetime itself; Django raises
    # ImproperlyConfigured if CONN_MAX_AGE is also set to a persistent value.
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
    DATABASES["default"]["OPTIONS"] = {
        "connect_timeout": env.int("DB_CONNECT_TIMEOUT", default=10),
        "options": env(
            "DB_STATEMENT_TIMEOUT_OPTIONS",
            default="-c statement_timeout=30000",
        ),
        "pool": {
            "min_size": env.int("DB_POOL_MIN_SIZE", default=2),
            "max_size": env.int("DB_POOL_MAX_SIZE", default=10),
        },
    }

REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
        },
    }
}

CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/1")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/2")
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "Asia/Dubai"
# how many imaginary reviews the admin's starting vendor rating is worth when blended with real ones
VENDOR_RATING_PRIOR_WEIGHT = env.int("VENDOR_RATING_PRIOR_WEIGHT", default=5)
CELERY_BEAT_SCHEDULE = {
    "celery-health-check-every-minute": {
        "task": "core.tasks.celery_health_check",
        "schedule": 60.0,
    },


    "aggregate-daily-reports-nightly": {
        "task": "reports.tasks.aggregate_daily_reports",
        "schedule": crontab(hour=0, minute=10),
    },


    "refresh-sitemap-daily": {
        "task": "core.tasks.refresh_sitemap_cache",
        "schedule": crontab(hour=0, minute=45),
    },

    "recalculate-vendor-ratings-midnight": {
        "task": "vendors.tasks.recalculate_vendor_ratings",
        "schedule": crontab(hour=0, minute=0),   # midnight, Asia/Dubai (CELERY_TIMEZONE)
    },

    "expire-stock-reservations-every-minute": {
        "task": "catalog.tasks.expire_stock_reservations",
        "schedule": 60.0,
    },
}

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

USE_S3 = env.bool("USE_S3", default=False)

if USE_S3:
    AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY")
    AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME")
    AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="me-central-1")
    AWS_S3_CUSTOM_DOMAIN = env("AWS_S3_CUSTOM_DOMAIN", default=None)
    AWS_S3_OBJECT_PARAMETERS = {"CacheControl": "max-age=86400"}
    AWS_DEFAULT_ACL = None
    AWS_QUERYSTRING_AUTH = False
    AWS_S3_FILE_OVERWRITE = False

    DEFAULT_FILE_STORAGE = "storages.backends.s3boto3.S3Boto3Storage"
    if AWS_S3_CUSTOM_DOMAIN:
        MEDIA_URL = f"https://{AWS_S3_CUSTOM_DOMAIN}/media/"
    else:
        MEDIA_URL = (
            f"https://{AWS_STORAGE_BUCKET_NAME}.s3.{AWS_S3_REGION_NAME}" ".amazonaws.com/media/"
        )

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "/accounts/login/email-otp/"
LOGIN_REDIRECT_URL = "/accounts/dashboard/"

GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")

ACCOUNTS_OTP_EXPIRY_SECONDS = env.int("ACCOUNTS_OTP_EXPIRY_SECONDS", default=300)
ACCOUNTS_OTP_MAX_ATTEMPTS = env.int("ACCOUNTS_OTP_MAX_ATTEMPTS", default=5)

LANGUAGE_CODE = "en"

LANGUAGES = [
    ("en", "English"),
    ("ar", "العربية"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]


TIME_ZONE = "Asia/Dubai"
USE_I18N = True
USE_L10N = True
USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

from django.contrib.messages import constants as _message_constants  # noqa: E402

MESSAGE_TAGS = {_message_constants.ERROR: "danger"}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
}

#SMTP email settings
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@annoor.ae")

SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"

#meta pixel — empty META_PIXEL_ID disables every browser event; the Conversions API
#(server-side Purchase) additionally needs META_CAPI_ACCESS_TOKEN. See core/meta_pixel.py.
META_PIXEL_ID = env("META_PIXEL_ID", default="").strip()
META_CAPI_ACCESS_TOKEN = env("META_CAPI_ACCESS_TOKEN", default="").strip()
META_TEST_EVENT_CODE = env("META_TEST_EVENT_CODE", default="").strip()
META_API_VERSION = env("META_API_VERSION", default="v21.0")

#stripe - card payments stay unavailable until both keys are set. The API version is pinned so a
#change on the Stripe account can never alter the shape of responses or events this code reads.
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default="").strip()
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="").strip()
STRIPE_API_VERSION = "2026-11-18.endive"

#marketplace
#public base URL used in emails / invitation links (no trailing slash)
SITE_URL = env("SITE_URL", default="http://localhost:8000").rstrip("/")
#signed-link lifetimes (seconds)
VENDOR_EMAIL_VERIFY_MAX_AGE = env.int("VENDOR_EMAIL_VERIFY_MAX_AGE", default=60 * 60 * 48)
VENDOR_INVITE_MAX_AGE = env.int("VENDOR_INVITE_MAX_AGE", default=60 * 60 * 24 * 7)
#guest order tracking lookups allowed per IP per minute
ORDER_TRACKING_RATE_LIMIT = env.int("ORDER_TRACKING_RATE_LIMIT", default=10)
