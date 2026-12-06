"""Verify CACHES wiring in settings.py.

The production deployment runs Gunicorn with multiple workers, so the
Django cache must be shared across processes.  When ``REDIS_URL`` is set,
``settings.CACHES`` must point to ``django.core.cache.backends.redis.RedisCache``;
otherwise it falls back to ``LocMemCache`` (safe for single-process dev).
"""

import importlib
import os
from unittest import mock

import pytest


def _reload_settings():
    """Force a fresh import of the settings module."""
    import config.settings as mod

    return importlib.reload(mod)


class TestCacheSettings:
    """settings.CACHES is wired correctly to REDIS_URL."""

    def test_redis_url_set_uses_redis_backend(self):
        with mock.patch.dict(os.environ, {"REDIS_URL": "redis://10.0.0.1:6379/2"}):
            settings = _reload_settings()
        assert settings.CACHES["default"]["BACKEND"] == (
            "django.core.cache.backends.redis.RedisCache"
        )
        assert settings.CACHES["default"]["LOCATION"] == "redis://10.0.0.1:6379/2"

    def test_redis_url_unset_uses_locmem(self):
        env = os.environ.copy()
        env.pop("REDIS_URL", None)
        with mock.patch.dict(os.environ, env, clear=True):
            settings = _reload_settings()
        assert settings.CACHES["default"]["BACKEND"] == (
            "django.core.cache.backends.locmem.LocMemCache"
        )

