"""What a production deployment must not start with (DJANGO_PRODUCTION=1, docker-compose.prod.yml).

settings.py calls problems() on start and refuses to run with any; the backend and every worker
read the same settings, so none of them starts with a development secret.
"""

# values from .env.example and the old defaults; a deployment sets its own
_DEFAULT_MARKERS = ("change-me", "changeme")
_DEFAULT_PASSWORDS = {"", "mri", "orthanc", "minio", "redis", "password", "admin"}
SECRET_KEY_MIN_LENGTH = 50


def problems(env: dict[str, str]) -> list[str]:
    """Settings unfit for production, one message per setting (empty: all fine)."""
    found = []
    if env.get("DJANGO_DEBUG", "").strip().lower() in ("1", "true", "yes", "on"):
        found.append("DJANGO_DEBUG must be 0")
    key = env.get("DJANGO_SECRET_KEY", "")
    if len(key) < SECRET_KEY_MIN_LENGTH or _looks_default(key):
        found.append(f"DJANGO_SECRET_KEY must be random, {SECRET_KEY_MIN_LENGTH}+ characters")
    for name in ("POSTGRES_PASSWORD", "ORTHANC_PASSWORD", "AWS_SECRET_ACCESS_KEY"):
        if _looks_default(env.get(name, "")):
            found.append(f"{name} is a default or empty; set your own")
    for name in ("CELERY_BROKER_URL", "CACHE_URL"):
        if _looks_default(env.get(name, "")) or "@" not in env.get(name, ""):
            found.append(f"{name} needs the Redis password (redis://:<password>@redis:6379/<db>)")
    return found


def _looks_default(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered in _DEFAULT_PASSWORDS or any(marker in lowered for marker in _DEFAULT_MARKERS)
