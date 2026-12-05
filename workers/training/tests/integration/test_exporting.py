"""exporting.export_run with the database, a fake Orthanc and a fake masks bucket (ADR 0007)."""

import json
import shutil

import nibabel as nib
import numpy as np
import pytest

from workers.segmentation.tests.factories import AXIAL, write_mr_series
from workers.training.tests.factories import make_base_dataset

pytestmark = pytest.mark.django_db


class FakeOrthanc:
    """One synthetic three-phase study per Orthanc id, the same on every download."""

    down = False

    def __init__(self, root):
        self.root = root

    def study_dir(self, orthanc_id):
        from pydicom.uid import generate_uid

        source = self.root / orthanc_id
        if not source.exists():
            source.mkdir(parents=True)
            study_uid, frame_uid = generate_uid(), generate_uid()
            for number, time in ((1, "120000"), (2, "120100"), (3, "120200")):
                write_mr_series(source, study_uid, frame_uid, number, time, AXIAL)
        return source

    def download_study(self, orthanc_id, destination):
        from patients.errors import OrthancUnavailable

        if FakeOrthanc.down:
            raise OrthancUnavailable("Orthanc request failed: connection refused")
        shutil.copytree(self.study_dir(orthanc_id), destination, dirs_exist_ok=True)

    def add_series(self, orthanc_id):
        """A new acquisition of the study in Orthanc after it was segmented."""
        from pydicom.uid import generate_uid

        write_mr_series(
            self.study_dir(orthanc_id), generate_uid(), generate_uid(), 1, "110000", AXIAL
        )


@pytest.fixture
def env(monkeypatch, tmp_path):
    """exporting with a fake Orthanc and bucket, a base dataset, and the heartbeats counted."""
    from common.errors import ObjectNotFound
    from mlops import training_runs

    from workers.training import exporting

    FakeOrthanc.down = False
    orthanc = FakeOrthanc(tmp_path / "orthanc")
    bucket = {}

    def download(key, path):
        if key not in bucket:
            raise ObjectNotFound(f"download of masks/{key}: no such object")
        path.write_bytes(bucket[key])
        return path

    heartbeats = []
    real_progress = training_runs.progress

    def progress(run_id, **kwargs):
        heartbeats.append(run_id)
        real_progress(run_id, **kwargs)

    monkeypatch.setattr(exporting, "_orthanc", lambda: orthanc)
    monkeypatch.setattr(exporting, "_download_mask", download)
    monkeypatch.setattr(training_runs, "progress", progress)
    _, base_raw, base_splits = make_base_dataset(
        tmp_path / "base", ["DUKE_001", "DUKE_002"], ["DUKE_009"]
    )
    monkeypatch.setenv(exporting.BASE_RAW_ENV, str(base_raw))
    monkeypatch.setenv(exporting.BASE_SPLITS_ENV, str(base_splits))
    monkeypatch.setenv(exporting.MINIMUM_ENV, "1")
    return exporting, orthanc, bucket, heartbeats


def _segmented_case(run, orthanc, bucket, number, role="train", label=None, affine=None):
    """A study segmented as segmentation.run leaves it, its accepted mask in the bucket, and its
    frozen TrainingCase."""
    from mlops.models import TrainingCase
    from patients.models import Study
    from segmentation.models import SegmentationResult

    from workers.segmentation.conversion import convert_study

    study = Study.objects.create(orthanc_path=f"orthanc-{number}", training_role=role)
    work = orthanc.root.parent / f"segmented-{number}"
    converted = convert_study(orthanc.study_dir(study.orthanc_path), "x", work)
    pre = nib.load(converted.nifti["pre"])
    data = np.zeros(pre.shape, dtype=np.uint8) if label is None else label
    mask = work / "mask.nii.gz"
    nib.save(nib.Nifti1Image(data, pre.affine if affine is None else affine), str(mask))
    key = f"{study.pk}/accepted.nii.gz"
    bucket[key] = mask.read_bytes()
    series = sorted({c["series_instance_uid"] for c in converted.manifest["channels"].values()})
    SegmentationResult.objects.create(
        study=study, status="CORRECTED", accepted_path=key, input_series_ids=series
    )
    return TrainingCase.objects.create(
        run=run, study=study, role=role, mask_status="CORRECTED", accepted_path=key
    )


@pytest.fixture
def run():
    from mlops.models import TrainingRun

    return TrainingRun.objects.create(version="502-v1-r7", status="running")


def _export(exporting, run, tmp_path):
    return exporting.export_run(
        run.pk, tmp_path / "work", tmp_path / "nnUNet_raw", tmp_path / "nnUNet_preprocessed"
    )


