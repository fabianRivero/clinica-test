"""App config that mounts the project's admin site as the default one.

Django 5 resolves ``admin.site`` lazily through
``django.contrib.admin.sites.DefaultAdminSite``, which instantiates the
class named by ``default_site`` of the app config with the ``admin``
label. Pointing that at :class:`config.admin_site.ClinicAdminSite` keeps
every ``@admin.register`` working (they all register into the default
site) while giving us the throttled login.

It lives here, and not in ``config/apps.py``, because ``config`` is an
installed app: a single AppConfig subclass inside ``config/apps.py``
would become the default config for that app.
"""

from django.contrib.admin.apps import AdminConfig


class ClinicAdminConfig(AdminConfig):
    """The ``admin`` app, with our own AdminSite."""

    default_site = "config.admin_site.ClinicAdminSite"
    name = "django.contrib.admin"
    label = "admin"
