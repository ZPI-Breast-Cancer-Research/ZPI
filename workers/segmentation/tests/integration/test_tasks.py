"""segmentation.run and segmentation.correction_from_dicom_seg with a fake Orthanc and model."""

import pytest

from workers.segmentation.tests.factories import AXIAL, seg_on_series, write_mr_series


class FakeOrthanc:
    """Serves one synthetic three-phase study, with the SEGs uploaded to it, and keeps them."""

    fail_upload = False

    def __init__(self, source):
        self.uploaded = []
        self.deleted_series = []
        self.source = source

    def download_study(self, orthanc_id, destination):
        import shutil

        from pydicom.uid import generate_uid

        if not self.source.exists():  # the same study on every download, as in Orthanc
            self.source.mkdir(parents=True)
            study_uid, frame_uid = generate_uid(), generate_uid()
            for number, time in ((1, "120000"), (2, "120100"), (3, "120200")):
                write_mr_series(self.source, study_uid, frame_uid, number, time, AXIAL)
        shutil.copytree(self.source, destination, dirs_exist_ok=True)
        for index, dataset in enumerate(self.uploaded):
            dataset.save_as(destination / f"uploaded_{index}.dcm")

    def upload_dicom_file(self, path):
        import pydicom
        from patients.orthanc_client import OrthancUnavailable

        if FakeOrthanc.fail_upload:
            raise OrthancUnavailable("Orthanc upload response invalid: 400")
        self.uploaded.append(pydicom.dcmread(path))
        return {"Status": "Success"}

    def delete_series(self, series_instance_uid):
        self.deleted_series.append(series_instance_uid)


class FakeModel:
    """Writes a mask over the pre phase grid: one voxel, or nothing when ``empty``."""

    def __init__(self, empty=False, version="7"):
        from workers.segmentation.models.base import ModelInfo

        self.empty = empty
        self.info = ModelInfo("nnunet", "dce3-test", version, ("pre", "post1", "post2"), {})

    def predict(self, channels, out_dir, case_id):
        import nibabel as nib
        import numpy as np

        from workers.segmentation.models.base import SegmentationResult as Prediction

        out_dir.mkdir(parents=True, exist_ok=True)
        pre = nib.load(channels[0])
        mask = np.zeros(pre.shape, dtype=np.uint8)
        if not self.empty:
            mask[1, 0, 2] = 1
        label_path, probabilities_path = (
            out_dir / f"{case_id}.nii.gz",
            out_dir / f"{case_id}_prob.nii.gz",
        )
        nib.save(nib.Nifti1Image(mask, pre.affine), label_path)
        nib.save(nib.Nifti1Image(mask.astype(np.float32), pre.affine), probabilities_path)
        return Prediction(label_path, probabilities_path, self.info.name, self.info.version, 1.0)


class FakeLoader:
    """get_segmentation_model and fetch_version of the tasks module: a model per folder, its version
    the folder name (as in the weights cache), and a record of what was loaded."""

    def __init__(self):
        self.loaded = []
        self.versions = {}  # folder name -> model.json version, when it should differ
        self.empty = False
        self.fail_fetch = None

    def get_segmentation_model(self, folder):
        self.loaded.append(folder.name)
        return FakeModel(self.empty, self.versions.get(folder.name, folder.name))

    def fetch_version(self, uri, root):
        if self.fail_fetch:
            raise self.fail_fetch
        return root / uri.rstrip("/").rsplit("/", 1)[1]


