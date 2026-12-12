# MRI Breast Analysis — Web Application with Expert-in-the-Loop Learning

## 1. Project goal

A web application for a hospital to analyse lesions in breast MRI, combining two sources of information:

1. **Image** — automatic lesion segmentation based on a DICOM series (nnU-Net v2).
2. **Radiology report** — automatic extraction of structured BI-RADS data from the report text (Bielik LLM + rules).

Both modules work in a **human-in-the-loop** scheme: the model proposes a result (a mask or filled-in fields), the radiologist verifies and corrects it, and the corrections return to the system as verified labels. Based on them, the models are periodically fine-tuned, evaluated and — after passing a quality gate — deployed as new versions. Versions are kept in the model registry: the database says which version is in use, MinIO holds its weights ([ADR 0005](docs/adr/0005-rejestr-wersji-modelu-segmentacji.md)).

The project is part of a broader research plan (ZPI + TransMed/ABM): structuring radiology reports → image segmentation → ultimately work on minimising surgical margins.

### Functional scope

- Upload of DICOM series (breast MRI) and the radiology report
- Automatic lesion segmentation (nnU-Net v2) with uncertainty estimation
- Automatic extraction of lesion parameters from the report (size, shape, margins, enhancement type, BI-RADS category, etc.)
- MRI visualisation with an overlaid mask in the viewer and **mask editing** by the radiologist
- Form for verifying and correcting data extracted from the report
- **Review queue** sorted by model uncertainty (active learning)
- **Lesion overview** — an integrated view: image + mask, quantitative metrics (volume, dimensions) and data from the report
- Model fine-tuning pipeline on corrections, with a quality gate and a version registry (database + MinIO); the admin compares versions and promotes, rejects or rolls back one

---

## 2. System architecture

![System architecture](docs/architecture.svg)

### 2.1 Entity-Relationship Diagram

```mermaid
erDiagram
    studies ||--o| segmentation_results : "has one mask"
    studies |o--o{ reports : "has reports"
    module_version |o--o{ segmentation_results : "seg version"
    module_version |o--o{ reports : "ocr version"
    module_version |o--o{ reports : "ext version"
    module_version ||--o{ module_usage_period : "was in use"
    users_user |o--o{ segmentation_results : "accepted by"
    users_user |o--o{ reports : "accepted by, requested by"
    users_user |o--o{ module_version : "proposed by, decided by"
    users_user |o--o{ audit_auditlog : "did"
```

---
This is the binding schema; the code is being migrated to it. Table definitions, relations, the rules the schema relies on and the storage architecture (Orthanc PACS & MinIO) are in [docs/database.md](docs/database.md).
## 3. Application modules

### 3.1 Segmentation

1. DICOM series upload → Orthanc → database record.
2. Celery task: DICOM → NIfTI conversion → `nnUNetv2_predict` with `--save_probabilities`.
3. The mask, metrics (volume, dimensions) and an **uncertainty score** are saved.
4. The mask is displayed in the viewer; the radiologist accepts it or corrects it with brush/eraser tools.
5. The corrected mask is stored in the database as a verified label.

### 3.2 Report data extraction

1. Radiology report → Bielik-7B (prompt with few-shot examples) → JSON with BI-RADS fields.
2. Rule-based post-processing (regex), among others for known model errors: confusing the distance from the nipple with the lesion dimensions, microcalcifications in a negation context.
3. The result and a per-field **uncertainty score** are saved.
4. A form next to the report text — the radiologist accepts or corrects the fields; a per-field diff is stored.

