# Database schema

This is the binding schema of the application database. The models in `backend/` follow it; a
change to the schema changes this document in the same pull request.

```mermaid
erDiagram
    studies ||--o| segmentation_results : "has one mask"
    studies |o--o{ reports : "has reports"
    module_version |o--o{ segmentation_results : "seg version"
    module_version |o--o{ reports : "ocr version"
    module_version |o--o{ reports : "ext version"
    module_version ||--o{ module_usage_period : "was in use"
    module_version |o--o{ training_run : "base version"
    module_version |o--o| training_run : "result version"
    training_run ||--o{ training_case : "frozen set"
    studies |o--o{ training_case : "used in"
    users_user |o--o{ segmentation_results : "accepted by"
    users_user |o--o{ reports : "accepted by, requested by"
    users_user |o--o{ module_version : "proposed by, decided by"
    users_user |o--o{ module_usage_period : "decided by"
    users_user |o--o{ training_run : "requested by"
    users_user |o--o{ audit_auditlog : "did"

    studies {
        int id PK
        string orthanc_path UK
        string training_role
    }
    reports {
        int id PK
        int study_id FK
        string source
        string status
        int ocr_model_id FK
        int model_id FK
        json generated_report
        json accepted_report
    }
    segmentation_results {
        int id PK
        int study_id FK, UK
        int model_id FK
        string status
        string generated_path
        string accepted_path
    }
    module_version {
        int id PK
        string module
        string version
        string status
        string dataset
        json metrics
    }
    module_usage_period {
        int id PK
        int module_version_id FK
        datetime started_at
        datetime ended_at
    }
    training_run {
        int id PK
        string module
        string status
        string version
        int base_version_id FK
        int result_version_id FK, UK
    }
    training_case {
        int id PK
        int run_id FK
        int study_id FK
        string role
    }
    users_user {
        int id PK
        string username
        string role
    }
    audit_auditlog {
        int id PK
        int user_id FK
        string kind
    }
```

## 1. PostgreSQL tables

The same database also holds the tables of MLflow (`model_versions`, `registered_models`, `runs`,
...). They belong to MLflow and are not described here; application tables must not reuse their names.

### `studies`

A study in the Orthanc PACS. Images and patient data stay in Orthanc.

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `orthanc_path` | varchar, unique | Orthanc's id of the study. |
| `training_role` | varchar, nullable | `train`, `test` (hospital test set) or `excluded` ([ADR 0007](adr/0007-dane-dotrenowania.md)). Empty until the first training run after the study is verified; shared by the studies of one patient; never changes, except to `excluded`, which is final. |

### `reports`

One row per report through its whole life: uploaded, processed (OCR, then LLM), verified by a
radiologist. A report has one result; processing it again overwrites the result unless it is verified.

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `study_id` | integer (FK → `studies`), nullable | Empty for a report without a study. Set to empty when the study is deleted. |
| `report_path` | varchar, nullable | Key of the file in the MinIO `reports` bucket. Empty for a manual report. |
| `source` | varchar | `scan` (image: .jpg, .jpeg, .png, read by OCR), `text` (.txt, no OCR), `manual` (form filled in by the radiologist, no file). Set by the backend. |
| `assigned_at` | datetime | When the report was assigned to its study. The active report of a study is the one assigned last. |
| `status` | varchar | `UPLOADED` → `PENDING` → `PROCESSING` → `COMPLETED` or `FAILED`; after review `APPROVED`, `CORRECTED` or `REJECTED`. |
| `failed_step` | varchar | `ocr` or `llm`: the step that failed. Empty when the run failed before OCR (download, a version the worker cannot run). |
| `error` | text | Why the processing failed; never contains report text. |
| `ocr_model_id` | integer (FK → `module_version`, module `ocr`) | Empty for `text` and `manual`. |
| `ocr_text` | text | The normalised report text that was sent to the LLM. |
| `ocr_confidence` | float | Mean confidence of the OCR read. |
| `ocr_seconds` | float | |
| `ocr_engine_version` | varchar | Version of the OCR library at the time of the read. |
| `page_rotations` | json | Rotation detected for each page. |
| `model_id` | integer (FK → `module_version`, module `ext`) | Empty for `manual`. |
| `generated_report` | json | The form filled in by the model, in the worker schema (`workers/extraction/schema.py`). |
| `uncertainty` | float | How much to doubt the result, 0–1. |
| `warnings` | json | Fields of `generated_report` that do not follow from the report text. |
| `llm_seconds` | float | |
| `attempts` | integer | LLM attempts needed for a valid answer. |
| `schema_version` | varchar | Version of the form schema `generated_report` and `accepted_report` follow. |
| `accepted_report` | json | The form approved by the radiologist, same schema as `generated_report`. |
| `field_checks` | json | The radiologist's check of each field by its path in the form: `{"zmiany.0.birads": "confirmed" \| "corrected" \| "unverified"}`. |
| `accepted_by_id` | integer (FK → `users_user`) | |
| `accepted_at` | date | |
| `requested_by_id` | integer (FK → `users_user`) | Who ordered the processing. |
| `created_at` | datetime | When the report was uploaded or the manual form was saved. |
| `updated_at` | datetime | Last change; lets a stage stuck in `PROCESSING` be detected. |