def test_a_case_is_converted_checked_and_its_sums_recorded(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    case = _segmented_case(run, orthanc, bucket, 1)

    summary = _export(exporting, run, tmp_path)

    case.refresh_from_db()
    assert case.excluded_reason == ""
    assert set(case.images_sha256) == {"pre", "post1", "post2"}
    assert len(case.mask_sha256) == 64
    assert summary.excluded == {}
    assert summary.dataset.train == 1
    labels = summary.dataset.dataset_dir / "labelsTr" / f"study_{case.study_id}.nii.gz"
    assert labels.exists()


def test_a_case_whose_grid_differs_from_its_mask_is_left_out_with_the_reason(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    good = _segmented_case(run, orthanc, bucket, 1)
    shifted = np.diag([1.0, 1.0, 3.0, 1.0])
    bad = _segmented_case(run, orthanc, bucket, 2, affine=shifted)

    summary = _export(exporting, run, tmp_path)

    bad.refresh_from_db()
    good.refresh_from_db()
    assert "affine" in bad.excluded_reason
    assert bad.mask_sha256 == ""
    assert good.excluded_reason == ""
    assert summary.excluded == {bad.pk: bad.excluded_reason}
    assert summary.dataset.train == 1


def test_a_case_whose_series_changed_in_orthanc_is_left_out(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    changed = _segmented_case(run, orthanc, bucket, 2)
    orthanc.add_series(changed.study.orthanc_path)

    _export(exporting, run, tmp_path)

    changed.refresh_from_db()
    assert "differ from the ones the mask was drawn on" in changed.excluded_reason


def test_a_mask_removed_from_the_bucket_is_left_out(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    removed = _segmented_case(run, orthanc, bucket, 2)
    del bucket[removed.accepted_path]

    _export(exporting, run, tmp_path)

    removed.refresh_from_db()
    assert "not in the masks bucket" in removed.excluded_reason


def test_a_study_excluded_after_the_start_is_not_exported(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    late = _segmented_case(run, orthanc, bucket, 2)
    late.study.training_role = "excluded"
    late.study.save()

    summary = _export(exporting, run, tmp_path)

    late.refresh_from_db()
    assert "excluded from training" in late.excluded_reason
    assert not list(summary.dataset.dataset_dir.rglob(f"study_{late.study_id}*"))


def test_a_deleted_study_keeps_its_case_with_the_reason(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    gone = _segmented_case(run, orthanc, bucket, 2)
    gone.study.delete()

    _export(exporting, run, tmp_path)

    gone.refresh_from_db()
    assert gone.study is None
    assert "deleted" in gone.excluded_reason


def test_hospital_test_cases_are_exported_for_the_gate(env, run, tmp_path):
    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    test = _segmented_case(run, orthanc, bucket, 2, role="test")

    summary = _export(exporting, run, tmp_path)

    assert summary.dataset.test == 1
    labels_ts = summary.dataset.dataset_dir / "labelsTs"
    assert [p.name for p in labels_ts.iterdir()] == [f"study_{test.study_id}.nii.gz"]
    [fold] = json.loads(summary.dataset.splits_path.read_text(encoding="utf-8"))
    assert f"study_{test.study_id}" not in fold["train"] + fold["val"]


def test_orthanc_down_fails_the_run_instead_of_excluding_every_case(env, run, tmp_path):
    from patients.errors import OrthancUnavailable

    exporting, orthanc, bucket, _ = env
    case = _segmented_case(run, orthanc, bucket, 1)
    FakeOrthanc.down = True

    with pytest.raises(OrthancUnavailable):
        _export(exporting, run, tmp_path)

    case.refresh_from_db()
    assert case.excluded_reason == ""


def test_only_test_cases_left_fails_the_export(env, run, tmp_path):
    from workers.training.segmentation.export import ExportError

    exporting, orthanc, bucket, _ = env
    bad = _segmented_case(run, orthanc, bucket, 1, affine=np.diag([2.0, 1.0, 1.0, 1.0]))
    _segmented_case(run, orthanc, bucket, 2, role="test")

    with pytest.raises(ExportError, match="no hospital training case"):
        _export(exporting, run, tmp_path)
    bad.refresh_from_db()
    assert bad.excluded_reason


def test_a_missing_base_dataset_setting_fails_before_any_download(env, run, tmp_path, monkeypatch):
    from workers.training.segmentation.export import ExportError

    exporting, orthanc, bucket, heartbeats = env
    _segmented_case(run, orthanc, bucket, 1)
    monkeypatch.delenv(exporting.BASE_RAW_ENV)

    with pytest.raises(ExportError, match=exporting.BASE_RAW_ENV):
        _export(exporting, run, tmp_path)
    assert heartbeats == []


def test_every_case_sends_a_heartbeat(env, run, tmp_path):
    exporting, orthanc, bucket, heartbeats = env
    _segmented_case(run, orthanc, bucket, 1)
    _segmented_case(run, orthanc, bucket, 2, affine=np.diag([2.0, 1.0, 1.0, 1.0]))

    _export(exporting, run, tmp_path)

    assert heartbeats == [run.pk, run.pk]
    run.refresh_from_db()
    assert run.heartbeat_at is not None


def test_a_run_stopped_during_the_export_stops_it(env, run, tmp_path):
    from mlops.training_runs import RunEnded

    exporting, orthanc, bucket, _ = env
    _segmented_case(run, orthanc, bucket, 1)
    run.status = "cancelled"
    run.save()

    with pytest.raises(RunEnded):
        _export(exporting, run, tmp_path)
    assert not (tmp_path / "nnUNet_raw").exists()


def test_the_number_of_validation_cases_comes_from_the_environment(env, run, tmp_path, monkeypatch):
    exporting, orthanc, bucket, _ = env
    _, base_raw, base_splits = make_base_dataset(
        tmp_path / "base3", ["DUKE_001"], ["DUKE_007", "DUKE_008", "DUKE_009"]
    )
    monkeypatch.setenv(exporting.BASE_RAW_ENV, str(base_raw))
    monkeypatch.setenv(exporting.BASE_SPLITS_ENV, str(base_splits))
    monkeypatch.setenv(exporting.VALIDATION_ENV, "2")
    _segmented_case(run, orthanc, bucket, 1)

    summary = _export(exporting, run, tmp_path)

    assert summary.dataset.validation == 2