Running the extraction locally (photo of a report → OCR → LLM → JSON, PowerShell): see
[workers/extraction/README.md – Running the extraction worker](workers/extraction/README.md#running-the-extraction-worker-windows--powershell).

### 3.3 Lesion overview

An integrated view of a single lesion combining:
- the MRI image with the segmentation mask,
- quantitative metrics from the segmentation (volume, dimensions, intensity features),
- structured data extracted from the report,
- verification status and the model versions that produced the result.

It allows comparing data from the image and from the report (e.g. lesion size from the mask vs. the size given in the report).

---

## 4. ML pipeline — expert-in-the-loop learning

### 4.1 Cycle

```mermaid
flowchart LR
    P["Model prediction<br/>mask / JSON fields"] --> U["Uncertainty score"]
    U --> Q["Review queue<br/>most uncertain first"]
    Q --> R["Radiologist verifies<br/>and corrects"]
    R --> C["Correction saved<br/>as a label"]
    C --> T{"Correction threshold<br/>or manual trigger"}
    T --> F["Retraining / fine-tuning"]
    F --> E["Evaluation on the<br/>frozen test set"]
    E --> G{"Better than<br/>production?"}
    G -->|yes| S["Candidate →<br/>approval → in production"]
    G -->|no| X["Rejected,<br/>model unchanged"]
    S --> P
```

### 4.2 Active learning — selecting cases for review

The radiologist does not review cases in random order — the system shows first those the model is least certain about. This way every correction brings the most information.

| Module | Uncertainty measure |
|---|---|
| Segmentation | disagreement between the predictions of the 5 nnU-Net folds (ensemble); mean entropy of the probability maps within the lesion |
| Extraction | token logprobs of field values (when served by vLLM); LLM vs. regex disagreement; self-consistency (several calls, divergent answers) |

### 4.3 Retraining and quality gate

**Segmentation**
- Export of verified cases to the nnU-Net format (`imagesTr` / `labelsTr`).
- Fine-tuning from the weights of the current production model (`-pretrained_weights`, reduced number of epochs).
- Metrics: Dice, IoU, HD95 on the frozen test set.

**Extraction** — two stages:
- *From the start:* corrections feed a pool of few-shot examples; the most similar reports (embeddings) are selected for the prompt. The prompt + example set is versioned.
- *With a few hundred corrections:* LoRA/QLoRA fine-tuning of Bielik; adapters as subsequent model versions.
- An extraction version (`module_version`, module `ext`) is one configuration: the LLM model id, the prompt version, structured output and the few-shot examples. A researcher creates a draft from the version in use, changes it and proposes it; an admin puts it in use (models screen). The weights are not managed by MLflow aliases (for now): the LLM server loads the GGUF file from MinIO at start, so a new model file = replace `LLM_MODEL_FILE` in the `models` bucket and restart `llm-server`.
- Metrics: per-field precision / recall / F1 on the frozen test set.

**Quality gate rules**
- The test set is frozen and never used for training.
- A new version becomes a candidate only if it improves the main metric without significantly degrading the others (set by the training worker).
- Putting it in production requires human approval in the app (no automatic model replacement in a medical environment); the API changes its status in the database.

### 4.4 Model registry

Decided in [ADR 0005](docs/adr/0005-rejestr-wersji-modelu-segmentacji.md): no MLflow Model Registry.

- A version of a module is a row of `module_version` with its status (`new`, `candidate`, `production`, `archived`, `rejected`), metrics, who proposed and decided it, and for segmentation `weights_uri`.
- A segmentation version is published with `python -m workers.training.publishing <trainer folder> --by <login>` (in `worker-training`): only the files inference needs go to `models/seg/<version>/` in MinIO, with `weights_manifest.json` (SHA-256 and size per file) last. A published prefix never changes.
- The segmentation worker reads the `production` version at the start of each task, downloads its weights once into `SEGMENTATION_MODEL_CACHE` and checks them against the manifest. Promotion and rollback on the models screen therefore apply from the next study, without a restart; a study started on version N ends on N. Until a version is published the worker uses `SEGMENTATION_MODEL_DIR`.
- Rollback is putting an archived version back in production; nothing is deleted.

Whether MLflow stays for experiment tracking (training parameters, curves) is open (ADR 0005).

---

## 5. Component description

### Frontend
- **React + Cornerstone3D (own viewer)** — MRI visualisation with the mask, segmentation tools (brush, eraser) for correcting masks.
- DICOM and report upload, study list, review queue, extraction form, lesion overview, model versions panel.
- Each role sees only its screens: the radiologist adds and verifies studies, the researcher reads results and model metrics, the admin manages accounts and model versions and sees the audit log and system status.

### Backend — Django + Django REST Framework
- Business logic, authentication, roles: radiologist, researcher, admin.
- Audit log: every approval, correction and model decision with who and when; read-only.
- ORM: Patient → Study → DICOM Series / Report → Prediction → Correction; model versions.
- Django Admin as a data review panel.
- DRF exposes the REST API for the frontend.

### Asynchronous processing — Celery
- Separate `segmentation`, `extraction` and `training` queues, one worker per queue. Converting a corrected mask to DICOM SEG is a short CPU task with its own `segmentation-convert` queue, served by a second process of the segmentation worker (`worker-segmentation-convert`), so it does not wait behind GPU inference. With a single GPU, training tasks do not run in parallel with segmentation; with several GPUs, each queue has a dedicated card (`CUDA_VISIBLE_DEVICES`).
- The frontend receives a `task_id` and polls for the status (polling) or receives a notification (WebSocket).

### Models
- **nnU-Net v2** — 3D segmentation; target `3d_fullres` (or `3d_cascade_fullres`), 5-fold ensemble.
- **Bielik-7B** — report extraction; dev: LM Studio (quantised), target: vLLM (higher precision, logprobs, LoRA adapters).
- MONAI as an alternative library if needed.

### MLflow
- Tracking Server with the main PostgreSQL database as the backend and artifacts in MinIO (`s3://mlflow`); for experiment tracking only, whether it stays is open (ADR 0005).
- Not the model registry: which version is in production is in the database (section 4.4).

### Storage
- **Orthanc** — DICOM server (PACS) with DICOMweb; image source for the viewer.
- **PostgreSQL** — metadata, predictions, corrections, users, MLflow metadata.
- **File storage** (local FS or S3-compatible) — NIfTI, masks, dataset exports, weights of published model versions, MLflow artifacts.

---

## 6. Data model (core of the learning loop)

| Table | Key fields |
|---|---|
| `studies` | `orthanc_path`: the study in Orthanc |
| `reports` | one row per report: `study`, `source` (`scan` / `text` / `manual`), `status`, OCR text, `generated_report` (model), `accepted_report` and `field_checks` (radiologist), the OCR and extraction versions that produced it |
| `segmentation_results` | one mask per study: `status`, mask of the model, mask approved or corrected by the radiologist, `uncertainty`, the segmentation version |
| `module_version` | a version of one module (`seg` / `ocr` / `ext`): its configuration (OCR engine and settings, or LLM, prompt and few-shot examples), `status`, who proposed and decided, `dataset`, `metrics`, `mlflow_run_id` |
| `module_usage_period` | when a version was in use; a restored version has several periods |

A prediction and its correction are two columns of the same row (`generated_*` and `accepted_*`), so the pair the models learn from is always read together. Full definitions: [docs/database.md](docs/database.md).

---

## 7. Technology stack

| Layer | Technology |
|---|---|
| Backend | Django, Django REST Framework |
| Async tasks | Celery, Redis |
| ML segmentation | nnU-Net v2 (possibly MONAI) |
| NLP extraction | Bielik-7B (LM Studio → vLLM), regex, embeddings for few-shot selection |
| MLOps | model registry in PostgreSQL + MinIO (ADR 0005); MLflow Tracking |
| DICOM conversion | pydicom, nibabel |
| DICOM server (PACS) | Orthanc (DICOMweb) |
| Database | PostgreSQL |
| Frontend | React, Cornerstone3D (own viewer) |
| Containerisation | Docker / docker-compose |
| GPU | dev: RTX 4050 (6 GB); training and prod: GPU with more memory (to be decided) |

---

## 8. Repository structure

One folder per container of the architecture diagram. The API image has no ML dependencies;
each worker has its own image and requirements.

```
mri-breast-analysis/
├── backend/                 # Django API – no ML dependencies
│   ├── common/              # plain Python shared with the workers (no Django): storage.py (Minio)
│   ├── config/              # settings, urls, celery.py (shared Celery app, queue routing)
│   ├── users/
│   ├── patients/            # studies, reports, Orthanc client
│   ├── segmentation/        # DB models + API: mask predictions and corrections
│   ├── extraction/          # DB models + API: report field predictions and corrections
│   ├── review/              # review queue, uncertainty score
│   ├── mlops/               # ModelVersion, TrainingRun, champion alias
│   ├── requirements.txt
│   └── manage.py
├── workers/                 # Celery workers, one image each (build context: repo root)
│   ├── segmentation/        # queue "segmentation": inference (nnU-Net → mask, DICOM SEG),
│   │                        #   corrected mask → DICOM SEG for the viewer (queue "segmentation-convert")
│   ├── extraction/          # queue "extraction": scan from Minio → OCR → local LLM → JSON
│   └── training/            # queue "training": fine-tuning on corrections, new model version
├── infra/                   # configuration of third-party services
│   ├── gateway/             # nginx: UI, /api, /dicom-web (access checked by Django)
│   ├── llm-server/          # llama.cpp server, GGUF fetched from Minio
│   ├── minio/               # buckets: studies, masks, reports, models, mlflow
│   ├── mlflow/              # MLflow image with Postgres + S3 drivers
│   └── orthanc/             # orthanc.json, load-test-study.sh (sample MRI)
├── frontend/
│   ├── src/
│   │   ├── pages/           # one file per screen
│   │   ├── components/      # app shell, top bar, shared pieces
│   │   ├── auth/            # sign-in, roles and permissions
│   │   ├── dashboard/       # dashboard panels
│   │   ├── studies/         # study list, upload, report pairing
│   │   ├── review/          # verification: mask, BI-RADS form, drafts
│   │   ├── viewer/          # Cornerstone3D viewer, mask editing
│   │   ├── lesion-overview/ # lesion overview
│   │   ├── models/          # model versions, quality gate, metrics
│   │   ├── settings/        # account settings; accounts, audit log, system status for the admin
│   │   └── i18n/            # Polish UI texts
│   └── package.json
├── notebook/                # EDA
├── docker-compose.yml       # one service per box of docs/architecture.svg
├── docs/                    # architecture diagram, ZPI documentation, adr/
└── README.md
```

Workers write results to Postgres through the Django models: each worker image contains
`backend/` and Celery sets up Django on start. The API never imports worker code – it sends
tasks by name (`celery_app.send_task("extraction.run", ...)`) and `CELERY_TASK_ROUTES` picks
the queue.

---

## Getting started

### Prerequisites

- Docker with Docker Compose v2
- (optional, for local development outside containers) Python 3.12 and Node.js 24 LTS

### Run the stack

```bash
cp .env.example .env      # adjust values if needed (ports, secrets)
docker compose up --build
```

This starts `postgres`, `redis`, `minio`, `orthanc`, `mlflow`, `backend` (Django + DRF), `frontend` (React + Vite) and `gateway` (nginx). The backend applies database migrations on start; `/api/health` reports Orthanc and MLflow without requiring them. The Celery workers are in the `ml` compose profile, the local LLM server (`llm-server`) in the `llm` profile; neither is started by default:

```bash
docker compose --profile ml up --build               # + workers (LLM: LM Studio on the host)
docker compose --profile ml --profile llm up --build # + llama.cpp server with the GGUF from Minio
```

To create a Django superuser (for the Django admin panel):

```bash
docker compose exec backend python manage.py createsuperuser
```

For database seeding(with synthetic data)
```bash
docker compose exec backend python manage.py seed_demo_data --reset --count 20
```

Open the app through the gateway – it serves the UI, the API and the images (DICOMweb) on one origin:

| Service | URL |
|---|---|
| **App** | **http://localhost:8080** |
| Backend API – health | http://localhost:8080/api/health |
| Backend API – studies | http://localhost:8080/api/studies |

The gateway is the only service published on the host. If port `8080` is taken, change `GATEWAY_HOST_PORT` in `.env` (and keep `ORTHANC_PUBLIC_URL` in sync with it).

The UI calls `/api` on its own origin (`VITE_API_URL` empty). Requests to `/dicom-web` are allowed by Django (`/api/auth/orthanc`, nginx `auth_request`) and the gateway logs in to Orthanc itself (`ORTHANC_GATEWAY_AUTH`), so the browser never gets the Orthanc credentials.

Postgres, Redis, MinIO, Orthanc, MLflow, the backend and the Vite server are reachable only inside the docker network. To reach them directly while developing, publish them on this machine only (`127.0.0.1`):

```bash
cp docker-compose.dev-ports.yml docker-compose.override.yml   # git-ignored, read by docker compose on its own
docker compose up -d
```

| Service (with the dev ports) | URL |
|---|---|
| Django admin | http://localhost:8000/admin/ |
| MLflow UI | http://localhost:5000 |
| Minio console | http://localhost:9001 |
| Orthanc UI | http://localhost:8042/ui/app/ |

Change `POSTGRES_HOST_PORT` / `BACKEND_HOST_PORT` in `.env` if `5432` or `8000` is taken. Never use the dev ports on a server: they bypass the gateway and its login.

Redis requires a password (`REDIS_PASSWORD`, repeated in `CELERY_BROKER_URL` and `CACHE_URL`) and Orthanc has one account (`ORTHANC_USER` / `ORTHANC_PASSWORD`, also as base64 in `ORTHANC_GATEWAY_AUTH`). Set your own values in `.env`; docker compose refuses to start without them.

### Production

On a server, add `docker-compose.prod.yml`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile ml up -d --build   # + workers
```

- The gateway serves HTTPS on `GATEWAY_HTTPS_PORT` (443) and redirects HTTP (`GATEWAY_HTTP_PORT`, 80) to it. Put the hospital's certificate in `infra/gateway/certs/` as `tls.crt` and `tls.key` (git-ignored). Without them the gateway makes a 30-day self-signed certificate (a warning in its log), for a test only.
- The frontend is built into the gateway image and served by nginx; the backend runs on gunicorn; no source code is mounted.
- No service but the gateway can reach the internet (internal docker networks). The OCR models are downloaded into the extraction worker image at build time; the LLM must be the `llm-server` container (`--profile llm`, `LLM_BASE_URL=http://llm-server:8080/v1`), since LM Studio on the host is out of reach. Building the images still needs the internet.
- `DJANGO_PRODUCTION=1`: the backend and workers refuse to start with `DJANGO_DEBUG=1`, a short or default `DJANGO_SECRET_KEY` or the example passwords from `.env.example`; `seed_demo_data` does not run. Set `ORTHANC_PUBLIC_URL` and `CORS_ALLOWED_ORIGINS` to the `https://` address of the server.

What it sets up and checks: [docs/cybersecurity.md](docs/cybersecurity.md).

### Orthanc

Orthanc runs with the DICOMweb plugin (config in `infra/orthanc/orthanc.json`). It is also started by `docker compose up`; to run only Orthanc:

```bash
cp .env.example .env      # if not done yet
docker compose up -d orthanc
```

| Service | URL |
|---|---|
| Orthanc UI (dev ports only, see above) | http://localhost:8042/ui/app/ |
| DICOMweb (through the gateway) | http://localhost:8080/dicom-web/studies |

The login is `ORTHANC_USER` / `ORTHANC_PASSWORD` from `.env`, passed to Orthanc by `docker-compose.yml`. DICOM C-STORE listens on port `4242` (AET `ORTHANC`), published only with the dev ports.

The backend treats Orthanc as an external service reached via `ORTHANC_URL` (from inside the Docker network) and builds viewer links with `ORTHANC_PUBLIC_URL` (as seen from the browser). If both `ORTHANC_USER` and `ORTHANC_PASSWORD` are set, the backend sends them as HTTP basic auth.

`/api/health` always returns `200` while the API and database are up, and reports Orthanc as `"ok"`, `"unauthorized"` (credentials rejected) or `"unreachable"`. `/api/studies` returns `503` with an explanatory message when Orthanc is unreachable or rejects the credentials.

### Sample data (development)

Orthanc starts empty. `infra/orthanc/load-test-study.sh` downloads one breast MRI from the public Duke Breast Cancer MRI collection (NCI Imaging Data Commons, CC BY-NC 4.0) into `data/duke` and uploads it to the local Orthanc only. It needs `uv`, the stack running and the dev ports (Orthanc on `localhost:8042`):

```bash
infra/orthanc/load-test-study.sh                  # Breast_MRI_001
infra/orthanc/load-test-study.sh Breast_MRI_002   # another patient
```

Duke has no subtraction series and no report, so those parts can't be tried on it.

### Tests and checks

Every pull request runs CI (`.github/workflows/ci.yml`): ruff, backend and worker tests (extraction,
segmentation, training) against Postgres, and the frontend lint and build. A PR can be merged only when the `ci-ok` check passes.
To run the same checks locally before opening a PR:

```bash
uv run ruff check . && uv run ruff format --check .   # lint; `ruff format .` fixes the formatting
docker compose up -d postgres
docker compose run --rm backend pytest                 # backend
uv run pytest workers/extraction -p no:django         # extraction worker (CI also runs its DB tests)
cd frontend && npm run lint && npm run build           # frontend
```

Segmentation and training worker tests need their worker requirements (`pip install -r workers/training/requirements.txt`;
CI installs torch for CPU first): `pytest workers/segmentation workers/training`.

Where tests live and how they are split into unit and integration: [`docs/testing.md`](docs/testing.md).

## Git workflow

`master` is protected: all changes go through a pull request with at least 1 approval. No direct pushes, no force pushes.
A PR can be merged only when:

- the `ci-ok` check passes (see [Tests and checks](#tests-and-checks)),
- the branch is up to date with `master` (merge or rebase `master` into it if GitHub says it is behind),
- all review conversations are resolved.

A new push dismisses earlier approvals, so the reviewer approves the final version.

One branch per task, created from an up-to-date `master` and deleted after merge. Branch names follow `<area>/<short-description>`:

| prefix | area |
|---|---|
| `seg/` | segmentation (MRI, nnU-Net) |
| `ext/` | report data extraction |
| `backend/` | backend & infrastructure |
| `frontend/` | frontend |
| `docs/` | documentation |

Example: `seg/nnunet-baseline`. Other names are rejected on push (enforced by repository rulesets).

```bash
git switch master && git pull
git switch -c seg/my-task
# ...work, commit...
git push -u origin seg/my-task   # then open a PR on GitHub
```

## Data

Medical data (`.nii`, `.nii.gz`, `.dcm`, everything under `data/`) is **never** committed; see `.gitignore`.
The only exception is `data/splits/*.csv`: split definitions containing patient IDs only, no image data.

### Frozen test set

`data/splits/frozen_split_official.csv`: official MAMA-MIA split, 1,200 train / 306 test.
**Do not modify it.** Train and cross-validate on the train cases only; the test set is used once, for final evaluation.
Background and dataset analysis: `notebook/01_eda_mamamia_segmentation.ipynb`.
