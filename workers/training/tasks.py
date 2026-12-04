"""The training worker's Celery task (ADR 0006).

Runs in worker-training (PYTHONPATH /app:/app/backend), so the run is updated through
mlops.training_runs, the same module the API starts and stops it with.
"""

import logging

from config.celery import app

logger = logging.getLogger(__name__)

NOT_IMPLEMENTED = (
    "Dotrenowanie nie jest jeszcze zaimplementowane: dane, fine-tuning i bramka czekają na "
    "osobny ADR (ADR 0006)."
)


@app.task(name="training.run")
def run(training_run_id: int) -> None:
    """queued -> running -> failed, until the fine-tuning exists.

    A run cancelled while it waited in the queue is left as it is. Any error ends the run as
    failed with the reason, so the models screen shows it and a new run can start (P2 2a).
    """
    from mlops import training_runs

    try:
        training_runs.begin(training_run_id)
    except training_runs.RunEnded:
        logger.info("Training run %s was stopped before it started", training_run_id)
        return
    try:
        raise NotImplementedError(NOT_IMPLEMENTED)
    except Exception as error:
        logger.exception("Training run %s failed", training_run_id)
        training_runs.fail(training_run_id, str(error))
