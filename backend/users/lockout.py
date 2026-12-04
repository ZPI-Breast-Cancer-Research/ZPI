"""A login that keeps failing is refused for a while, whoever tries it and from wherever.

Counted per login in the cache, not per account in the database: a login that does not exist is
locked the same way (so the lock does not tell which logins exist), and an attacker can hold an
account shut only while still guessing, never for good.
"""

import hashlib

from django.core.cache import cache

FAILURES_ALLOWED = 5
LOCK_MINUTES = 15
LOCKED = f"Zbyt wiele nieudanych prób. Spróbuj ponownie za {LOCK_MINUTES} minut."


def _key(login: str) -> str:
    return "login-failures:" + hashlib.sha256(login.strip().lower().encode()).hexdigest()


def is_locked(login: str) -> bool:
    return cache.get(_key(login), 0) >= FAILURES_ALLOWED


def record_failure(login: str) -> bool:
    """Count one failed attempt; True when this one locks the login."""
    key = _key(login)
    # the window starts at the first failure and is not extended by the later ones
    cache.add(key, 0, timeout=LOCK_MINUTES * 60)
    try:
        failures = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.add(key, 1, timeout=LOCK_MINUTES * 60)
        failures = 1
    return failures == FAILURES_ALLOWED


def clear(login: str) -> None:
    cache.delete(_key(login))
