"""When the segmentation model is retrained and on what (mlops/retraining.py)."""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone
from mlops import retraining
from mlops.models import ModelVersion, TrainingCase
from patients.models import Study
from segmentation.models import SegmentationResult
from segmentation.models import StatusChoices as SegStatus

SEG = ModelVersion.ModuleChoices.SEG
S = ModelVersion.StatusChoices


def _mask(status=SegStatus.CORRECTED, accepted_path="x/corrected.nii.gz"):
    study = Study.objects.create(orthanc_path=f"orthanc-{Study.objects.count()}")
    return SegmentationResult.objects.create(
        study=study, status=status, accepted_path=accepted_path, generated_path="x/model.nii.gz"
    )


def _version(version, status=S.PRODUCTION, base=None, **fields):
    return ModelVersion.objects.create(
        module=SEG, name=retraining.VERSION_NAME, version=version, status=status,
        base_version=base, **fields,
    )  # fmt: skip


@pytest.fixture
def no_queue():
    with mock.patch.object(retraining.current_app, "send_task") as send_task:
        yield send_task


@pytest.mark.django_db
def test_only_corrections_with_a_file_that_no_version_used_count():
    used = _mask()
    _mask()  # new
    _mask(status=SegStatus.APPROVED, accepted_path="x/model.nii.gz")  # approved: not counted
    _mask(accepted_path=None)  # conversion still running
    _mask(status=SegStatus.COMPLETED, accepted_path=None)  # not reviewed
    TrainingCase.objects.create(
        model_version=_version("1.0.0"), segmentation=used, role="train",
        label_path="x", corrected=True,
    )  # fmt: skip

    assert retraining.new_corrections().count() == 1


@pytest.mark.django_db
def test_start_freezes_every_verified_mask_and_queues_the_run(
    settings, no_queue, django_capture_on_commit_callbacks
):
    settings.RETRAIN_THRESHOLD = 2
    production = _version("1.0.0")
    corrected = [_mask(), _mask()]
    approved = _mask(status=SegStatus.APPROVED, accepted_path="x/model.nii.gz")

    with django_capture_on_commit_callbacks(execute=True):
        version = retraining.start()

    assert version.status == S.TRAINING
    assert version.version == "1.1.0"
    assert version.base_version == production  # fine-tune of the version in use
    cases = {c.segmentation_id: c for c in version.training_set.all()}
    assert set(cases) == {m.pk for m in [*corrected, approved]}
    assert cases[approved.pk].corrected is False
    assert all(c.role == retraining.role(c.segmentation.study_id) for c in cases.values())
    assert retraining.new_corrections().count() == 0  # used now
    no_queue.assert_called_once_with(
        "training.run", kwargs={"version_id": version.pk}, task_id=version.celery_task_id
    )


@pytest.mark.django_db
def test_start_is_refused_while_a_version_trains_or_waits_for_a_decision(settings, no_queue):
    settings.RETRAIN_THRESHOLD = 0
    _version("1.1.0", status=S.CANDIDATE)

    with pytest.raises(retraining.TrainingRefused) as refused:
        retraining.start()

    assert refused.value.code == "busy"


@pytest.mark.django_db
def test_start_waits_after_a_broken_run(settings, no_queue):
    settings.RETRAIN_THRESHOLD = 0
    broken = retraining.start()
    retraining.broke(broken, "CUDA out of memory")

    assert retraining.refusal().code == "recent_failure"

    ModelVersion.objects.filter(pk=broken.pk).update(created_at=timezone.now() - timedelta(days=2))
    assert retraining.refusal() is None


@pytest.mark.django_db
def test_a_broken_run_gives_its_data_back(settings, no_queue):
    settings.RETRAIN_THRESHOLD = 1
    _mask()
    version = retraining.start()

    retraining.broke(version, "disk full")

    version.refresh_from_db()
    assert version.status == S.REJECTED
    assert version.reason == "Trening przerwany: disk full"
    assert retraining.new_corrections().count() == 1


@pytest.mark.django_db
def test_a_run_that_stopped_reporting_is_ended(no_queue):
    stale = _version("1.1.0", status=S.TRAINING)
    stale.training_progress = {"at": (timezone.now() - timedelta(hours=13)).isoformat()}
    stale.save()
    alive = _version("1.2.0", status=S.TRAINING)
    alive.training_progress = {"at": timezone.now().isoformat()}
    alive.save()

    assert retraining.reap_stale() == ["1.1.0"]


@pytest.mark.django_db
def test_nightly_check_does_nothing_when_auto_is_off(settings, no_queue):
    settings.RETRAIN_THRESHOLD = 0
    settings.RETRAIN_AUTO = False

    assert retraining.maybe_start() is None
    assert not ModelVersion.objects.filter(status=S.TRAINING).exists()


@pytest.mark.django_db
def test_nightly_check_starts_when_allowed(settings, no_queue):
    settings.RETRAIN_THRESHOLD = 0
    settings.RETRAIN_AUTO = True

    assert retraining.maybe_start().status == S.TRAINING


@pytest.mark.django_db
def test_every_third_version_is_a_full_run(settings):
    settings.RETRAIN_FULL_EVERY = 3
    first = _version("1.0.0", status=S.ARCHIVED)  # the first model: trained from scratch
    second = _version("1.1.0", status=S.ARCHIVED, base=first)
    third = _version("1.2.0", status=S.ARCHIVED, base=second)

    # full 1.0.0 → fine-tune 1.1.0 → fine-tune 1.2.0 → full 1.3.0
    assert retraining.full_run_due(None) is True
    assert retraining.full_run_due(first) is False
    assert retraining.full_run_due(second) is False
    assert retraining.full_run_due(third) is True
    assert retraining.full_run_due(_version("2.0.0")) is False


@pytest.mark.django_db
def test_next_version_skips_numbers_already_taken():
    production = _version("1.0.0")
    _version("1.1.0", status=S.REJECTED)

    assert retraining.next_version(production) == "1.2.0"
    assert retraining.next_version(None) == "1.2.0"


def test_a_study_stays_on_its_side_and_about_a_fifth_is_holdout(settings):
    settings.RETRAIN_HOLDOUT_PCT = 20
    roles = [retraining.role(study_id) for study_id in range(1, 2001)]

    assert roles == [retraining.role(study_id) for study_id in range(1, 2001)]
    assert 0.17 < roles.count(TrainingCase.RoleChoices.HOLDOUT) / len(roles) < 0.23