@pytest.fixture
def loader(monkeypatch, tmp_path):
    """No version published: the model comes from SEGMENTATION_MODEL_DIR, whose version is "7"."""
    from workers.segmentation import tasks

    fake = FakeLoader()
    monkeypatch.setattr(tasks, "get_segmentation_model", fake.get_segmentation_model)
    monkeypatch.setattr(tasks, "fetch_version", fake.fetch_version)
    monkeypatch.setattr(tasks, "_loaded", None)
    monkeypatch.setenv(tasks.MODEL_DIR_ENV, str(tmp_path / "model-dir" / "7"))
    monkeypatch.setenv("SEGMENTATION_MODEL_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv(tasks.PRELOAD_ENV, raising=False)
    return fake


@pytest.fixture
def pipeline(monkeypatch, tmp_path, loader):
    """segmentation tasks with a fake Orthanc, model and masks bucket."""
    from workers.segmentation import tasks

    orthanc = FakeOrthanc(tmp_path / "orthanc")
    FakeOrthanc.fail_upload = False
    stored = {}
    monkeypatch.setattr(tasks, "OrthancClient", lambda: orthanc)
    monkeypatch.setattr(
        tasks, "upload_file", lambda path, bucket, key: stored.update({key: path.read_bytes()})
    )
    monkeypatch.setattr(tasks, "delete_object", lambda bucket, key: stored.pop(key, None))
    return tasks, orthanc, stored


@pytest.fixture
def study(db):
    from patients.models import Study

    return Study.objects.create(orthanc_path="orthanc-study-1")


def _result(study):
    from segmentation.models import SegmentationResult

    return SegmentationResult.objects.get(study=study)


def test_run_stores_the_model_mask_as_dicom_seg(pipeline, study):
    # Arrange
    tasks, orthanc, _ = pipeline

    # Act
    tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "COMPLETED"
    [seg] = orthanc.uploaded
    assert seg.Modality == "SEG"
    assert seg.SeriesDescription == "MARIA model segmentation"
    segment = seg.SegmentSequence[0]
    assert segment.SegmentAlgorithmType == "AUTOMATIC"
    assert segment.SegmentAlgorithmName == "dce3-test"
    assert segment.SegmentationAlgorithmIdentificationSequence[0].AlgorithmVersion == "7"
    assert (result.model_seg_series_uid, result.model_seg_sop_uid) == (
        seg.SeriesInstanceUID,
        seg.SOPInstanceUID,
    )
    # the fake model marks a single voxel: tiny volume, but it has dimensions
    assert result.measurements["volume_ml"] >= 0
    assert len(result.measurements["dimensions_mm"]) == 3


def test_run_with_an_empty_mask_stores_no_seg(pipeline, study, loader):
    # Arrange
    tasks, orthanc, stored = pipeline
    loader.empty = True

    # Act
    tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "COMPLETED"
    assert orthanc.uploaded == []
    assert result.model_seg_series_uid == result.model_seg_sop_uid == ""
    assert result.generated_path in stored
    assert result.measurements == {
        "volume_ml": 0.0,
        "largest_volume_ml": 0.0,
        "dimensions_mm": None,
    }
    assert result.uncertainty is None  # unknown, so the case goes to the top of the review queue


def test_run_marks_the_result_failed_when_orthanc_refuses_the_seg(pipeline, study):
    # Arrange
    from patients.orthanc_client import OrthancUnavailable

    tasks, _, stored = pipeline
    FakeOrthanc.fail_upload = True

    # Act
    with pytest.raises(OrthancUnavailable):
        tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "FAILED"
    assert "400" in result.error
    assert result.model_seg_series_uid == ""
    assert f"{study.id}/study_{study.id}.nii.gz" in stored


def test_a_second_run_reuses_the_row_and_replaces_the_previous_seg(pipeline, study):
    # Arrange
    from segmentation.models import SegmentationResult

    tasks, orthanc, _ = pipeline
    tasks.run(str(study.id))
    first = _result(study)

    # Act
    tasks.run(str(study.id))

    # Assert
    second = _result(study)
    assert SegmentationResult.objects.filter(study=study).count() == 1
    assert second.pk == first.pk
    assert second.status == "COMPLETED"
    assert orthanc.deleted_series == [first.model_seg_series_uid]
    assert second.model_seg_series_uid == orthanc.uploaded[-1].SeriesInstanceUID


@pytest.mark.parametrize("verified", ["APPROVED", "CORRECTED"])
def test_a_verified_mask_is_never_replaced(pipeline, study, verified):
    # Arrange
    from segmentation.models import SegmentationResult

    tasks, orthanc, stored = pipeline
    SegmentationResult.objects.create(
        study=study, status=verified, generated_path="1/mask.nii.gz", model_seg_series_uid="1.2"
    )

    # Act
    tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert (result.status, result.generated_path) == (verified, "1/mask.nii.gz")
    assert orthanc.uploaded == orthanc.deleted_series == []
    assert stored == {}


def test_a_deleted_study_is_skipped(pipeline, study):
    tasks, orthanc, stored = pipeline
    study_id = study.id
    study.delete()

    tasks.run(str(study_id))

    assert orthanc.uploaded == []
    assert stored == {}


def test_a_study_deleted_during_the_run_gets_nothing_stored(pipeline, study, monkeypatch):
    # Arrange
    tasks, orthanc, stored = pipeline
    predict = FakeModel.predict

    def predict_then_delete(self, *args):
        prediction = predict(self, *args)
        study.delete()
        return prediction

    monkeypatch.setattr(FakeModel, "predict", predict_then_delete)

    # Act
    tasks.run(str(study.id))

    # Assert
    assert orthanc.uploaded == []
    assert stored == {}


def _correct_in_viewer(pipeline, study, tmp_path, on_series=None):
    """The model's mask with one more voxel, sent as a SEG to Orthanc and approved as CORRECTED.

    ``on_series`` draws the SEG on another series of the study, as today's viewer does on `post`.
    Returns the corrected mask the SEG was made from.
    """
    import nibabel as nib
    import numpy as np
    import pydicom
    from segmentation.models import StatusChoices

    from workers.segmentation.conversion import convert_nifti_to_dicom_seg

    tasks, orthanc, stored = pipeline
    tasks.run(str(study.id))
    result = _result(study)
    model_path = tmp_path / "model.nii.gz"
    model_path.write_bytes(stored[result.generated_path])
    model = nib.load(model_path)
    corrected = np.asarray(model.dataobj).copy()
    corrected[4, 2, 3] = 1
    nib.save(nib.Nifti1Image(corrected, model.affine), tmp_path / "corrected.nii.gz")

    study_dir = tmp_path / "viewer"
    orthanc.download_study(study.orthanc_path, study_dir)
    if on_series:
        seg_path = seg_on_series(tmp_path, study_dir, series_number=on_series)
    else:
        seg_path = convert_nifti_to_dicom_seg(
            study_dir, tmp_path / "corrected.nii.gz", tmp_path / "corrected.dcm"
        ).path
    seg = pydicom.dcmread(seg_path)
    orthanc.uploaded.append(seg)
    result.status = StatusChoices.CORRECTED
    result.approved_seg_series_uid = seg.SeriesInstanceUID
    result.approved_seg_sop_uid = seg.SOPInstanceUID
    result.save()
    return corrected


def test_a_corrected_seg_becomes_the_accepted_mask_with_its_measurements(pipeline, study, tmp_path):
    # Arrange
    import nibabel as nib
    import numpy as np

    from workers.segmentation.measurements import measure

    tasks, orthanc, stored = pipeline
    corrected = _correct_in_viewer(pipeline, study, tmp_path)
    model_key = _result(study).generated_path

    # Act
    tasks.correction_from_dicom_seg(_result(study).id)

    # Assert: the corrected voxels on the model's grid; the model's own mask stays as it was
    result = _result(study)
    assert result.accepted_path == f"{study.id}/study_{study.id}_corrected.nii.gz"
    (tmp_path / "accepted.nii.gz").write_bytes(stored[result.accepted_path])
    accepted = nib.load(tmp_path / "accepted.nii.gz")
    assert np.array_equal(np.asarray(accepted.dataobj), corrected)
    assert result.measurements == measure(corrected, accepted.affine)
    assert (result.status, result.error) == ("CORRECTED", "")
    assert result.generated_path == model_key and model_key in stored


def test_a_corrected_seg_drawn_on_another_phase_is_kept_as_an_error(pipeline, study, tmp_path):
    # Arrange
    from workers.segmentation.conversion import GeometryError

    tasks, orthanc, stored = pipeline
    _correct_in_viewer(pipeline, study, tmp_path, on_series=2)
    before = _result(study).measurements

    # Act
    with pytest.raises(GeometryError):
        tasks.correction_from_dicom_seg(_result(study).id)

    # Assert: the approval stands, nothing is stored and the reason can be shown
    result = _result(study)
    assert result.status == "CORRECTED"
    assert result.error.startswith("GeometryError")
    assert result.accepted_path is None
    assert result.measurements == before
    assert f"{study.id}/study_{study.id}_corrected.nii.gz" not in stored


def test_a_mask_without_a_corrected_seg_is_not_converted(pipeline, study):
    # Arrange: the model's mask, not approved
    tasks, orthanc, stored = pipeline
    tasks.run(str(study.id))
    files = dict(stored)

    # Act
    tasks.correction_from_dicom_seg(_result(study).id)

    # Assert
    assert _result(study).accepted_path is None
    assert stored == files


# --- the version in use, from the registry (ADR 0005) ---

URI_A = "s3://models/seg/502-v1/"
URI_B = "s3://models/seg/502-v2/"


def _version(version, status, uri):
    from mlops.models import ModelVersion

    return ModelVersion.objects.create(
        module="seg", name="Dataset502_DCE3", version=version, status=status, weights_uri=uri
    )


def _new_study(number):
    from patients.models import Study

    return Study.objects.create(orthanc_path=f"orthanc-study-{number}")


def test_the_production_version_segments_and_is_recorded(pipeline, study, loader):
    # Arrange
    tasks, orthanc, _ = pipeline
    production = _version("502-v1", "production", URI_A)

    # Act
    tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "COMPLETED"
    assert result.model == production
    assert loader.loaded == ["502-v1"]
    segment = orthanc.uploaded[0].SegmentSequence[0]
    assert segment.SegmentationAlgorithmIdentificationSequence[0].AlgorithmVersion == "502-v1"


def test_without_a_published_version_the_model_dir_is_used(pipeline, study, loader, caplog):
    # Arrange: a version in production that was registered by hand, without weights
    tasks, _, _ = pipeline
    _version("1.0.0", "production", "")

    # Act
    tasks.run(str(study.id))

    # Assert
    assert loader.loaded == ["7"]
    assert _result(study).status == "COMPLETED"
    assert "No published segmentation version in production" in caplog.text


def test_the_loaded_model_is_reused_while_the_version_stays(pipeline, study, loader):
    # Arrange
    tasks, _, _ = pipeline
    _version("502-v1", "production", URI_A)

    # Act
    tasks.run(str(study.id))
    tasks.run(str(_new_study(2).id))

    # Assert
    assert loader.loaded == ["502-v1"]


@pytest.mark.django_db
def test_after_a_rollback_the_next_study_uses_the_restored_version(pipeline, loader):
    # Arrange
    tasks, _, _ = pipeline
    a = _version("502-v1", "production", URI_A)
    b = _version("502-v2", "candidate", URI_B)
    first, second, third = _new_study(1), _new_study(2), _new_study(3)

    # Act
    tasks.run(str(first.id))
    b.put_in_use(user=None)  # promotion
    tasks.run(str(second.id))
    a.put_in_use(user=None, reason="worse on the hospital cases")  # rollback
    tasks.run(str(third.id))

    # Assert
    assert [_result(s).model.version for s in (first, second, third)] == [
        "502-v1",
        "502-v2",
        "502-v1",
    ]
    assert loader.loaded == ["502-v1", "502-v2", "502-v1"]
    assert tasks._loaded[0] == "502-v1"  # only the version in use is kept


def test_a_model_json_of_another_version_fails_the_study(pipeline, study, loader):
    # Arrange
    from workers.segmentation.models.base import SegmentationError

    tasks, _, _ = pipeline
    _version("502-v1", "production", URI_A)
    loader.versions["502-v1"] = "502-v2"

    # Act
    with pytest.raises(SegmentationError):
        tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "FAILED"
    assert "'502-v2'" in result.error and "'502-v1'" in result.error
    assert tasks._loaded is None


def test_weights_that_fail_their_check_fail_the_study_with_the_reason(pipeline, study, loader):
    # Arrange
    from workers.segmentation.models.base import SegmentationError

    tasks, _, _ = pipeline
    _version("502-v1", "production", URI_A)
    loader.fail_fetch = SegmentationError("fold_0/checkpoint_final.safetensors: SHA-256 differs")

    # Act
    with pytest.raises(SegmentationError):
        tasks.run(str(study.id))

    # Assert
    result = _result(study)
    assert result.status == "FAILED"
    assert "SHA-256" in result.error


@pytest.mark.django_db
def test_preload_loads_the_version_in_use_on_worker_segmentation(loader, monkeypatch):
    # Arrange
    from workers.segmentation import tasks

    _version("502-v1", "production", URI_A)
    monkeypatch.setenv(tasks.PRELOAD_ENV, "1")

    # Act
    tasks._preload()

    # Assert
    assert loader.loaded == ["502-v1"]


@pytest.mark.django_db
def test_preload_is_off_on_other_workers(loader):
    # Arrange: the conversion worker imports the tasks too, without SEGMENTATION_PRELOAD
    from workers.segmentation import tasks

    _version("502-v1", "production", URI_A)

    # Act
    tasks._preload()

    # Assert
    assert loader.loaded == []


@pytest.mark.django_db
def test_preload_failure_does_not_stop_the_worker(loader, monkeypatch, caplog):
    # Arrange
    from common.errors import StorageError

    from workers.segmentation import tasks

    _version("502-v1", "production", URI_A)
    monkeypatch.setenv(tasks.PRELOAD_ENV, "1")
    loader.fail_fetch = StorageError("connection refused")

    # Act
    tasks._preload()

    # Assert
    assert "not loaded at start" in caplog.text
    assert tasks._loaded is None
