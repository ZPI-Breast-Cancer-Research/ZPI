"""One active-learning run of the segmentation model, from frozen data to a CANDIDATE.

training.run calls ``run`` with a ModelVersion in TRAINING created by mlops/retraining.py.
Steps (docs/active-learning.md):

1. export the verified masks of the version (TrainingCase) with their images, from Orthanc and
   the masks bucket, as NIfTI on the model grid;
2. build the nnU-Net dataset (al_dataset.py), plans of Dataset501, preprocess;
3. fine-tune from the base version (or train from scratch for a full run), export the folder;
4. the candidate and the version in use predict the same cases; gate.py decides;
5. CANDIDATE with the metrics, or REJECTED with the reasons. A run that breaks gives its data
   back (retraining.broke) and the next night tries again.
"""

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import nibabel as nib
import numpy as np
from common.storage import BUCKET_MASKS, download_file
from django.utils import timezone
from mlops import retraining
from mlops.models import ModelVersion, TrainingCase
from patients.orthanc_client import OrthancClient

from workers.segmentation.channels import CHANNELS
from workers.segmentation.conversion import Status, convert_study
from workers.segmentation.models.registry import get_segmentation_model
from workers.training.segmentation import al_dataset, finetune, gate
from workers.training.segmentation.build_nnunet_dataset import (
    DATASET_DIRNAME as BASE_DATASET_DIRNAME,
)
from workers.training.segmentation.build_nnunet_dataset import (
    DATASET_ID as BASE_DATASET_ID,
)
from workers.training.segmentation.build_nnunet_dataset import read_manifest
from workers.training.segmentation.evaluate import CaseInfo, evaluate_case, read_fold_cases

logger = logging.getLogger(__name__)


def _env(name: str, default: str) -> str:
    return os.getenv(name) or default


@dataclass(frozen=True)
class Config:
    mamamia_root: Path
    manifest: Path
    models_root: Path
    nnunet_raw: Path
    nnunet_preprocessed: Path
    default_model_dir: Path
    first_dataset_id: int
    finetune_epochs: int
    finetune_lr: float
    full_epochs: int
    full_lr: float
    oversample: int
    max_drop: float
    app_margin: float
    min_app: int

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            mamamia_root=Path(_env("RETRAIN_MAMAMIA_ROOT", "/data/mamamia")),
            manifest=Path(_env("RETRAIN_MAMAMIA_MANIFEST", "/data/manifests/mamamia.csv")),
            models_root=Path(_env("SEGMENTATION_MODELS_ROOT", "/data/models")),
            nnunet_raw=Path(_env("nnUNet_raw", "/data/nnunet/raw")),
            nnunet_preprocessed=Path(_env("nnUNet_preprocessed", "/data/nnunet/preprocessed")),
            default_model_dir=Path(_env("SEGMENTATION_MODEL_DIR", "/data/models/segmentation")),
            first_dataset_id=int(_env("RETRAIN_FIRST_DATASET_ID", "600")),
            finetune_epochs=int(_env("RETRAIN_FINETUNE_EPOCHS", "50")),
            finetune_lr=float(_env("RETRAIN_FINETUNE_LR", "0.001")),
            full_epochs=int(_env("RETRAIN_FULL_EPOCHS", "100")),
            full_lr=float(_env("RETRAIN_FULL_LR", "0.01")),
            oversample=int(_env("RETRAIN_OVERSAMPLE", "3")),
            max_drop=float(_env("RETRAIN_MAX_DROP", "0.02")),
            app_margin=float(_env("RETRAIN_APP_MARGIN", "0.02")),
            min_app=int(_env("RETRAIN_MIN_HOLDOUT", "5")),
        )


class CaseSkipped(Exception):
    """A verified mask that cannot be used (conversion failed, the mask does not fit the images)."""


def weights_dir(version: ModelVersion | None, config: Config) -> Path:
    """Where the weights of a version are; the first model has none of its own (env folder)."""
    if version is not None and version.weights_path:
        return Path(version.weights_path)
    return config.default_model_dir


def _progress(version: ModelVersion, **values) -> None:
    # "at": a run whose worker died stops updating it; retraining.reap_stale ends such a run
    values["at"] = timezone.now().isoformat()
    ModelVersion.objects.filter(pk=version.pk).update(training_progress=values)


