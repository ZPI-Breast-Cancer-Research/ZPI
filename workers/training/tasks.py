from config.celery import app


@app.task(name="training.run", acks_late=False)
def run(version_id: int) -> None:
    """Train, evaluate and propose one segmentation version (docs/active-learning.md).

    acks_late off: a run lasts hours and a redelivered message after a worker restart would
    start a second one over the same dataset folder; a broken run is retried by the nightly check.
    """
    from workers.training.segmentation import retrain

    retrain.run(version_id)


@app.task(name="training.check")
def check() -> str | None:
    """The nightly check (CELERY_BEAT_SCHEDULE): start training when enough corrections are in."""
    from mlops import retraining

    version = retraining.maybe_start()
    return version.version if version else None
