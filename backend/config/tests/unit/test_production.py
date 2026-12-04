import pytest
from config.production import SECRET_KEY_MIN_LENGTH, problems

REDIS = "redis://:a-real-redis-password@redis:6379"

FIT = {
    "DJANGO_DEBUG": "0",
    "DJANGO_SECRET_KEY": "x" * SECRET_KEY_MIN_LENGTH,
    "POSTGRES_PASSWORD": "a-real-postgres-password",
    "ORTHANC_PASSWORD": "a-real-orthanc-password",
    "AWS_SECRET_ACCESS_KEY": "a-real-minio-password",
    "CELERY_BROKER_URL": f"{REDIS}/0",
    "CACHE_URL": f"{REDIS}/1",
}


def test_own_secrets_pass():
    assert problems(FIT) == []


@pytest.mark.parametrize("debug", ["1", "true", "True", "yes", "on"])
def test_debug_is_refused(debug):
    assert problems({**FIT, "DJANGO_DEBUG": debug}) == ["DJANGO_DEBUG must be 0"]


@pytest.mark.parametrize("key", ["change-me", "short", "change-me" + "x" * 60, ""])
def test_default_or_short_secret_key_is_refused(key):
    found = problems({**FIT, "DJANGO_SECRET_KEY": key})
    assert found == [f"DJANGO_SECRET_KEY must be random, {SECRET_KEY_MIN_LENGTH}+ characters"]


@pytest.mark.parametrize("name", ["POSTGRES_PASSWORD", "ORTHANC_PASSWORD", "AWS_SECRET_ACCESS_KEY"])
@pytest.mark.parametrize("value", ["", "mri", "orthanc", "minio-change-me", "Password"])
def test_default_passwords_are_refused(name, value):
    assert problems({**FIT, name: value}) == [f"{name} is a default or empty; set your own"]


def test_missing_password_is_refused():
    env = {k: v for k, v in FIT.items() if k != "POSTGRES_PASSWORD"}
    assert problems(env) == ["POSTGRES_PASSWORD is a default or empty; set your own"]


@pytest.mark.parametrize("name", ["CELERY_BROKER_URL", "CACHE_URL"])
@pytest.mark.parametrize(
    "value", ["redis://redis:6379/0", "redis://:redis-change-me@redis:6379/0", ""]
)
def test_redis_without_own_password_is_refused(name, value):
    assert problems({**FIT, name: value}) == [
        f"{name} needs the Redis password (redis://:<password>@redis:6379/<db>)"
    ]


def test_every_problem_is_listed():
    # all but DJANGO_DEBUG, which is off when unset
    assert len(problems({})) == 6