The JSON columns hold one document each, written and read as a whole; its shape is checked by the
schema in code, not by the database.

### `segmentation_results`

The mask of a study. A study has at most one.

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `study_id` | integer (FK → `studies`), unique | Deleted together with the study. |
| `model_id` | integer (FK → `module_version`, module `seg`) | |
| `status` | varchar | `PENDING` → `PROCESSING` → `COMPLETED` or `FAILED`; after review `APPROVED`, `CORRECTED` or `REJECTED`. |
| `error` | text | Why the segmentation failed. |
| `uncertainty` | float | |
| `generated_path` | varchar | Mask of the model in the MinIO `masks` bucket. |
| `accepted_path` | varchar | Mask approved or corrected by the radiologist. |
| `input_series_ids` | json | Orthanc series used as the input. |
| `model_seg_series_uid`, `model_seg_sop_uid` | varchar | DICOM SEG of the model mask in Orthanc. |
| `approved_seg_series_uid`, `approved_seg_sop_uid` | varchar | DICOM SEG of the approved mask in Orthanc. |
| `measurements` | json | `volume_ml` and `dimensions_mm` of the model mask. |
| `accepted_by_id` | integer (FK → `users_user`) | |
| `accepted_at` | date | |
| `created_at`, `updated_at` | datetime | |

### `module_version`

A version of one processing module. Three kinds of version share the table; the columns of the
other kinds stay empty. A version can be edited only in status `new`; once proposed it does not change. An `ext` version goes `new` → `candidate` (proposed) → `production` or `rejected`; a proposal brings back an `archived` version with `restore`. One proposal per module waits at a time. At most one version per module is in `production` (partial
unique index `one_version_in_use`). When a fine-tuned `seg` version was trained and on how many
studies is in its `training_run` and `training_case` rows.

| Column | Type | Module | Description |
| :--- | :--- | :--- | :--- |
| `id` | integer (PK) | all | |
| `module` | varchar | all | `seg` (segmentation model), `ocr` (OCR engine and settings), `ext` (LLM, prompt and few-shot examples). |
| `name` | varchar | all | |
| `version` | varchar | all | Unique together with `module`. |
| `status` | varchar | all | `new`, `training`, `candidate`, `production`, `archived`, `rejected`. |
| `proposed_by_id` | integer (FK → `users_user`) | all | |
| `proposed_at` | datetime | all | |
| `reason` | text | all | Reason of the proposal or the decision. |
| `restore` | boolean | all | The proposal brings back an archived version. |
| `decided_by_id` | integer (FK → `users_user`) | all | Who promoted or rejected the version. |
| `ocr_engine` | varchar | `ocr` | |
| `ocr_settings` | json | `ocr` | `{"lang", "orientation", "unwarp", "detect_orientation"}`. |
| `llm_model` | varchar | `ext` | Model id on the LLM server; required to propose a version. |
| `prompt_version` | varchar | `ext` | |
| `structured_output` | boolean | `ext` | Whether the LLM is forced to answer in the form schema. |
| `few_shot_examples` | json | `ext` | List of `{report, output, report_id?}`; the whole set is one value, as it goes into the prompt. `report_id` marks an example taken from a verified report, which the evaluation of the version leaves out. |
| `weights_uri` | varchar | `seg` | `s3://models/seg/<version>/` holding the published weights and `weights_manifest.json` ([ADR 0005](adr/0005-rejestr-wersji-modelu-segmentacji.md)); empty: the worker uses `SEGMENTATION_MODEL_DIR`. |
| `dataset` | varchar | all | Name of the set the version was trained on and its metrics were computed on; written by the worker. |
| `metrics` | json | all | See below. |
| `metrics_cases` | integer | all | Number of cases the metrics were computed on. |
| `gate` | json | seg | Quality gate of a fine-tuned version (ADR 0009): `[{rule, threshold, value, baseline, studyNumber, passed}]`, the frontend's `GateCheck`; null when not computed. |
| `mlflow_run_id` | varchar | all | |
| `created_at` | datetime | all | |

Keys of `metrics`:

| Module | Keys |
| :--- | :--- |
| `seg` | `dice`, `hd95` (mm), `iou`, `dice_small`, `volume_error_pct`; from the gate (ADR 0009) also `hospital`: `{dice, hd95, cases, base_dice}` on the run's hospital test studies |
| `ocr` | `cer`, `word_error`, `worst_cer`, `mean_confidence`, `seconds_per_page` |
| `ext` | `field_accuracy` (per field), `f1`, `precision`, `recall` |

### `module_usage_period`

When a version was in use. A restored version has more than one period. At most one period per
module is open at a time; it changes in one transaction with `module_version.status`.

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `module_version_id` | integer (FK → `module_version`) | |
| `started_at` | datetime | |
| `ended_at` | datetime, nullable | Empty while the version is in use. |
| `decided_by_id` | integer (FK → `users_user`) | |

### `training_run`