def _epoch_progress(version: ModelVersion):
    def report(done: int, total: int, seconds: float) -> None:
        _progress(
            version,
            stage="train",
            epoch=done,
            epochs=total,
            eta_hours=round((total - done) * seconds / 3600, 1),
        )

    return report


def _same_grid(label: nib.Nifti1Image, image: nib.Nifti1Image) -> bool:
    return label.shape[:3] == image.shape[:3] and np.allclose(label.affine, image.affine, atol=1e-3)


def export_case(case: TrainingCase, out_dir: Path) -> al_dataset.AppCase:
    """The images (converted as for inference) and the binary mask of one verified study."""
    study = case.segmentation.study
    case_id = f"app_{study.id}"
    with tempfile.TemporaryDirectory(dir=out_dir) as work:
        dicom = Path(work) / "dicom"
        OrthancClient().download_study(study.orthanc_path, dicom)
        converted = convert_study(dicom, case_id, out_dir / case_id)
    if converted.status is not Status.OK:
        raise CaseSkipped(f"{case_id}: DICOM conversion {converted.status}")

    raw_label = out_dir / case_id / "label_source.nii.gz"
    download_file(BUCKET_MASKS, case.label_path, raw_label)
    label = nib.load(raw_label)
    if not _same_grid(label, nib.load(converted.nifti[CHANNELS[0]])):
        raise CaseSkipped(f"{case_id}: the mask is not on the grid of the images")
    binary = (np.asarray(label.dataobj) > 0).astype(np.uint8)
    label_path = out_dir / case_id / "label.nii.gz"
    nib.save(nib.Nifti1Image(binary, label.affine), label_path)
    raw_label.unlink()
    return al_dataset.AppCase(
        case_id=case_id,
        images={role: converted.nifti[role] for role in CHANNELS},
        label=label_path,
        holdout=case.role == TrainingCase.RoleChoices.HOLDOUT,
    )


def export_cases(
    version: ModelVersion, out_dir: Path
) -> tuple[list[al_dataset.AppCase], list[str]]:
    cases, skipped = [], []
    out_dir.mkdir(parents=True, exist_ok=True)
    for case in version.training_set.select_related("segmentation__study").order_by("pk"):
        try:
            cases.append(export_case(case, out_dir))
        except CaseSkipped as exc:
            skipped.append(str(exc))
            logger.warning("training.run %s: %s", version.version, exc)
    return cases, skipped


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    collection: str  # "mamamia" or "app"
    images: dict[str, Path]
    label: Path


def eval_cases(
    config: Config, rows: list[dict[str, str]], base_val: set[str], app: list[al_dataset.AppCase]
) -> list[EvalCase]:
    cases = [
        EvalCase(
            row["case_id"],
            "mamamia",
            {role: config.mamamia_root / row[role] for role in CHANNELS},
            config.mamamia_root / row["label"],
        )
        for row in rows
        if row["case_id"] in base_val
    ]
    cases += [EvalCase(c.case_id, "app", c.images, c.label) for c in app if c.holdout]
    return cases


def score(model_dir: Path, cases: list[EvalCase], work: Path) -> dict[str, dict[str, float]]:
    """Dice per case of one model, by collection; the model predicts exactly as in production."""
    model = get_segmentation_model(model_dir)
    scores: dict[str, dict[str, float]] = {"mamamia": {}, "app": {}}
    hd95: dict[str, list[float]] = {"mamamia": [], "app": []}
    try:
        for case in cases:
            out = work / model_dir.name / case.case_id
            prediction = model.predict([case.images[role] for role in CHANNELS], out, case.case_id)
            info = CaseInfo(case.case_id, case.collection, "-")
            result = evaluate_case(case.case_id, prediction.label_path, case.label, info)
            scores[case.collection][case.case_id] = result.dice
            if result.hd95 is not None and not np.isnan(result.hd95):
                hd95[case.collection].append(result.hd95)
            shutil.rmtree(out, ignore_errors=True)
    finally:
        del model
        _free_gpu()
    scores["hd95"] = {k: float(np.mean(v)) for k, v in hd95.items() if v}
    return scores


def _free_gpu() -> None:
    try:
        import torch

        torch.cuda.empty_cache()
    except ImportError:
        pass


def _mean(values: dict[str, float]) -> float | None:
    return round(float(np.mean(list(values.values()))), 4) if values else None


