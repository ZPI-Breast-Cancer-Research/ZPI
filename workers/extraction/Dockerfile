FROM python:3.12-slim

# PADDLE_PDX_CACHE_HOME: PaddleOCR models (~150 MB), downloaded into the image at build time
# (fetch_models.py), so the worker needs no internet when it runs. In development compose mounts
# a volume there (filled from the image when new); production uses the image's copy.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/backend \
    PADDLE_PDX_CACHE_HOME=/models/paddlex

RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt backend/
COPY workers/extraction/requirements*.txt workers/extraction/
RUN pip install --no-cache-dir -r backend/requirements.txt \
    -r workers/extraction/requirements-paddle.txt

# Unprivileged user; the model directory is created here so a new named volume inherits its owner.
RUN useradd --create-home --uid 1000 worker \
    && mkdir -p "$PADDLE_PDX_CACHE_HOME" && chown worker "$PADDLE_PDX_CACHE_HOME"

# Before the code, so a code change does not download the models again. OCR_LANG as the worker's.
ARG OCR_LANG=pl
COPY workers/extraction/fetch_models.py /tmp/fetch_models.py
USER worker
RUN python /tmp/fetch_models.py "$OCR_LANG"
USER root

COPY backend backend
COPY workers/__init__.py workers/
COPY workers/extraction workers/extraction

USER worker

# One process: each process loads its own copy of the OCR models, and the single LLM server is
# the bottleneck anyway.
CMD ["celery", "-A", "config", "worker", "-Q", "extraction", "-I", "workers.extraction.tasks", \
     "--concurrency=1", "--loglevel=info"]