One fine-tuning, from the start button to its end ([ADR 0006](adr/0006-przebieg-dotrenowania.md)).
The version it trains gets a `module_version` row only once its weights are published (ADR 0005).
At most one run per module is `queued` or `running` (partial unique index
`one_active_training_run`). Written through `backend/mlops/training_runs.py`, by the API and by
the training worker.

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `module` | varchar | `seg` for now. |
| `status` | varchar | `queued` → `running` → `succeeded`, `failed` or `cancelled`. |
| `version` | varchar | Name of the version the run publishes: `<base version>-r<id>`. |
| `base_version_id` | integer (FK → `module_version`), nullable | The version in use when the run started. |
| `result_version_id` | integer (FK → `module_version`), unique, nullable | The version the run published. |
| `trigger` | varchar | `manual` or `scheduled`. |
| `requested_by_id` | integer (FK → `users_user`), nullable | |
| `celery_task_id` | varchar | The `training.run` task; stopping the run revokes it. |
| `created_at`, `started_at`, `finished_at` | datetime | |
| `heartbeat_at` | datetime, nullable | Last sign of life from the worker; a running run without one for `RETRAIN_STALE_MINUTES` is marked `failed`. |
| `epoch`, `epochs` | integer, nullable | Progress; the models screen computes the ETA from them. |
| `error` | text | Why the run failed. |

### `training_case`

One study in the frozen set of a training run (ADR 0007), written when the run starts. Unique per
(`run_id`, `study_id`).

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `run_id` | integer (FK → `training_run`) | |
| `study_id` | integer (FK → `studies`), nullable | Set to empty when the study is deleted; the row stays, so the version still says how many cases it used. |
| `role` | varchar | `train` or `test`: the study's `training_role` when frozen. |
| `mask_status` | varchar | `APPROVED` or `CORRECTED` when frozen. |
| `accepted_path` | varchar | The mask in the `masks` bucket. |
| `mask_sha256` | varchar | Filled by the training worker: the mask it used. |
| `images_sha256` | json | Filled by the training worker: channel → SHA-256 of the exported NIfTI. |
| `excluded_reason` | text | Why the export left the case out of this run (e.g. another grid than the mask). |

### `users_user`

The Django user (`username`, `password`, `first_name`, `last_name`, `email`, `is_active`, ...) with:

| Column | Type | Description |
| :--- | :--- | :--- |
| `role` | varchar | `radiologist`, `researcher`, `admin`. |
| `is_first_login` | boolean | The user has to change the password. |
| `pwz` | varchar, unique | Medical licence number. |

### `audit_auditlog`

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | integer (PK) | |
| `timestamp` | datetime | |
| `user_id` | integer (FK → `users_user`) | |
| `fallback_login`, `fallback_name` | varchar | Who it was, kept when the account is gone or the login failed. |
| `kind` | varchar | Kind of event (`audit/models.py`). |
| `object` | varchar | What the event was about. |
| `detail` | text | |
| `ip_address` | inet | |

### Relations

| Relation | Kind | When the parent is deleted |
| :--- | :--- | :--- |
| `studies` → `segmentation_results` | 1 : 0..1 | the mask is deleted |
| `studies` → `reports` | 1 : N | the report stays, without a study |
| `module_version` → `segmentation_results` | 1 : N | the field is emptied |
| `module_version` → `reports` (`ocr_model_id`, `model_id`) | 1 : N each | the field is emptied |
| `module_version` → `module_usage_period` | 1 : N | the periods are deleted |
| `users_user` → `reports`, `segmentation_results`, `module_version`, `module_usage_period`, `audit_auditlog` | 1 : N | the field is emptied |

### Rules the schema relies on

* A report belongs to at most one study. A study can have several reports; the one assigned last is active.
* Uploading a report computes nothing. Processing starts on demand and when the report is assigned to a study.
* A verified mask or report form is never replaced. A result that is not verified is overwritten by a new run.
* A study is closed when both its mask and its active report form are verified.
* A new version is compared with the one in use in one run on the same cases; those runs go to MLflow, not to these tables.
* Forms filled in by hand (`source = manual`) are not counted in the extraction statistics.

## 2. Orthanc PACS

* **Linked from:** `studies.orthanc_path`, and the DICOM SEG UIDs in `segmentation_results`.
* **Stores:** raw DICOM files, patient personal data and the masks as DICOM SEG.

## 3. MinIO object storage

| Bucket | Linked by | Description |
| :--- | :--- | :--- |
| `masks` | `segmentation_results.generated_path`, `segmentation_results.accepted_path` | Masks of the model and masks approved or corrected by the radiologist. |
| `reports` | `reports.report_path` | Uploaded report files (scans and text). |
| `models` | `module_version.weights_uri` | Published segmentation versions under `seg/<version>/`: the files inference needs and `weights_manifest.json`, uploaded last; a prefix never changes once published. Also the GGUF file of the LLM server (`LLM_MODEL_FILE`). |
| `mlflow` | `module_version.mlflow_run_id` | Model weights and artifacts, managed by MLflow. |

## 4. Differences from the current code

None: the models in `backend/` follow this document. A change to the schema changes this document
in the same pull request.
