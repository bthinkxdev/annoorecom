"""Dashboard admin.

The custom dashboard UI (see dashboard/urls.py) is the primary staff surface.
Models not yet covered by a bespoke dashboard screen (currencies, reference
data and similar low-traffic models)
remain fully manageable through Django's built-in admin at /admin/, where each
owning app already registers them. No additional registration is required here.
"""
