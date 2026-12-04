import os

from celery import Celery
from celery.signals import after_setup_logger, after_setup_task_logger

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("mri")
app.config_from_object("django.conf:settings", namespace="CELERY")


@after_setup_logger.connect
@after_setup_task_logger.connect
def _redact_pesel(logger, **kwargs):
    """Celery replaces the logging handlers in a worker, so the PESEL filter goes on its own."""
    from common.log_redaction import install

    install(logger)
