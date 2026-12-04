import pytest


@pytest.fixture(autouse=True)
def fast_password_hasher(settings):
    """The production hasher takes ~2 s per user; tests only need passwords to round-trip."""
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def fresh_cache():
    """Throttle counts and login locks live in the cache: one test must not lock the next."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()