def run(version_id: int, config: Config | None = None) -> None:
    config = config or Config.from_env()
    version = ModelVersion.objects.select_related("base_version").filter(pk=version_id).first()
    if version is None or version.status != ModelVersion.StatusChoices.TRAINING:
        logger.info("training.run: version %s is not TRAINING, skipped", version_id)
        return
    try:
        _run(version, config)
    except Exception as exc:
        logger.exception("training.run failed for version %s", version.version)
        retraining.broke(version, f"{type(exc).__name__}: {exc}")
        raise


def _run(version: ModelVersion, config: Config) -> None:
    dataset_id = config.first_dataset_id + version.pk
    rows = read_manifest(config.manifest)
    base_val = read_fold_cases(
        config.nnunet_preprocessed / BASE_DATASET_DIRNAME / "splits_final.json", 0
    )
    with tempfile.TemporaryDirectory(prefix=f"al-{version.version}-") as tmp:
        work = Path(tmp)

        _progress(version, stage="export")
        app, skipped = export_cases(version, work / "app")
        if not any(not case.holdout for case in app):
            raise RuntimeError("No verified mask could be exported for training")

        _progress(version, stage="preprocess")
        _, splits = al_dataset.build(
            config.nnunet_raw,
            dataset_id,
            config.mamamia_root,
            rows,
            app,
            base_val,
            oversample=config.oversample,
        )
        finetune.preprocess(dataset_id, BASE_DATASET_ID)
        al_dataset.write_splits(
            config.nnunet_preprocessed / al_dataset.dataset_dirname(dataset_id), splits
        )

        base = version.base_version
        fine_tune = base is not None
        result_folder = finetune.train(
            dataset_id,
            epochs=config.finetune_epochs if fine_tune else config.full_epochs,
            initial_lr=config.finetune_lr if fine_tune else config.full_lr,
            pretrained=finetune.checkpoint(weights_dir(base, config)) if fine_tune else None,
            on_epoch=_epoch_progress(version),
        )
        production = ModelVersion.objects.filter(
            module=ModelVersion.ModuleChoices.SEG, status=ModelVersion.StatusChoices.PRODUCTION
        ).first()
        baseline_dir = weights_dir(production, config)
        model_dir = finetune.export(
            result_folder,
            config.models_root / version.version,
            name=version.name,
            version=version.version,
            options={**finetune.model_options(baseline_dir), "folds": [finetune.FOLD]},
        )
        version.weights_path = str(model_dir)
        version.trained_at = timezone.now()
        version.save(update_fields=["weights_path", "trained_at"])

        _progress(version, stage="evaluate")
        cases = eval_cases(config, rows, base_val, app)
        candidate = score(model_dir, cases, work / "eval")
        baseline = score(baseline_dir, cases, work / "eval")

    mamamia = gate.paired(candidate["mamamia"], baseline["mamamia"])
    app_cmp = gate.paired(candidate["app"], baseline["app"])
    decision = gate.decide(mamamia, app_cmp, config.max_drop, config.app_margin, config.min_app)
    _finish(version, production, decision, mamamia, app_cmp, candidate, skipped, dataset_id)


def _finish(version, production, decision, mamamia, app_cmp, candidate, skipped, dataset_id):
    if not ModelVersion.objects.filter(
        pk=version.pk, status=ModelVersion.StatusChoices.TRAINING
    ).exists():
        logger.warning(
            "training.run %s: ended meanwhile (stale), result not saved", version.version
        )
        return
    version.metrics = {
        "dice": _mean(candidate["mamamia"]),
        "hd95": round(candidate["hd95"]["mamamia"], 2) if "mamamia" in candidate["hd95"] else None,
        "dice_app": _mean(candidate["app"]),
        "comparison": {
            "baseline": production.version if production else None,
            **decision.as_dict(mamamia=mamamia, app=app_cmp),
        },
        "skipped": skipped,
    }
    version.metrics_cases = len(candidate["mamamia"]) + len(candidate["app"])
    version.dataset = f"{al_dataset.dataset_dirname(dataset_id)}: MAMA-MIA fold 0 val + holdout"
    version.training_progress = {}
    if decision.accepted:
        version.status = ModelVersion.StatusChoices.CANDIDATE
        version.proposed_at = timezone.now()
        version.reason = " ".join([version.reason, *decision.notes]).strip()
    else:
        version.status = ModelVersion.StatusChoices.REJECTED
        version.reason = "Odrzucony automatycznie: " + " ".join(decision.reasons)
    version.save()
    logger.info(
        "training.run %s: %s (%s)",
        version.version,
        version.status,
        decision.reasons or decision.notes,
    )
