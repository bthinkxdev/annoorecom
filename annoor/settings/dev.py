"""Development settings — debug on, permissive hosts, optional SQLite fallback."""

from .base import *  # noqa: F401, F403

DEBUG = True

ALLOWED_HOSTS = ["*"]

# Phone testing through a tunnel: the browser sends Origin https://<tunnel>, which Django must trust for POSTs.
CSRF_TRUSTED_ORIGINS = ["https://*.ngrok-free.app", "https://*.ngrok.app", "https://*.ngrok.io", *env.list("CSRF_TRUSTED_ORIGINS", default=[])]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")   # the tunnel terminates TLS and forwards http

EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")

try:
    import debug_toolbar  # noqa: F401

    # INSTALLED_APPS += ["debug_toolbar"]  # noqa: F405
    # MIDDLEWARE = ["debug_toolbar.middleware.DebugToolbarMiddleware"] + MIDDLEWARE  # noqa: F405
    INTERNAL_IPS = ["127.0.0.1", "localhost"]
except ImportError:
    pass

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "annoor-dev",
    }
}

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
