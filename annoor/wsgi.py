"""WSGI config for annoor."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "annoor.settings")

application = get_wsgi_application()
