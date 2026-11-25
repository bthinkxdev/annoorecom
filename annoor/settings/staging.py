"""Staging settings — production-like with debug off and strict hosts."""

from .base import *  # noqa: F401, F403
from django.core.exceptions import ImproperlyConfigured

from .base import ALLOWED_HOSTS, SECRET_KEY, env

DEBUG = env.bool("DEBUG", default=False)

# staging is internet-facing too: never run it on the public development key or open hosts
if SECRET_KEY.startswith("django-insecure"):
    raise ImproperlyConfigured("Set a strong SECRET_KEY in the environment for staging.")
if "*" in ALLOWED_HOSTS or ALLOWED_HOSTS == ["localhost", "127.0.0.1"]:
    raise ImproperlyConfigured("Set ALLOWED_HOSTS to the real staging domain(s).")

TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=1)

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
