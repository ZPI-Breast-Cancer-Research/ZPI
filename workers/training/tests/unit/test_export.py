"""segmentation/export.py: the dataset of a training run (ADR 0007)."""

import json

import numpy as np
import pytest

from workers.training.segmentation import export
from workers.training.segmentation.dataset import CaseRecord
from workers.training.segmentation.export import ExportError
from workers.training.tests.factories import NIFTI_SHAPE, make_base_dataset, write_nifti


def _hospital_case(work_dir, study_id, split):
    """A hospital case as exporting.export_case writes it: files under study_<id>/."""
    cid = export.case_id(study_id)
    images = {}
    for role in ("pre", "post1", "post2"):
        write_nifti(work_dir / cid / f"{role}.nii.gz")
        images[role] = f"{cid}/{role}.nii.gz"
    write_nifti(work_dir / cid / "label.nii.gz")
    return CaseRecord(cid, split, images, f"{cid}/label.nii.gz")


def _build(
    tmp_path,
    hospital,
    base_train=("DUKE_001", "DUKE_002", "DUKE_003"),
    base_val=("DUKE_009",),
    **kwargs,
):
    _, raw, splits = make_base_dataset(tmp_path, base_train, base_val)
    options = {"minimum": 2, "validation": 1, **kwargs}
    return export.build_run_dataset(
        7,
        hospital,
        raw,
        splits,
        tmp_path / "nnUNet_raw",
        tmp_path / "nnUNet_preprocessed",
        tmp_path / "work",
        **options,
    )


def test_case_ids_of_hospital_studies():
    assert export.case_id(12) == "study_12"


def test_every_run_gets_its_own_dataset_id_between_600_and_899():
    assert export.dataset_id(1) == 601
    assert export.dataset_id(299) == 899
    assert export.dataset_id(300) == 600
    assert export.dataset_id(301) == 601


def test_a_label_on_the_image_grid_passes(tmp_path):
    image = write_nifti(tmp_path / "pre.nii.gz")
    label = np.zeros(NIFTI_SHAPE, dtype=np.uint8)
    label[1, 1, 1] = 1

    export.check_same_grid(image, write_nifti(tmp_path / "label.nii.gz", label))
    export.check_same_grid(image, write_nifti(tmp_path / "empty.nii.gz"))


@pytest.mark.parametrize(
    "difference, label_kwargs, message",
    [
        ("shape", {"data": np.zeros((4, 5, 7), dtype=np.uint8)}, "shape"),
        ("affine", {"affine": np.diag([1.0, 1.0, 1.01, 1.0])}, "affine"),
        ("values", {"data": np.full(NIFTI_SHAPE, 2, dtype=np.uint8)}, "values other than 0 and 1"),
    ],
)
def test_a_label_off_the_image_grid_is_refused(tmp_path, difference, label_kwargs, message):
    image = write_nifti(tmp_path / "pre.nii.gz")
    label = write_nifti(tmp_path / "label.nii.gz", **label_kwargs)

    with pytest.raises(ExportError, match=message):
        export.check_same_grid(image, label)


def test_the_base_split_gives_fold_0_train_and_validation(tmp_path):
    _, _, splits = make_base_dataset(tmp_path, ["A", "B"], ["C"])

    assert export.read_base_split(splits) == (["A", "B"], ["C"])
    with pytest.raises(ExportError, match="no fold 5"):
        export.read_base_split(splits, fold=5)


@pytest.mark.parametrize(
    "hospital_train, ratio, minimum, expected",
    [(10, 1.0, 50, 50), (80, 1.0, 50, 80), (80, 0.5, 10, 40)],
)
def test_the_mix_has_at_least_the_minimum(hospital_train, ratio, minimum, expected):
    assert export.mix_size(hospital_train, ratio, minimum) == expected


def test_the_same_run_picks_the_same_cases():
    ids = [f"DUKE_{i:03d}" for i in range(100)]

    first = export.pick(ids, 10, seed=7)

    assert first == sorted(first) and len(first) == 10
    assert export.pick(list(reversed(ids)), 10, seed=7) == first
    assert export.pick(ids, 10, seed=8) != first
    assert export.pick(ids[:3], 10, seed=7) == ids[:3]


