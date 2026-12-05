"""Django settings – every deployment-specific value comes from the environment (.env)."""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CORS_ALLOWED_ORIGINS=(list, []),
    POSTGRES_HOST=(str, "localhost"),
    POSTGRES_PORT=(int, 5432),
    ORTHANC_URL=(str, "http://orthanc:8042"),
    ORTHANC_PUBLIC_URL=(str, "http://localhost:8042"),
    ORTHANC_USER=(str, ""),
    ORTHANC_PASSWORD=(str, ""),
    CELERY_BROKER_URL=(str, "redis://localhost:6379/0"),
    MLFLOW_TRACKING_URI=(str, "http://mlflow:5000"),
    LLM_BASE_URL=(str, ""),
    CACHE_URL=(str, ""),
    TRUSTED_PROXIES=(int, 1),
    DJANGO_PRODUCTION=(bool, False),
    SESSION_IDLE_MINUTES=(int, 60),
    SESSION_MAX_HOURS=(int, 12),
    RETRAIN_THRESHOLD=(int, 50),
    RETRAIN_HOUR=(int, 2),
    RETRAIN_STALE_MINUTES=(int, 60),
    RETRAIN_HOLDOUT_PCT=(int, 20),
)

# Local runs outside docker: pick up the repo-level .env if present.
_env_file = BASE_DIR.parent / ".env"
if _env_file.exists():
    environ.Env.read_env(_env_file)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DJANGO_DEBUG")

# The production profile (docker-compose.prod.yml): refuses development secrets and sends cookies
# only over HTTPS, which the gateway terminates.
PRODUCTION = env("DJANGO_PRODUCTION")
if PRODUCTION:
    import os

    from django.core.exceptions import ImproperlyConfigured

    from config.production import problems

    if found := problems(dict(os.environ)):
        raise ImproperlyConfigured("Not fit for production: " + "; ".join(found))

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # the gateway says whether the browser used HTTPS (HSTS is set there too)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Sessions (users/session_timeout.py): end after an idle hour, at most a long shift after sign-in.
SESSION_IDLE_MINUTES = env("SESSION_IDLE_MINUTES")
SESSION_MAX_HOURS = env("SESSION_MAX_HOURS")
SESSION_COOKIE_AGE = SESSION_IDLE_MINUTES * 60
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "users",
    "patients",
    "extraction",
    "segmentation",
    "mlops",
    "common",
    "audit",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "users.session_timeout.SessionTimeoutMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB"),
        "USER": env("POSTGRES_USER"),
        "PASSWORD": env("POSTGRES_PASSWORD"),
        "HOST": env("POSTGRES_HOST"),
        "PORT": env("POSTGRES_PORT"),
        "OPTIONS": {"connect_timeout": 3},
    }
}

AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    # 12, as the sign-in and account forms ask
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Europe/Warsaw"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    # the session cookie only: no Basic auth, which would take guessed passwords without CSRF
    "DEFAULT_AUTHENTICATION_CLASSES": ["common.authentication.SessionAuthentication401"],
    # a view open to anyone says so itself (sign-in, health)
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # attempts with a password from one address (users.views.PasswordThrottle); a login that keeps
    # failing is locked on top of that (users.lockout)
    "DEFAULT_THROTTLE_RATES": {"password": "10/min"},
    # proxies in front of the backend (the gateway): the client's address is the one they add to
    # X-Forwarded-For, for the throttle and the audit log
    "NUM_PROXIES": env("TRUSTED_PROXIES"),
    # every error leaves the API as {"code", "detail"} (common/errors.py)
    "EXCEPTION_HANDLER": "common.exception_handler.api_exception_handler",
}
CORS_ALLOW_CREDENTIALS = True

# Throttle counts and login locks. Shared between processes only in Redis; the in-process cache is
# for tests and a single runserver.
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": env("CACHE_URL")}
        if env("CACHE_URL")
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    )
}

CORS_ALLOWED_ORIGINS = env("CORS_ALLOWED_ORIGINS")

CSRF_TRUSTED_ORIGINS = env("CORS_ALLOWED_ORIGINS")

# Orthanc is an external service (separate setup); the backend only talks to it over HTTP.
ORTHANC_URL = env("ORTHANC_URL").rstrip("/")
ORTHANC_PUBLIC_URL = env("ORTHANC_PUBLIC_URL").rstrip("/")
# Optional HTTP basic auth – used only when both are set.
ORTHANC_USER = env("ORTHANC_USER")
ORTHANC_PASSWORD = env("ORTHANC_PASSWORD")

MLFLOW_TRACKING_URI = env("MLFLOW_TRACKING_URI").rstrip("/")

# The LLM server of the extraction worker (OpenAI-compatible); the models screen lists its models.
LLM_BASE_URL = env("LLM_BASE_URL").rstrip("/")

# One console handler with the PESEL filter (common/log_redaction.py). The "django" logger is
# set here too: its default handler would print without the filter.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact_pesel": {"()": "common.log_redaction.RedactPesel"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "filters": ["redact_pesel"]},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

CELERY_BROKER_URL = env("CELERY_BROKER_URL")

# Retraining on corrections (ADR 0006, backend/mlops/training_runs.py): new corrections needed to
# start, the hour of the nightly window, and how long a running training may go without a
# heartbeat before it is marked failed
RETRAIN_THRESHOLD = env("RETRAIN_THRESHOLD")
RETRAIN_HOUR = env("RETRAIN_HOUR")
RETRAIN_STALE_MINUTES = env("RETRAIN_STALE_MINUTES")
# share of patients whose verified studies go to the hospital test set (ADR 0007); changing it
# moves no study that already has a role
RETRAIN_HOLDOUT_PCT = env("RETRAIN_HOLDOUT_PCT")
CELERY_TASK_ROUTES = {
    "segmentation.correction_from_dicom_seg": {"queue": "segmentation-convert"},
    "segmentation.*": {"queue": "segmentation"},
    "extraction.*": {"queue": "extraction"},
    "training.*": {"queue": "training"},
}
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