def test_base_records_point_at_the_base_images_and_labels(tmp_path):
    disk, raw, _ = make_base_dataset(tmp_path, ["DUKE_001"], [])

    [record] = export.base_records(raw, ["DUKE_001"])

    assert record.case_id == "DUKE_001" and record.split == "train"
    assert list(record.images) == ["pre", "post1", "post2"]
    assert record.images["post1"] == str((disk / "DUKE_001_0001.nii.gz").resolve())
    assert record.label == str((disk / "DUKE_001_label.nii.gz").resolve())


def test_a_base_case_behind_a_dead_link_is_refused(tmp_path):
    disk, raw, _ = make_base_dataset(tmp_path, ["DUKE_001"], [])
    (disk / "DUKE_001_0000.nii.gz").unlink()  # the data disk is not mounted

    with pytest.raises(ExportError, match="DUKE_001_0000"):
        export.base_records(raw, ["DUKE_001"])


def test_the_split_puts_hospital_cases_in_training_and_base_validation_in_val(tmp_path):
    hospital = [
        _hospital_case(tmp_path / "work", 1, "train"),
        _hospital_case(tmp_path / "work", 2, "train"),
    ]

    result = _build(tmp_path, hospital)

    assert result.dataset_id == 607
    assert (
        result.splits_path
        == tmp_path / "nnUNet_preprocessed" / "Dataset607_AL" / "splits_final.json"
    )
    [fold] = json.loads(result.splits_path.read_text(encoding="utf-8"))
    assert [c for c in fold["train"] if c.startswith("study_")] == ["study_1", "study_2"]
    assert len([c for c in fold["train"] if c.startswith("DUKE_")]) == 2  # the mix
    assert fold["val"] == ["DUKE_009"]
    assert (result.train, result.test, result.mix, result.validation) == (2, 0, 2, 1)


def test_the_dataset_holds_every_training_and_validation_case(tmp_path):
    hospital = [_hospital_case(tmp_path / "work", 1, "train")]

    result = _build(tmp_path, hospital)

    assert result.dataset_dir == tmp_path / "nnUNet_raw" / "Dataset607_AL"
    labels = sorted(p.name for p in (result.dataset_dir / "labelsTr").iterdir())
    [fold] = json.loads(result.splits_path.read_text(encoding="utf-8"))
    assert labels == sorted(f"{c}.nii.gz" for c in (*fold["train"], *fold["val"]))
    dataset = json.loads((result.dataset_dir / "dataset.json").read_text(encoding="utf-8"))
    assert dataset["numTraining"] == len(labels)
    assert all(p.exists() for p in (result.dataset_dir / "imagesTr").iterdir())


def test_hospital_test_cases_go_to_images_ts_and_nowhere_in_the_split(tmp_path):
    hospital = [
        _hospital_case(tmp_path / "work", 1, "train"),
        _hospital_case(tmp_path / "work", 2, "test"),
    ]

    result = _build(tmp_path, hospital)

    assert [p.name for p in (result.dataset_dir / "labelsTs").iterdir()] == ["study_2.nii.gz"]
    assert not list((result.dataset_dir / "imagesTr").glob("study_2_*"))
    [fold] = json.loads(result.splits_path.read_text(encoding="utf-8"))
    assert "study_2" not in fold["train"] + fold["val"]
    assert result.test == 1


def test_a_dataset_left_by_an_earlier_run_with_the_same_id_is_replaced(tmp_path):
    stale = tmp_path / "nnUNet_preprocessed" / "Dataset607_AL" / "nnUNetPlans_3d_fullres"
    stale.mkdir(parents=True)

    _build(tmp_path, [_hospital_case(tmp_path / "work", 1, "train")])

    assert not stale.exists()


def test_a_run_without_hospital_training_cases_is_refused(tmp_path):
    hospital = [_hospital_case(tmp_path / "work", 2, "test")]

    with pytest.raises(ExportError, match="no hospital training case"):
        _build(tmp_path, hospital)
    assert not (tmp_path / "nnUNet_raw").exists()


def test_validation_overlapping_training_is_refused(tmp_path):
    with pytest.raises(ExportError, match="both in training and validation"):
        export.write_splits(tmp_path, ["A", "B"], ["B"])
